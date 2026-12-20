#!/usr/bin/env python3
"""AI Monitor panel helper: newline-delimited JSON over stdin/stdout (milestone 4).

Long-running helper started by the QML bar widget.  Pushes sanitized,
size-bounded snapshots on startup, after each command that changes something,
and whenever the SQLite database or its WAL file changes (polled every 2 s with
selectors).  Read-only commands (history, stats, guide) only answer.

The agents' settings and rule files (connect.detect()) are read only while the
panel is open ("panel" open), and after refresh / connect / disconnect / undo;
the bar alone needs only the work log.  Works left open by an agent that died
are closed at start and, while works are open, at most every 60 s
(store.auto_close_orphans(): reads /proc/<pid>/stat, never signals).

Protocol:
  stdout:
    {"v":1, "type":"snapshot", "today":..., "stats7":..., "agents":[...], "error":null|str,
     "agents_read_history":bool}
    {"v":1, "type":"result", "id":..., "cmd":..., "ok":bool, "message":str, ...}
    (connect/disconnect/undo results may carry "warning": a step that was skipped)
  stdin (one JSON object per line, <= 64 KiB):
    {"cmd":"panel", "id":..., "open":true|false}       (the panel opened / closed)
    {"cmd":"refresh", "id":...}
    {"cmd":"history", "id":..., "days":30, "topic":null, "agent":null}   ("id" is always the request id)
    {"cmd":"stats", "id":..., "period":"7d"|"30d"|"all"}
    {"cmd":"connect", "id":..., "agent":"claude"}
    {"cmd":"disconnect", "id":..., "agent":"claude"}
    {"cmd":"undo", "id":...}
    {"cmd":"guide", "id":..., "agent":"codex"}
    {"cmd":"export", "id":..., "days":30}             (Markdown into ~/Documents/AI Monitor)
    {"cmd":"settings", "id":...}                       (read the settings)
    {"cmd":"settings", "id":..., "retention_days":30|90|365|null}   (write + prune)
    {"cmd":"settings", "id":..., "agents_read_history":true|false}
                                                       (connected agents may read the history)
    {"cmd":"clear_all", "id":..., "confirm":true}      (delete all finished works)
    {"cmd":"billing", "id":..., "agent":"claude", "type":"subscription"|"per_use"|"local"|"free"|null,
     "plan":"Claude Max"|null}                         (how the user pays for an agent)
    {"cmd":"topic_mute", "id":..., "topic":"Website", "mute":true|false}
                                                       (Settings → Topics: record a topic or not)
    {"cmd":"topic_delete", "id":..., "topic":"Website", "confirm":true}
                                                       (delete the finished works of a topic)
    {"cmd":"quit", "id":...}

Every text is plain and length-capped; the guide's config_snippet and rule_text
keep their indentation and characters such as < > & (they are copied into
config files), so QML must show them with textFormat: Text.PlainText.

Python 3 standard library only.  No network, no subprocesses.
The only file it writes itself is the settings file
$XDG_CONFIG_HOME/ai-monitor/config.json (atomic, 0600; see write_settings).
"""

from __future__ import annotations

import datetime as _dt
import errno
import fcntl
import json
import math
import os
import re
import selectors
import signal
import stat
import sys
import tempfile
import time

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import impact_factors as impact_module  # noqa: E402
import reports  # noqa: E402
import store as store_module  # noqa: E402

PROTOCOL_VERSION = 1
MAX_LINE_BYTES = 64 * 1024
MAX_SNAPSHOT_BYTES = 256 * 1024
MAX_RESULT_BYTES = 256 * 1024
READ_CHUNK = 8192
DEFAULT_POLL_SECONDS = 2.0
# connect.detect() reads the agents' files (~/.claude.json can be large): only
# while the panel is open (then at most once per this interval) and after
# refresh / connect / disconnect / undo; otherwise the last result is reused.
AGENTS_REFRESH_SECONDS = 60.0
AGENT_COMMANDS = ("refresh", "connect", "disconnect", "undo")
# Works whose agent died: checked at start, then at most this often while works are open.
ORPHAN_CHECK_SECONDS = 60.0
# Commands that only answer: no snapshot follows their result.
READ_ONLY_COMMANDS = ("history", "stats", "guide", "topic_groups", "analyze", "impact_preview", "work_get_edit")
# "Keep history" choices of the panel; None keeps everything.
RETENTION_CHOICES = (30, 90, 365, None)
# Agents a payment type can be set for (connect.py ids = store.AGENT_ALIASES keys).
BILLING_AGENT_IDS = tuple(key for key, _pattern in store_module.AGENT_ALIASES)

CONNECT_UNAVAILABLE_MSG = "Agent connection is not available yet."

# List caps for payloads sent to QML
MAX_TODAY_LIVE = 50
MAX_TODAY_DONE = 50
MAX_HISTORY_DAYS = 100
MAX_HISTORY_WORKS_PER_DAY = 100
MAX_STATS_GROUPS = 50
MAX_DAILY_DAYS = 30
MAX_DAILY_AGENTS = 20
MAX_DAILY_GROUPS = 33
MAX_GROUP_WEEKLY = 52
MAX_GROUP_AGENT = 200
MAX_AGENTS = 32
MAX_HIGHLIGHTS = 12
MAX_TAGS = 12
MAX_GUIDE_STEPS = 20

# String caps for payloads sent to QML
STR_CAPS = {
    "id": 64,
    "title": 160,
    "topic": 60,
    "description": 500,
    "summary": 2000,
    "highlight": 200,
    "tag": 40,
    "agent": 80,
    "model": 120,
    "client": 120,
    "language": 35,
    "status": 32,
    "outcome": 32,
    "timestamp": 40,
    "day": 16,
    "key": 80,
    "label": 80,
    "mode": 24,
    "path": 512,
    "message": 300,
    "error": 300,
    "problem": 300,
    "warning": 600,
    "step": 600,
    "snippet": 4000,
    "cmd": 32,
    "repo_name": 120,
    "repo_branch": 120,
    "git_sha": 40,
    "github_url": 300,
}

_CONTROL_INLINE = re.compile(
    "[\x00-\x1f\x7f-\x9f"
    "\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2060\u2066-\u2069\ufeff\ufff9-\ufffb"
    "\ud800-\udfff]"
)
_CONTROL_MULTI = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    "\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2060\u2066-\u2069\ufeff\ufff9-\ufffb"
    "\ud800-\udfff]"
)
_MARKUP_CHARS = str.maketrans("", "", "<>&")
_SPACES = re.compile(r"[ \t]+")
_MANY_NEWLINES = re.compile(r"\n{3,}")
_MAX_LOG_TEXT = 200


# --------------------------------------------------------------------------
# Diagnostics and QML plain-text sanitization
# --------------------------------------------------------------------------

def log_diag(message: str, err_stream=None) -> None:
    """Write one sanitized diagnostic line to stderr."""
    stream = sys.stderr if err_stream is None else err_stream
    text = _CONTROL_INLINE.sub(" ", str(message)).strip()[:_MAX_LOG_TEXT]
    try:
        stream.write("ai-monitor: " + text + "\n")
        stream.flush()
    except (OSError, ValueError):
        pass


def clean_text(value, cap: int = 300, *, multiline: bool = False) -> str:
    """Return plain text for QML: strip control chars and <, >, &, cap length."""
    if value is None:
        return ""
    text = str(value)
    if len(text) > cap * 4 + 4096:
        text = text[: cap * 4 + 4096]
    text = text.translate(_MARKUP_CHARS)
    if multiline:
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
        text = _CONTROL_MULTI.sub("", text)
        lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
        text = _MANY_NEWLINES.sub("\n\n", "\n".join(lines)).strip()
    else:
        text = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")
        text = _CONTROL_INLINE.sub("", text)
        text = _SPACES.sub(" ", text).strip()
    if len(text) > cap:
        text = text[: max(1, cap - 1)].rstrip() + "…"
    return text


def clean_code(value, cap: int) -> str:
    """Plain text that is copied verbatim (config snippets, rule text).

    Control characters are removed, but indentation and < > & are kept, so the
    text still works when pasted.  QML must display it as Text.PlainText.
    """
    if value is None:
        return ""
    text = str(value)[: cap + 1024]
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    text = _CONTROL_MULTI.sub("", text)
    if len(text) > cap:
        text = text[: max(1, cap - 1)] + "…"
    return text


def _clean_opt(value, cap: int, *, multiline: bool = False) -> str | None:
    if value is None:
        return None
    cleaned = clean_text(value, cap, multiline=multiline)
    return cleaned if cleaned else None


def _clean_req_id(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        cleaned = clean_text(value, STR_CAPS["id"])
        return cleaned if cleaned else None
    return None


def _clean_int(value, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _clean_nullable_int(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _clean_nullable_float(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return round(num, 6)


def _clean_share(value) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(num):
        return 0.0
    return round(max(0.0, min(1.0, num)), 4)


def _clean_str_list(values, item_cap: int, max_items: int) -> tuple[list[str], bool]:
    if not isinstance(values, (list, tuple)):
        return [], False
    truncated = len(values) > max_items
    out = []
    for raw in values[:max_items]:
        item = clean_text(raw, item_cap)
        if item:
            out.append(item)
    return out, truncated


def _sanitize_work(work: dict) -> tuple[dict, bool]:
    if not isinstance(work, dict):
        return {}, False
    highlights, h_trunc = _clean_str_list(
        work.get("highlights"), STR_CAPS["highlight"], MAX_HIGHLIGHTS
    )
    tags, t_trunc = _clean_str_list(work.get("tags"), STR_CAPS["tag"], MAX_TAGS)
    truncated = h_trunc or t_trunc
    out = {
        "id": clean_text(work.get("id"), STR_CAPS["id"]),
        "title": clean_text(work.get("title"), STR_CAPS["title"]),
        "topic": clean_text(work.get("topic") or "General", STR_CAPS["topic"]),
        "description": _clean_opt(work.get("description"), STR_CAPS["description"], multiline=True),
        "summary": _clean_opt(work.get("summary"), STR_CAPS["summary"], multiline=True),
        "status": clean_text(work.get("status"), STR_CAPS["status"]),
        "outcome": _clean_opt(work.get("outcome"), STR_CAPS["outcome"]),
        "agent": _clean_opt(work.get("agent"), STR_CAPS["agent"]),
        "model": _clean_opt(work.get("model"), STR_CAPS["model"]),
        "client": _clean_opt(work.get("client"), STR_CAPS["client"]),
        "language": _clean_opt(work.get("language"), STR_CAPS["language"]),
        "started_at": _clean_opt(work.get("started_at"), STR_CAPS["timestamp"]),
        "updated_at": _clean_opt(work.get("updated_at"), STR_CAPS["timestamp"]),
        "ended_at": _clean_opt(work.get("ended_at"), STR_CAPS["timestamp"]),
        "revision": _clean_int(work.get("revision"), 0),
        "active_seconds": _clean_int(work.get("active_seconds"), 0),
        "paused_at": _clean_opt(work.get("paused_at"), STR_CAPS["timestamp"]),
        "input_tokens": _clean_nullable_int(work.get("input_tokens")),
        "output_tokens": _clean_nullable_int(work.get("output_tokens")),
        "cache_read_tokens": _clean_nullable_int(work.get("cache_read_tokens")),
        "cache_write_tokens": _clean_nullable_int(work.get("cache_write_tokens")),
        "reasoning_tokens": _clean_nullable_int(work.get("reasoning_tokens")),
        "cost_usd": _clean_nullable_float(work.get("cost_usd")),
        "billing": work.get("billing") if work.get("billing") in store_module.BILLING_TYPES else None,
        "billing_plan": _clean_opt(work.get("billing_plan"), store_module.BILLING_PLAN_CAP),
        "group": clean_text(work.get("group") or store_module.UNCATEGORISED_ID, 40),
        "repo_name": _clean_opt(work.get("repo_name"), STR_CAPS["repo_name"]),
        "repo_branch": _clean_opt(work.get("repo_branch"), STR_CAPS["repo_branch"]),
        "git_base_sha": store_module.clean_git_sha(work.get("git_base_sha")),
        "git_head_sha": store_module.clean_git_sha(work.get("git_head_sha")),
        "github_url": store_module.clean_repo_url(work.get("github_url")),
        "highlights": highlights,
        "tags": tags,
    }
    return out, truncated


def _sanitize_today(raw_today: dict) -> tuple[dict, bool]:
    if not isinstance(raw_today, dict):
        return _empty_today(), False
    truncated = False
    raw_live = raw_today.get("live") if isinstance(raw_today.get("live"), list) else []
    raw_done = raw_today.get("done") if isinstance(raw_today.get("done"), list) else []
    if len(raw_live) > MAX_TODAY_LIVE:
        truncated = True
    if len(raw_done) > MAX_TODAY_DONE:
        truncated = True

    live = []
    for item in raw_live[:MAX_TODAY_LIVE]:
        cleaned, item_trunc = _sanitize_work(item)
        live.append(cleaned)
        truncated = truncated or item_trunc

    done = []
    for item in raw_done[:MAX_TODAY_DONE]:
        cleaned, item_trunc = _sanitize_work(item)
        done.append(cleaned)
        truncated = truncated or item_trunc

    day = clean_text(raw_today.get("day") or _today_iso(), STR_CAPS["day"])
    return {"day": day, "live": live, "done": done}, truncated


def _sanitize_stats(raw_stats: dict) -> tuple[dict, bool]:
    if not isinstance(raw_stats, dict):
        return _empty_stats("7d"), False
    truncated = False
    raw_totals = raw_stats.get("totals") if isinstance(raw_stats.get("totals"), dict) else {}
    totals = {
        "works": _clean_int(raw_totals.get("works"), 0),
        "active_seconds": _clean_int(raw_totals.get("active_seconds"), 0),
        "input_tokens": _clean_nullable_int(raw_totals.get("input_tokens")),
        "output_tokens": _clean_nullable_int(raw_totals.get("output_tokens")),
        "cache_read_tokens": _clean_nullable_int(raw_totals.get("cache_read_tokens")),
        "cache_write_tokens": _clean_nullable_int(raw_totals.get("cache_write_tokens")),
        "reasoning_tokens": _clean_nullable_int(raw_totals.get("reasoning_tokens")),
        "works_with_tokens": _clean_int(raw_totals.get("works_with_tokens"), 0),
        "cost_usd": _clean_nullable_float(raw_totals.get("cost_usd")),
    }

    def clean_groups(key_name: str) -> list[dict]:
        nonlocal truncated
        raw = raw_stats.get(key_name) if isinstance(raw_stats.get(key_name), list) else []
        if len(raw) > MAX_STATS_GROUPS:
            truncated = True
        out = []
        for entry in raw[:MAX_STATS_GROUPS]:
            if not isinstance(entry, dict):
                continue
            item = {
                "key": clean_text(entry.get("key") or "unknown", STR_CAPS["key"]),
                "works": _clean_int(entry.get("works"), 0),
                "active_seconds": _clean_int(entry.get("active_seconds"), 0),
                "share": _clean_share(entry.get("share")),
            }
            if "group" in entry:
                item["group"] = clean_text(entry.get("group") or store_module.UNCATEGORISED_ID, 40)
            if "color" in entry and isinstance(entry.get("color"), str) and store_module.GROUP_COLOR_RE.fullmatch(entry["color"]):
                item["color"] = entry["color"].lower()
            if "input_tokens" in entry:
                item["input_tokens"] = _clean_nullable_int(entry.get("input_tokens"))
            if "output_tokens" in entry:
                item["output_tokens"] = _clean_nullable_int(entry.get("output_tokens"))
            out.append(item)
        return out

    def _clean_color(value, fallback: str = "#6e738d") -> str:
        if isinstance(value, str) and store_module.GROUP_COLOR_RE.fullmatch(value):
            return value.lower()
        return fallback

    def _clean_icon(value, fallback: str = "folder") -> str:
        if isinstance(value, str) and value in store_module.GROUP_ICONS:
            return value
        return fallback

    by_agent = clean_groups("by_agent")
    by_topic = clean_groups("by_topic")

    by_group = []
    raw_by_group = raw_stats.get("by_group") if isinstance(raw_stats.get("by_group"), list) else []
    for entry in raw_by_group[:MAX_DAILY_GROUPS]:
        if not isinstance(entry, dict):
            continue
        secs = _clean_int(entry.get("seconds") if entry.get("seconds") is not None
                          else entry.get("active_seconds"), 0)
        topics_clean = []
        for t in (entry.get("topics") or [])[:10]:
            if not isinstance(t, dict):
                continue
            topics_clean.append({
                "topic": clean_text(t.get("topic") or "General", STR_CAPS["topic"]),
                "topic_key": clean_text(t.get("topic_key") or t.get("key") or "", STR_CAPS["key"]),
                "works": _clean_int(t.get("works"), 0),
                "seconds": _clean_int(t.get("seconds"), 0),
                "cost_usd": _clean_nullable_float(t.get("cost_usd") if "cost_usd" in t else t.get("cost")),
            })
        by_group.append({
            "id": clean_text(entry.get("id") or store_module.UNCATEGORISED_ID, 40),
            "name": clean_text(entry.get("name") or "Uncategorised", store_module.GROUP_NAME_CAP),
            "color": _clean_color(entry.get("color")),
            "icon": _clean_icon(entry.get("icon")),
            "works": _clean_int(entry.get("works"), 0),
            "seconds": secs,
            "active_seconds": secs,
            "tokens": _clean_int(entry.get("tokens"), 0),
            "cost_usd": _clean_nullable_float(entry.get("cost_usd")),
            "share": _clean_share(entry.get("share")),
            "topics": topics_clean,
        })

    by_billing = []
    raw_billing = raw_stats.get("by_billing") if isinstance(raw_stats.get("by_billing"), list) else []
    for entry in raw_billing[:20]:
        if not isinstance(entry, dict):
            continue
        key = entry.get("key") if entry.get("key") in store_module.BILLING_TYPES else "unset"
        plan = entry.get("plan") if key == "subscription" else None
        by_billing.append({
            "key": key,
            "plan": _clean_opt(plan, store_module.BILLING_PLAN_CAP),
            "works": _clean_int(entry.get("works"), 0),
            "active_seconds": _clean_int(entry.get("active_seconds"), 0),
            "cost_usd": _clean_nullable_float(entry.get("cost_usd")),
        })

    raw_daily = raw_stats.get("daily") if isinstance(raw_stats.get("daily"), list) else []
    if len(raw_daily) > MAX_DAILY_DAYS:
        truncated = True
        raw_daily = raw_daily[-MAX_DAILY_DAYS:]
    daily = []
    for entry in raw_daily:
        if not isinstance(entry, dict):
            continue
        raw_map = entry.get("by_agent") if isinstance(entry.get("by_agent"), dict) else {}
        if len(raw_map) > MAX_DAILY_AGENTS:
            truncated = True
        clean_map: dict[str, int] = {}
        for agent_name, secs in list(raw_map.items())[:MAX_DAILY_AGENTS]:
            k = clean_text(agent_name, STR_CAPS["agent"]) or "unknown"
            clean_map[k] = clean_map.get(k, 0) + _clean_int(secs, 0)
        raw_gmap = entry.get("by_group") if isinstance(entry.get("by_group"), dict) else {}
        clean_gmap: dict[str, int] = {}
        for gid, secs in list(raw_gmap.items())[:MAX_DAILY_GROUPS]:
            gk = clean_text(gid, 40) or store_module.UNCATEGORISED_ID
            clean_gmap[gk] = clean_gmap.get(gk, 0) + _clean_int(secs, 0)
        raw_tmap = entry.get("tokens_by_agent") if isinstance(entry.get("tokens_by_agent"), dict) else {}
        clean_tmap: dict[str, int] = {}
        for agent_name, toks in list(raw_tmap.items())[:MAX_DAILY_AGENTS]:
            k = clean_text(agent_name, STR_CAPS["agent"]) or "unknown"
            clean_tmap[k] = clean_tmap.get(k, 0) + _clean_int(toks, 0)
        raw_tgmap = entry.get("tokens_by_group") if isinstance(entry.get("tokens_by_group"), dict) else {}
        clean_tgmap: dict[str, int] = {}
        for gid, toks in list(raw_tgmap.items())[:MAX_DAILY_GROUPS]:
            gk = clean_text(gid, 40) or store_module.UNCATEGORISED_ID
            clean_tgmap[gk] = clean_tgmap.get(gk, 0) + _clean_int(toks, 0)
        raw_cmap = entry.get("cost_by_agent") if isinstance(entry.get("cost_by_agent"), dict) else {}
        clean_cmap: dict[str, float] = {}
        for agent_name, cost_v in list(raw_cmap.items())[:MAX_DAILY_AGENTS]:
            k = clean_text(agent_name, STR_CAPS["agent"]) or "unknown"
            cv = _clean_nullable_float(cost_v)
            if cv is not None and cv > 0:
                clean_cmap[k] = round(clean_cmap.get(k, 0.0) + cv, 6)
        raw_cgmap = entry.get("cost_by_group") if isinstance(entry.get("cost_by_group"), dict) else {}
        clean_cgmap: dict[str, float] = {}
        for gid, cost_v in list(raw_cgmap.items())[:MAX_DAILY_GROUPS]:
            gk = clean_text(gid, 40) or store_module.UNCATEGORISED_ID
            cv = _clean_nullable_float(cost_v)
            if cv is not None and cv > 0:
                clean_cgmap[gk] = round(clean_cgmap.get(gk, 0.0) + cv, 6)
        daily.append({
            "day": clean_text(entry.get("day"), STR_CAPS["day"]),
            "active_seconds": _clean_int(entry.get("active_seconds"), 0),
            "by_agent": clean_map,
            "by_group": clean_gmap,
            "tokens": _clean_int(entry.get("tokens"), 0),
            "tokens_by_agent": clean_tmap,
            "tokens_by_group": clean_tgmap,
            "cost_usd": _clean_nullable_float(entry.get("cost_usd")) or 0.0,
            "cost_by_agent": clean_cmap,
            "cost_by_group": clean_cgmap,
        })

    raw_weekly = raw_stats.get("group_weekly") if isinstance(raw_stats.get("group_weekly"), list) else []
    if len(raw_weekly) > MAX_GROUP_WEEKLY:
        truncated = True
        raw_weekly = raw_weekly[-MAX_GROUP_WEEKLY:]
    group_weekly = []
    for entry in raw_weekly:
        if not isinstance(entry, dict):
            continue
        raw_gmap = entry.get("by_group") if isinstance(entry.get("by_group"), dict) else {}
        clean_gmap = {}
        for gid, secs in list(raw_gmap.items())[:MAX_DAILY_GROUPS]:
            gk = clean_text(gid, 40) or store_module.UNCATEGORISED_ID
            clean_gmap[gk] = clean_gmap.get(gk, 0) + _clean_int(secs, 0)
        group_weekly.append({
            "week": clean_text(entry.get("week"), 16),
            "active_seconds": _clean_int(entry.get("active_seconds"), 0),
            "by_group": clean_gmap,
        })

    raw_ga = raw_stats.get("group_agent") if isinstance(raw_stats.get("group_agent"), list) else []
    if len(raw_ga) > MAX_GROUP_AGENT:
        truncated = True
    group_agent = []
    for entry in raw_ga[:MAX_GROUP_AGENT]:
        if not isinstance(entry, dict):
            continue
        group_agent.append({
            "group": clean_text(entry.get("group") or store_module.UNCATEGORISED_ID, 40),
            "group_name": clean_text(entry.get("group_name") or "Uncategorised", store_module.GROUP_NAME_CAP),
            "color": _clean_color(entry.get("color")),
            "agent": clean_text(entry.get("agent") or "unknown", STR_CAPS["agent"]),
            "works": _clean_int(entry.get("works"), 0),
            "seconds": _clean_int(entry.get("seconds"), 0),
            "cost_usd": _clean_nullable_float(entry.get("cost_usd")),
        })

    raw_trend = raw_stats.get("group_trend") if isinstance(raw_stats.get("group_trend"), list) else []
    group_trend = []
    for entry in raw_trend[:MAX_DAILY_GROUPS]:
        if not isinstance(entry, dict):
            continue
        curr = _clean_int(entry.get("current_seconds"), 0)
        prev = _clean_int(entry.get("previous_seconds"), 0)
        group_trend.append({
            "id": clean_text(entry.get("id") or store_module.UNCATEGORISED_ID, 40),
            "name": clean_text(entry.get("name") or "Uncategorised", store_module.GROUP_NAME_CAP),
            "color": _clean_color(entry.get("color")),
            "icon": _clean_icon(entry.get("icon")),
            "current_seconds": curr,
            "previous_seconds": prev,
            "delta_seconds": curr - prev,
        })

    period = clean_text(raw_stats.get("period") or "7d", 16)
    group_filter = _clean_opt(raw_stats.get("group"), 40)
    return {
        "period": period,
        "group": group_filter,
        "totals": totals,
        "by_agent": by_agent,
        "by_topic": by_topic,
        "by_group": by_group,
        "by_billing": by_billing,
        "daily": daily,
        "group_weekly": group_weekly,
        "group_agent": group_agent,
        "group_trend": group_trend,
    }, truncated


def _sanitize_agent(entry: dict) -> dict:
    if not isinstance(entry, dict):
        return {}
    return {
        "id": clean_text(entry.get("id"), STR_CAPS["id"]),
        "label": clean_text(entry.get("label"), STR_CAPS["label"]),
        "mode": clean_text(entry.get("mode"), STR_CAPS["mode"]),
        "installed": bool(entry.get("installed", False)),
        "connected": bool(entry.get("connected", False)),
        "rule": bool(entry.get("rule", False)),
        "config_path": _clean_opt(entry.get("config_path"), STR_CAPS["path"]),
        "rule_path": _clean_opt(entry.get("rule_path"), STR_CAPS["path"]),
        "problem": _clean_opt(entry.get("problem"), STR_CAPS["problem"]),
    }


def _warning(entry) -> dict:
    """{"warning": text} when connect.py reported a partial result (e.g. a rule
    block it could not remove), else {}."""
    text = entry.get("warning") if isinstance(entry, dict) else None
    text = clean_text(text, STR_CAPS["warning"]) if isinstance(text, str) else ""
    return {"warning": text} if text else {}


def _sanitize_agents(raw_agents) -> tuple[list[dict], bool]:
    if not isinstance(raw_agents, list):
        return [], False
    truncated = len(raw_agents) > MAX_AGENTS
    out = [_sanitize_agent(a) for a in raw_agents[:MAX_AGENTS] if isinstance(a, dict)]
    return out, truncated


def _sanitize_guide(raw_guide: dict) -> dict:
    if not isinstance(raw_guide, dict):
        return {"title": "", "steps": [], "config_snippet": "", "rule_text": ""}
    steps, _ = _clean_str_list(raw_guide.get("steps"), STR_CAPS["step"], MAX_GUIDE_STEPS)
    return {
        "title": clean_text(raw_guide.get("title"), STR_CAPS["title"]),
        "steps": steps,
        "config_snippet": clean_code(raw_guide.get("config_snippet"), STR_CAPS["snippet"]),
        "rule_text": clean_code(raw_guide.get("rule_text"), STR_CAPS["snippet"]),
    }


def _sanitize_history(raw_days: list[dict]) -> tuple[list[dict], bool]:
    if not isinstance(raw_days, list):
        return [], False
    truncated = len(raw_days) > MAX_HISTORY_DAYS
    days_out = []
    for entry in raw_days[:MAX_HISTORY_DAYS]:
        if not isinstance(entry, dict):
            continue
        raw_works = entry.get("works") if isinstance(entry.get("works"), list) else []
        if len(raw_works) > MAX_HISTORY_WORKS_PER_DAY:
            truncated = True
        works_out = []
        for work in raw_works[:MAX_HISTORY_WORKS_PER_DAY]:
            cleaned, item_trunc = _sanitize_work(work)
            works_out.append(cleaned)
            truncated = truncated or item_trunc
        raw_tworks = entry.get("timeline_works")
        if isinstance(raw_tworks, list):
            if len(raw_tworks) > MAX_HISTORY_WORKS_PER_DAY:
                truncated = True
            tworks_out = []
            for work in raw_tworks[:MAX_HISTORY_WORKS_PER_DAY]:
                cleaned, item_trunc = _sanitize_work(work)
                tworks_out.append(cleaned)
                truncated = truncated or item_trunc
        else:
            tworks_out = list(works_out)
        days_out.append({
            "day": clean_text(entry.get("day"), STR_CAPS["day"]),
            "works": works_out,
            "timeline_works": tworks_out,
        })
    return days_out, truncated


def _today_iso() -> str:
    return _dt.datetime.now().astimezone().date().isoformat()


def _empty_today() -> dict:
    return {"day": _today_iso(), "live": [], "done": []}


def _empty_stats(period: str = "7d") -> dict:
    return {
        "period": period,
        "group": None,
        "totals": {
            "works": 0,
            "active_seconds": 0,
            "input_tokens": None,
            "output_tokens": None,
            "cache_read_tokens": None,
            "cache_write_tokens": None,
            "reasoning_tokens": None,
            "works_with_tokens": 0,
            "cost_usd": None,
        },
        "by_agent": [],
        "by_topic": [],
        "by_group": [],
        "by_billing": [],
        "daily": [],
        "group_weekly": [],
        "group_agent": [],
        "group_trend": [],
    }


def _sanitize_topic_groups_for_ui(groups: list[dict]) -> list[dict]:
    out = []
    for idx, g in enumerate(groups[:store_module.MAX_TOPIC_GROUPS]):
        disp = store_module.group_display(g, idx)
        topics_ui = []
        for tkey in (g.get("topics") or [])[:store_module.MAX_GROUP_TOPICS]:
            if isinstance(tkey, str) and tkey:
                topics_ui.append({
                    "id": tkey.encode("utf-8").hex(),
                    "key": clean_text(tkey, STR_CAPS["key"]) or "…",
                })
        rules_ui = []
        for r in (g.get("rules") or [])[:store_module.MAX_GROUP_RULES]:
            if isinstance(r, dict):
                rules_ui.append({
                    "field": r.get("field") or "topic",
                    "match": r.get("match") or "contains",
                    "text": clean_code(r.get("text") or "", store_module.GROUP_RULE_TEXT_CAP),
                })
        out.append({
            "id": g["id"],
            "name": clean_text(disp["name"], store_module.GROUP_NAME_CAP) or g["id"],
            "raw_name": clean_text(g.get("name") or "", store_module.GROUP_NAME_CAP),
            "color": disp["color"],
            "raw_color": g.get("color") or "",
            "icon": disp["icon"],
            "raw_icon": g.get("icon") or "",
            "is_default": g["id"] in store_module._DEFAULT_GROUPS_BY_ID,
            "topics": topics_ui,
            "rules": rules_ui,
        })
    return out


# --------------------------------------------------------------------------
# Size-bounded serialization (<= 256 KiB, drop oldest items first)
# --------------------------------------------------------------------------

def _encode_line(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")


def enforce_snapshot_cap(snapshot: dict, max_bytes: int = MAX_SNAPSHOT_BYTES) -> dict:
    """Ensure snapshot encodes to <= max_bytes by dropping oldest items first."""
    if len(_encode_line(snapshot)) <= max_bytes:
        return snapshot

    snap = dict(snapshot)
    today_obj = dict(snap.get("today") or _empty_today())
    today_obj["live"] = list(today_obj.get("live") or [])
    today_obj["done"] = list(today_obj.get("done") or [])
    snap["today"] = today_obj

    stats_obj = dict(snap.get("stats7") or _empty_stats("7d"))
    stats_obj["daily"] = list(stats_obj.get("daily") or [])
    stats_obj["by_topic"] = list(stats_obj.get("by_topic") or [])
    stats_obj["by_agent"] = list(stats_obj.get("by_agent") or [])
    stats_obj["by_group"] = list(stats_obj.get("by_group") or [])
    stats_obj["group_weekly"] = list(stats_obj.get("group_weekly") or [])
    stats_obj["group_agent"] = list(stats_obj.get("group_agent") or [])
    stats_obj["group_trend"] = list(stats_obj.get("group_trend") or [])
    snap["stats7"] = stats_obj

    snap["agents"] = list(snap.get("agents") or [])
    snap["truncated"] = True

    # 1. Drop oldest finished items from today.done (sorted newest-first -> end is oldest),
    # keeping the newest item until secondary stats and metadata have been shed.
    while len(today_obj["done"]) > 1 and len(_encode_line(snap)) > max_bytes:
        today_obj["done"].pop()

    # 2. Drop oldest live items from today.live (sorted newest-first -> end is oldest),
    # keeping the newest item until secondary stats and metadata have been shed.
    while len(today_obj["live"]) > 1 and len(_encode_line(snap)) > max_bytes:
        today_obj["live"].pop()

    # 3. Drop oldest days from stats7.daily (sorted oldest-first -> index 0 is oldest).
    while stats_obj["daily"] and len(_encode_line(snap)) > max_bytes:
        stats_obj["daily"].pop(0)

    # 4. Drop secondary stats series, then smallest groups, then agents.
    for container, key in (
        (stats_obj, "group_agent"),
        (stats_obj, "group_weekly"),
        (stats_obj, "group_trend"),
        (stats_obj, "by_group"),
        (stats_obj, "by_topic"),
        (stats_obj, "by_agent"),
        (snap, "agents"),
    ):
        lst = container[key]
        while lst and len(_encode_line(snap)) > max_bytes:
            lst.pop()

    # 5. Drop non-essential metadata before ever emptying today.done / today.live.
    for meta_key in ("agent_activity", "topic_groups", "impact_factors", "token_collection"):
        if len(_encode_line(snap)) <= max_bytes:
            break
        if meta_key in snap:
            snap[meta_key] = {} if meta_key != "topic_groups" else []

    # 6. Last resort under extreme byte pressure: drop the remaining today items.
    while today_obj["done"] and len(_encode_line(snap)) > max_bytes:
        today_obj["done"].pop()
    while today_obj["live"] and len(_encode_line(snap)) > max_bytes:
        today_obj["live"].pop()

    if len(_encode_line(snap)) <= max_bytes:
        return snap

    return {
        "v": PROTOCOL_VERSION,
        "type": "snapshot",
        "today": _empty_today(),
        "stats7": _empty_stats("7d"),
        "agents": [],
        "error": clean_text(snap.get("error"), STR_CAPS["error"]) or None,
        "truncated": True,
    }


def enforce_result_cap(result: dict, max_bytes: int = MAX_RESULT_BYTES) -> dict:
    """Ensure a command result encodes to <= max_bytes, dropping oldest items first."""
    if len(_encode_line(result)) <= max_bytes:
        return result

    res = dict(result)
    res["truncated"] = True

    # History result: days are newest-first. Drop redundant timeline_works first
    # so work cards (and pagination cursors) are preserved whenever possible.
    if isinstance(res.get("days"), list):
        days = [{"day": d.get("day"), "works": list(d.get("works") or []),
                 "timeline_works": list(d.get("timeline_works") or d.get("works") or [])}
                for d in res["days"] if isinstance(d, dict)]
        res["days"] = days
        before_count = sum(len(d["works"]) for d in days)
        # Pass 1: drop timeline_works arrays (newest-safe: cards remain complete).
        for d in reversed(days):
            if len(_encode_line(res)) <= max_bytes:
                break
            d.pop("timeline_works", None)
        # Pass 2: if still over max_bytes, drop oldest work cards from the end.
        while days and len(_encode_line(res)) > max_bytes:
            last = days[-1]
            if last["works"]:
                last["works"].pop()
            if not last["works"]:
                days.pop()
        # Reconcile shown_count, has_more, and next_cursor with actually-returned cards.
        kept_works = [w for d in days for w in d["works"] if isinstance(w, dict)]
        after_count = len(kept_works)
        if "shown_count" in res:
            res["shown_count"] = after_count
        if after_count < before_count:
            if kept_works:
                oldest = min(
                    kept_works,
                    key=lambda w: (w.get("started_at") or "", w.get("id") or ""),
                )
                if oldest.get("started_at") and oldest.get("id"):
                    res["has_more"] = True
                    res["next_cursor"] = {
                        "before_started_at": oldest["started_at"],
                        "before_id": oldest["id"],
                    }
                else:
                    res["has_more"] = False
                    res["next_cursor"] = None
            else:
                res["has_more"] = False
                res["next_cursor"] = None
        if len(_encode_line(res)) <= max_bytes:
            return res

    # Stats result: drop oldest daily entries, then smallest groups.
    if isinstance(res.get("stats"), dict):
        st = dict(res["stats"])
        st["daily"] = list(st.get("daily") or [])
        st["by_topic"] = list(st.get("by_topic") or [])
        st["by_agent"] = list(st.get("by_agent") or [])
        st["by_group"] = list(st.get("by_group") or [])
        st["group_weekly"] = list(st.get("group_weekly") or [])
        st["group_agent"] = list(st.get("group_agent") or [])
        st["group_trend"] = list(st.get("group_trend") or [])
        res["stats"] = st
        while st["daily"] and len(_encode_line(res)) > max_bytes:
            st["daily"].pop(0)
        for key in ("group_agent", "group_weekly", "group_trend", "by_group", "by_topic", "by_agent"):
            while st[key] and len(_encode_line(res)) > max_bytes:
                st[key].pop()
        if len(_encode_line(res)) <= max_bytes:
            return res

    # Analyze result: trim headings first, then drop lowest-weight items while keeping partial analysis.
    if isinstance(res.get("analysis"), dict):
        an = dict(res["analysis"])
        an["rules"] = [dict(r) for r in (an.get("rules") or []) if isinstance(r, dict)]
        an["skills"] = [dict(s) for s in (an.get("skills") or []) if isinstance(s, dict)]
        an["mcps"] = [dict(m) for m in (an.get("mcps") or []) if isinstance(m, dict)]
        an["assistants"] = list(an.get("assistants") or [])
        an["tips"] = list(an.get("tips") or [])
        an["truncated"] = True
        res["analysis"] = an
        for s in an["skills"]:
            if s.get("headings"):
                s["headings"] = []
        for r in an["rules"]:
            if r.get("headings"):
                r["headings"] = []
        if len(_encode_line(res)) <= max_bytes:
            return res
        for key in ("skills", "mcps", "rules", "tips", "assistants"):
            while an[key] and len(_encode_line(res)) > max_bytes:
                an[key].pop()
        if len(_encode_line(res)) <= max_bytes:
            return res

    return {
        "v": PROTOCOL_VERSION,
        "type": "result",
        "id": res.get("id"),
        "cmd": res.get("cmd"),
        "ok": bool(res.get("ok", False)),
        "message": clean_text(res.get("message") or "Result shortened.", STR_CAPS["message"]),
        "truncated": True,
    }



# --------------------------------------------------------------------------
# Settings file ($XDG_CONFIG_HOME/ai-monitor/config.json)
# --------------------------------------------------------------------------

class SettingsError(Exception):
    """Readable reason the settings could not be saved."""


def _check_own_dir(path: str) -> None:
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise SettingsError("The settings folder is not a plain folder.")
    if st.st_uid != os.geteuid():
        raise SettingsError("The settings folder belongs to another account.")
    if st.st_mode & 0o022:
        raise SettingsError("Other accounts can change the settings folder.")


def read_settings() -> dict:
    """{"retention_days": int|None, "agents_read_history": bool, "ui_mode": str, "problem": str|None}
    as the store and the MCP server read them (an unusable file: read history off)."""
    config = store_module._read_config()
    read_history = store_module.agents_read_history(config) if config is not None else False
    mode = store_module.ui_mode(config) if config is not None else store_module.DEFAULT_UI_MODE
    if config is None:
        return {"retention_days": store_module.DEFAULT_RETENTION_DAYS,
                "agents_read_history": False,
                "ui_mode": store_module.DEFAULT_UI_MODE,
                "problem": "The settings file " + store_module.config_path() + " cannot be used "
                           "(damaged, or other accounts can change it or its folder), so old "
                           "works are not deleted and nothing is saved. Fix or delete it."}
    value = config.get("retention_days", store_module.DEFAULT_RETENTION_DAYS)
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
        return {"retention_days": store_module.DEFAULT_RETENTION_DAYS,
                "agents_read_history": read_history,
                "ui_mode": mode,
                "problem": "The settings file holds an unknown history length, so old works "
                           "are not deleted. Saving a choice here fixes it."}
    return {"retention_days": value, "agents_read_history": read_history,
            "ui_mode": mode, "problem": None}


def write_settings(retention_days) -> str:
    """Set retention_days in config.json (see write_config)."""
    return write_config(lambda data: data.__setitem__("retention_days", retention_days))


def write_billing(agent_id: str, kind, plan) -> str:
    """Set (kind not None) or remove (kind None) config.json billing[agent_id]."""
    def change(data):
        billing = data.get("billing") if isinstance(data.get("billing"), dict) else {}
        billing = dict(billing)
        if kind is None:
            billing.pop(agent_id, None)
        else:
            entry = {"type": kind}
            if kind == "subscription" and plan:
                entry["plan"] = plan
            billing[agent_id] = entry
        data["billing"] = billing
    return write_config(change)


def write_token_collection(agent_id: str, enabled: bool) -> str:
    """Set config.json token_collection[agent_id] = bool(enabled)."""
    def change(data):
        tc = data.get("token_collection") if isinstance(data.get("token_collection"), dict) else {}
        tc = dict(tc)
        tc[agent_id] = bool(enabled)
        data["token_collection"] = tc
    return write_config(change)


def write_impact_estimates_enabled(enabled: bool) -> str:
    """Set config.json impact_estimates_enabled = bool(enabled)."""
    return write_config(lambda data: data.__setitem__("impact_estimates_enabled", bool(enabled)))


def _sanitize_impact_table(table: dict) -> dict:
    if not isinstance(table, dict):
        return {}
    sources_out = []
    for src in (table.get("sources") or [])[:12]:
        if not isinstance(src, dict):
            continue
        url = str(src.get("url") or "").strip()
        if not url.startswith("https://") or len(url) > 300:
            url = ""
        sources_out.append({
            "name": clean_text(src.get("name"), 120),
            "url": url,
            "published_date": clean_text(src.get("published_date"), 32),
            "scope_note": clean_text(src.get("scope_note"), 300),
        })

    def _clean_range(key: str) -> dict:
        r = table.get(key) if isinstance(table.get(key), dict) else {}
        return {
            "low": _clean_nullable_float(r.get("low")) or 0.0,
            "mid": _clean_nullable_float(r.get("mid")) or 0.0,
            "high": _clean_nullable_float(r.get("high")) or 0.0,
        }

    crw = _clean_nullable_float(table.get("cache_read_weight"))
    return {
        "schema_version": _clean_int(table.get("schema_version"), impact_module.SCHEMA_VERSION),
        "version": clean_text(table.get("version"), 64),
        "updated_at": clean_text(table.get("updated_at"), 32),
        "energy_unit": clean_text(table.get("energy_unit") or impact_module.ENERGY_UNIT, 32),
        "water_unit": clean_text(table.get("water_unit") or impact_module.WATER_UNIT, 32),
        "energy_wh_per_1k_tokens": _clean_range("energy_wh_per_1k_tokens"),
        "direct_water_ml_per_1k_tokens": _clean_range("direct_water_ml_per_1k_tokens"),
        "indirect_water_ml_per_1k_tokens": _clean_range("indirect_water_ml_per_1k_tokens"),
        "cache_read_weight": 0.1 if crw is None else max(0.0, min(1.0, crw)),
        "workload_basis": clean_text(table.get("workload_basis"), 400),
        "sources": sources_out,
    }


def _sanitize_impact_snapshot(table: dict) -> dict:
    """Compact calculation-only subset for every-2s snapshots (full sources via impact_status)."""
    full = _sanitize_impact_table(table)
    return {
        "version": full["version"],
        "updated_at": full["updated_at"],
        "energy_wh_per_1k_tokens": full["energy_wh_per_1k_tokens"],
        "direct_water_ml_per_1k_tokens": full["direct_water_ml_per_1k_tokens"],
        "indirect_water_ml_per_1k_tokens": full["indirect_water_ml_per_1k_tokens"],
        "cache_read_weight": full["cache_read_weight"],
    }


def _impact_status_payload() -> dict:
    snap = impact_module.read_factors()
    return {
        "enabled": store_module.impact_estimates_enabled(),
        "is_custom": bool(snap.get("is_custom")),
        "can_rollback": bool(snap.get("can_rollback")),
        "problem": _clean_opt(snap.get("problem"), STR_CAPS["problem"]),
        "table": _sanitize_impact_table(snap.get("table") or impact_module.default_factor_table()),
        "research_prompt": impact_module.STATIC_RESEARCH_PROMPT,
    }


def _sanitize_agent_activity(raw: dict, now_ts: int) -> tuple[dict, int]:
    out = {}
    receiving_count = 0
    window = store_module.RECEIVING_WINDOW_SECONDS
    for key, info in list((raw or {}).items())[:MAX_AGENTS]:
        if not isinstance(key, str) or not isinstance(info, dict):
            continue
        ck = clean_text(key, STR_CAPS["id"])
        if not ck:
            continue
        last_at = _clean_opt(info.get("last_at"), STR_CAPS["timestamp"])
        last_receiving_at = (
            _clean_opt(info.get("last_receiving_at"), STR_CAPS["timestamp"])
            if "last_receiving_at" in info
            else last_at
        )
        has_open = bool(info.get("has_open"))
        is_receiving = has_open
        if not is_receiving and last_receiving_at:
            last_ts = reports._parse_iso_ts(last_receiving_at)
            if last_ts is not None and (now_ts - last_ts) <= window:
                is_receiving = True
        if is_receiving:
            receiving_count += 1
        out[ck] = {
            "last_at": last_at,
            "last_receiving_at": last_receiving_at,
            "last_title": clean_text(info.get("last_title"), STR_CAPS["title"]),
            "works": _clean_int(info.get("works"), 0),
            "has_open": has_open,
            "receiving": is_receiving,
        }
    return out, receiving_count


def read_billing() -> dict:
    """{agent id: {"type", "plan"}} from config.json; {} when unset or unusable."""
    config = store_module._read_config()
    billing = config.get("billing") if isinstance(config, dict) else None
    out = {}
    if not isinstance(billing, dict):
        return out
    for key, entry in billing.items():
        if not isinstance(key, str):
            continue
        if key not in BILLING_AGENT_IDS and not store_module.is_valid_agent_id(key):
            continue
        if not isinstance(entry, dict) or entry.get("type") not in store_module.BILLING_TYPES:
            continue
        plan = entry.get("plan") if entry.get("type") == "subscription" else None
        out[key] = {"type": entry["type"],
                    "plan": clean_text(plan, store_module.BILLING_PLAN_CAP) or None}
    return out


def write_muted_topic(topic: str, mute: bool) -> list:
    """Add (mute) or remove a topic in config.json "muted_topics" (normalized,
    at most store.MAX_MUTED_TOPICS); returns the new list."""
    key = store_module.topic_key(topic)
    result = []

    def change(data):
        current = store_module.muted_topics(data)
        if mute and key not in current:
            if len(current) >= store_module.MAX_MUTED_TOPICS:
                raise SettingsError(f"At most {store_module.MAX_MUTED_TOPICS} topics can be "
                                    "switched off. Switch another one on first.")
            current.append(key)
        elif not mute:
            current = [t for t in current if t != key]
        data["muted_topics"] = current
        result[:] = current

    write_config(change)
    return result


def read_topic_groups() -> tuple[list[dict], bool]:
    """(cleaned_groups, is_custom) from config.json."""
    config = store_module._read_config()
    is_custom = isinstance(config, dict) and "topic_groups" in config
    return store_module.topic_groups(config), is_custom


def _validate_rule_strict(rule) -> dict:
    if not isinstance(rule, dict):
        raise SettingsError("Rule must be an object.")
    field = rule.get("field")
    match = rule.get("match")
    text = rule.get("text")
    if field not in store_module.RULE_FIELDS:
        raise SettingsError("Rule field must be topic, title or agent.")
    if match not in store_module.RULE_MATCHES:
        raise SettingsError("Rule match must be contains, is or regex.")
    if not isinstance(text, str):
        raise SettingsError("Rule text must not be empty.")
    if match == "regex":
        ok, err = store_module.validate_group_regex(text)
        if not ok:
            raise SettingsError(err or "Invalid regular expression.")
        return {"field": field, "match": "regex", "text": text}
    cleaned = store_module._clean_rule_text(text)
    if not cleaned:
        raise SettingsError("Rule text must not be empty.")
    if len(cleaned) > store_module.GROUP_RULE_TEXT_CAP:
        raise SettingsError(f"Rule text must be at most {store_module.GROUP_RULE_TEXT_CAP} characters.")
    if not store_module._fold_text(cleaned):
        raise SettingsError("Rule text must not be empty.")
    return {"field": field, "match": match, "text": cleaned}


def _validate_group_color(value) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not store_module.GROUP_COLOR_RE.fullmatch(value):
        raise SettingsError("Colour must be a #rrggbb hex code or empty.")
    return value.lower()


def _validate_group_icon(value) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or value not in store_module.GROUP_ICONS:
        raise SettingsError("Unknown icon name.")
    return value


def _require_writable_topic_groups(data: dict) -> None:
    """Refuse topic_groups mutations when config.json carries an unknown version (§8.3)."""
    if store_module.topic_groups_version_unknown(data.get("topic_groups")):
        raise SettingsError(
            "Topic groups were made by a newer version of AI Monitor. "
            "Use Reset to default to replace them."
        )


def write_topic_groups(groups: list[dict] | None) -> list[dict]:
    """Save cleaned topic_groups into config.json, or remove the key when None (reset)."""
    if groups is None:
        write_config(lambda data: data.pop("topic_groups", None))
        return store_module.default_topic_groups()
    if not isinstance(groups, list):
        raise SettingsError("groups must be a list.")
    if len(groups) > store_module.MAX_TOPIC_GROUPS:
        raise SettingsError(f"At most {store_module.MAX_TOPIC_GROUPS} topic groups are allowed.")
    # Strictly validate regex rules and total pinned topics before cleaning/saving.
    seen_topics: set[str] = set()
    for entry in groups:
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("topics"), list):
            grp_topics = 0
            for t in entry["topics"]:
                if not isinstance(t, str) or not store_module.sanitize_text(t, store_module.CAPS["topic"]):
                    continue
                tk = store_module.topic_key(t)
                if not tk or tk in seen_topics:
                    continue
                grp_topics += 1
                if grp_topics > store_module.MAX_GROUP_TOPICS:
                    raise SettingsError(f"At most {store_module.MAX_GROUP_TOPICS} pinned topics per group.")
                seen_topics.add(tk)
                if len(seen_topics) > store_module.MAX_TOTAL_GROUP_TOPICS:
                    raise SettingsError(
                        f"Too many topic groups, topics or rules "
                        f"(at most {store_module.MAX_TOTAL_GROUP_TOPICS} pinned topics in total)."
                    )
        if isinstance(entry.get("rules"), list):
            for rule in entry["rules"]:
                if isinstance(rule, dict) and rule.get("match") == "regex":
                    _validate_rule_strict(rule)
    cleaned = store_module.clean_topic_groups({"version": 1, "groups": groups})

    def change(data):
        _require_writable_topic_groups(data)
        data["topic_groups"] = {"version": 1, "groups": cleaned}

    write_config(change)
    return cleaned


def pin_topic_to_group(topic: str, group_id: str | None) -> list[dict]:
    """Pin topic (by topic_key) into group_id, or unpin when group_id is None / uncategorised."""
    key = store_module.topic_key(topic)
    target_id = None if group_id in (None, "", store_module.UNCATEGORISED_ID) else str(group_id).strip()
    saved: list[dict] = []

    def change(data):
        _require_writable_topic_groups(data)
        groups = store_module.topic_groups(data)
        target = None
        for g in groups:
            g["topics"] = [t for t in g["topics"] if t != key]
            if target_id is not None and g["id"] == target_id:
                target = g
        if target_id is not None:
            if target is None:
                raise SettingsError("Unknown topic group.")
            if len(target["topics"]) >= store_module.MAX_GROUP_TOPICS:
                raise SettingsError(f"At most {store_module.MAX_GROUP_TOPICS} pinned topics per group.")
            total_pinned = sum(len(g["topics"]) for g in groups)
            if total_pinned >= store_module.MAX_TOTAL_GROUP_TOPICS:
                raise SettingsError(
                    f"Too many topic groups, topics or rules "
                    f"(at most {store_module.MAX_TOTAL_GROUP_TOPICS} pinned topics in total)."
                )
            target["topics"].append(key)
        data["topic_groups"] = {"version": 1, "groups": groups}
        saved[:] = groups

    write_config(change)
    return saved


def add_topic_group(name: str, color: str = "", icon: str = "") -> tuple[list[dict], dict]:
    clean_name = store_module.clean_group_name(name)
    if not clean_name:
        raise SettingsError("A group name is required.")
    clean_color = _validate_group_color(color)
    clean_icon = _validate_group_icon(icon)
    saved: list[dict] = []
    created: dict = {}

    def change(data):
        _require_writable_topic_groups(data)
        groups = store_module.topic_groups(data)
        if len(groups) >= store_module.MAX_TOPIC_GROUPS:
            raise SettingsError(f"At most {store_module.MAX_TOPIC_GROUPS} topic groups are allowed.")
        gid = store_module.new_group_id(g["id"] for g in groups)
        entry = {
            "id": gid,
            "name": clean_name,
            "color": clean_color,
            "icon": clean_icon,
            "topics": [],
            "rules": [],
        }
        groups.append(entry)
        data["topic_groups"] = {"version": 1, "groups": groups}
        saved[:] = groups
        created.update(entry)

    write_config(change)
    return saved, created


def update_topic_group(group_id: str, *, name=None, color=None, icon=None) -> list[dict]:
    saved: list[dict] = []

    def change(data):
        _require_writable_topic_groups(data)
        groups = store_module.topic_groups(data)
        target = next((g for g in groups if g["id"] == group_id), None)
        if target is None:
            raise SettingsError("Unknown topic group.")
        if name is not None:
            if not isinstance(name, str):
                raise SettingsError("Group name must be text.")
            cleaned_name = store_module.clean_group_name(name)
            if not cleaned_name and group_id not in store_module._DEFAULT_GROUPS_BY_ID:
                raise SettingsError("A group name is required.")
            target["name"] = cleaned_name
        if color is not None:
            target["color"] = _validate_group_color(color)
        if icon is not None:
            target["icon"] = _validate_group_icon(icon)
        data["topic_groups"] = {"version": 1, "groups": groups}
        saved[:] = groups

    write_config(change)
    return saved


def move_topic_group(group_id: str, direction: str) -> list[dict]:
    if direction not in ("up", "down"):
        raise SettingsError('direction must be "up" or "down".')
    saved: list[dict] = []

    def change(data):
        _require_writable_topic_groups(data)
        groups = store_module.topic_groups(data)
        idx = next((i for i, g in enumerate(groups) if g["id"] == group_id), None)
        if idx is None:
            raise SettingsError("Unknown topic group.")
        new_idx = idx - 1 if direction == "up" else idx + 1
        if 0 <= new_idx < len(groups):
            groups[idx], groups[new_idx] = groups[new_idx], groups[idx]
        data["topic_groups"] = {"version": 1, "groups": groups}
        saved[:] = groups

    write_config(change)
    return saved


def delete_topic_group(group_id: str) -> list[dict]:
    saved: list[dict] = []

    def change(data):
        _require_writable_topic_groups(data)
        groups = store_module.topic_groups(data)
        before = len(groups)
        groups = [g for g in groups if g["id"] != group_id]
        if len(groups) == before:
            raise SettingsError("Unknown topic group.")
        data["topic_groups"] = {"version": 1, "groups": groups}
        saved[:] = groups

    write_config(change)
    return saved


def add_topic_group_rule(group_id: str, field: str, match: str, text: str) -> list[dict]:
    rule = _validate_rule_strict({"field": field, "match": match, "text": text})
    saved: list[dict] = []

    def change(data):
        _require_writable_topic_groups(data)
        groups = store_module.topic_groups(data)
        target = next((g for g in groups if g["id"] == group_id), None)
        if target is None:
            raise SettingsError("Unknown topic group.")
        if len(target["rules"]) >= store_module.MAX_GROUP_RULES:
            raise SettingsError(f"At most {store_module.MAX_GROUP_RULES} rules per group.")
        target["rules"].append(rule)
        data["topic_groups"] = {"version": 1, "groups": groups}
        saved[:] = groups

    write_config(change)
    return saved


def update_topic_group_rule(
    group_id: str,
    index: int,
    field: str,
    match: str,
    text: str,
    old_rule: dict | None = None,
) -> list[dict]:
    rule = _validate_rule_strict({"field": field, "match": match, "text": text})
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise SettingsError("Invalid rule index.")
    if (not isinstance(old_rule, dict)
            or not isinstance(old_rule.get("field"), str)
            or not isinstance(old_rule.get("match"), str)
            or not isinstance(old_rule.get("text"), str)):
        raise SettingsError("Original rule is required to update a rule.")
    expected = {
        "field": old_rule["field"],
        "match": old_rule["match"],
        "text": old_rule["text"],
    }
    saved: list[dict] = []

    def change(data):
        _require_writable_topic_groups(data)
        groups = store_module.topic_groups(data)
        target = next((g for g in groups if g["id"] == group_id), None)
        if target is None:
            raise SettingsError("Unknown topic group.")
        if index >= len(target["rules"]):
            raise SettingsError("Unknown rule index.")
        current = target["rules"][index]
        if (current.get("field") != expected["field"]
                or current.get("match") != expected["match"]
                or current.get("text") != expected["text"]):
            raise SettingsError("Rule changed elsewhere. Review the updated rules and try again.")
        target["rules"][index] = rule
        data["topic_groups"] = {"version": 1, "groups": groups}
        saved[:] = groups

    write_config(change)
    return saved


def delete_topic_group_rule(group_id: str, index: int) -> list[dict]:
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise SettingsError("Invalid rule index.")
    saved: list[dict] = []

    def change(data):
        _require_writable_topic_groups(data)
        groups = store_module.topic_groups(data)
        target = next((g for g in groups if g["id"] == group_id), None)
        if target is None:
            raise SettingsError("Unknown topic group.")
        if index >= len(target["rules"]):
            raise SettingsError("Unknown rule index.")
        target["rules"].pop(index)
        data["topic_groups"] = {"version": 1, "groups": groups}
        saved[:] = groups

    write_config(change)
    return saved


def _open_config_lock(lock_path: str) -> int:
    """Open/create config.json.lock (0600, regular file, own user, never follow symlinks)."""
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise SettingsError("The settings lock file is a symbolic link.") from exc
        raise SettingsError("The settings lock file could not be opened.") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise SettingsError("The settings lock file is not a plain file.")
        if st.st_uid != os.geteuid():
            raise SettingsError("The settings lock file belongs to another account.")
        if st.st_mode & 0o022:
            raise SettingsError("Other accounts can change the settings lock file.")
        if stat.S_IMODE(st.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
    except BaseException:
        os.close(fd)
        raise
    return fd


def write_config(change) -> str:
    """Apply change(data) to config.json under an exclusive flock on config.json.lock
    and write it atomically (mkstemp, 0600, fsync, replace, <= 64 KiB).

    The folder is created 0700.  Other keys of the existing file are kept.  An
    existing file is never replaced unless it is usable: a symlinked, foreign or
    group/other-writable folder or file, or a file that cannot be read or holds
    damaged JSON (or no JSON object) is refused with a readable SettingsError,
    so a damaged file (perhaps "keep forever") is not silently reset."""
    path = store_module.config_path()
    folder = os.path.dirname(path)
    lock_path = path + ".lock"
    old = os.umask(0o077)
    lock_fd = -1
    try:
        try:
            os.makedirs(folder, 0o700)
        except FileExistsError:
            pass
        except OSError as exc:
            raise SettingsError("The settings folder could not be created.") from exc
        _check_own_dir(folder)

        def _check_config_file():
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                return None
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                raise SettingsError("The settings file is not a plain file.")
            if st.st_uid != os.geteuid():
                raise SettingsError("The settings file belongs to another account.")
            if st.st_mode & 0o022:
                raise SettingsError("Other accounts can change the settings file " + path
                                    + ", so it was not changed. Fix its permissions or delete it.")
            return st

        _check_config_file()
        lock_fd = _open_config_lock(lock_path)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            st = _check_config_file()
            current = store_module._read_config() if st is not None else {}
            if not isinstance(current, dict):
                raise SettingsError("The settings file " + path + " cannot be read or is damaged, "
                                    "so it was not replaced. Fix or delete it, then try again.")
            data = dict(current)
            change(data)
            text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            encoded = text.encode("utf-8")
            if len(encoded) > store_module.CONFIG_MAX_BYTES:
                raise SettingsError("Too many topic groups, topics or rules.")
            fd, tmp = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=folder)
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fd = -1
                    fh.write(encoded)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, path)
                tmp = None
            finally:
                if fd >= 0:
                    os.close(fd)
                if tmp is not None:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
            try:
                dfd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
            return path
        finally:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
    except OSError as exc:
        raise SettingsError("The settings file could not be written.") from exc
    finally:
        if lock_fd >= 0:
            try:
                os.close(lock_fd)
            except OSError:
                pass
        os.umask(old)


def _clean_retention(value):
    """(ok, value): one of RETENTION_CHOICES; anything else is refused."""
    if value is None:
        return True, None
    if isinstance(value, bool) or not isinstance(value, int):
        return False, None
    return (value in RETENTION_CHOICES), value


# --------------------------------------------------------------------------
# Database change detection
# --------------------------------------------------------------------------

def _file_sig(path: str):
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def db_fingerprint(db_path: str | None):
    if not db_path:
        return None
    return (_file_sig(db_path), _file_sig(db_path + "-wal"))


def _ino(sig):
    return sig[2] if sig else None


# --------------------------------------------------------------------------
# Monitor helper
# --------------------------------------------------------------------------

class Monitor:
    """Long-running panel helper managing store reads, commands, and DB polling."""

    def __init__(
        self,
        *,
        data_dir: str | None = None,
        poll_interval: float = DEFAULT_POLL_SECONDS,
        max_snapshot_bytes: int = MAX_SNAPSHOT_BYTES,
        open_store_fn=None,
        connect_module=None,
        err_stream=None,
        clock=None,
    ):
        self.data_dir = data_dir
        self.poll_interval = max(0.05, float(poll_interval))
        self.max_snapshot_bytes = max(512, int(max_snapshot_bytes))
        self._open_store_fn = open_store_fn or store_module.open_store
        self._connect_override = connect_module
        self._err = err_stream
        self._clock = clock
        self.store = None
        self.store_error: str | None = None
        self._store_ino = None
        self._last_fp = None
        self._receiving_expires_at: float | None = None
        self._agents_cache = None  # (agents, truncated) of the last detect()
        self._agents_at = None
        self._agents_due = False  # an explicit action asked for a fresh detect()
        self.panel_open = False
        self._has_live = False  # the last snapshot had open works
        self._orphans_at = None

    def close(self) -> None:
        if self.store is not None:
            try:
                self.store.close()
            except Exception:  # noqa: BLE001
                pass
            self.store = None

    def _load_connect(self):
        if self._connect_override is not None:
            return self._connect_override
        try:
            import connect  # noqa: PLC0415
            return connect
        except Exception:  # noqa: BLE001
            return None

    def _ensure_store(self):
        if self.store is not None:
            return self.store
        try:
            kwargs = {}
            if self._clock is not None:
                kwargs["clock"] = self._clock
            self.store = self._open_store_fn(self.data_dir, **kwargs)
            self.store_error = None
            self._store_ino = _ino(_file_sig(self._db_path()))
        except Exception as exc:  # noqa: BLE001
            self.store = None
            error = clean_text(exc, STR_CAPS["error"]) or "Could not open the work log."
            if error != self.store_error:  # retried every poll: log each new reason once
                log_diag(f"store open failed: {error}", self._err)
            self.store_error = error
        return self.store

    def _db_path(self) -> str | None:
        if self.store is not None and getattr(self.store, "db_path", None):
            return self.store.db_path
        base = self.data_dir if self.data_dir is not None else store_module.default_data_dir()
        return os.path.join(base, store_module.DB_NAME)

    def _now(self) -> float:
        return self._clock() if self._clock is not None else time.time()

    def _detect_agents(self) -> tuple[list[dict], bool]:
        """connect.detect() only when asked (refresh, connect, disconnect, undo,
        panel opened) or every 60 s while the panel is open; else the last list."""
        now = self._now()
        fresh = (self._agents_at is not None
                 and 0 <= now - self._agents_at < AGENTS_REFRESH_SECONDS)
        if not self._agents_due and (not self.panel_open or fresh):
            return self._agents_cache if self._agents_cache is not None else ([], False)
        self._agents_due = False
        result = [], False
        conn = self._load_connect()
        if conn is not None:
            try:
                result = _sanitize_agents(conn.detect())
            except Exception as exc:  # noqa: BLE001
                log_diag(f"connect.detect failed: {type(exc).__name__}: {exc}", self._err)
        self._agents_cache, self._agents_at = result, now
        return result

    def check_orphans(self, *, force: bool = False) -> int:
        """Close works whose agent process is gone (store.auto_close_orphans).

        At start (force) and then at most every ORPHAN_CHECK_SECONDS while the
        last snapshot had open works.  Returns how many were closed."""
        now = self._now()
        if not force:
            if not self._has_live:
                return 0
            if (self._orphans_at is not None
                    and 0 <= now - self._orphans_at < ORPHAN_CHECK_SECONDS):
                return 0
        st = self._ensure_store()
        if st is None:
            return 0
        self._orphans_at = now
        try:
            return int(st.auto_close_orphans() or 0)
        except Exception as exc:  # noqa: BLE001
            log_diag(f"closing orphaned works failed: {exc}", self._err)
            return 0

    def poll(self) -> bool:
        """One poll tick: the orphan check, then True when a snapshot is due."""
        self.check_orphans()
        if self._receiving_expires_at is not None and self._now() >= self._receiving_expires_at:
            self._receiving_expires_at = None
            return True
        return self._db_changed()

    def _fingerprint(self):
        """Database + WAL + config.json signature and the local day."""
        now = self._now()
        day = _dt.datetime.fromtimestamp(int(now)).date()
        return db_fingerprint(self._db_path()), _file_sig(store_module.config_path()), day

    def build_snapshot(self) -> dict:
        truncated = False
        error_text = None
        st = self._ensure_store()
        # Taken before reading, so a write during the read is seen at the next poll.
        self._last_fp = self._fingerprint()
        if st is None:
            today_data = _empty_today()
            stats7_data = _empty_stats("7d")
            agent_activity = {}
            receiving_count = 0
            error_text = self.store_error
        else:
            try:
                raw_today = reports.today(st)
                raw_stats7 = reports.stats(st, period="7d")
                today_data, t_trunc = _sanitize_today(raw_today)
                stats7_data, s_trunc = _sanitize_stats(raw_stats7)
                truncated = t_trunc or s_trunc
                self._has_live = bool(today_data["live"])
                raw_activity = st.agent_activity_summary()
                now_ts = int(self._now())
                agent_activity, receiving_count = _sanitize_agent_activity(raw_activity, now_ts)
                # Schedule a snapshot refresh when the earliest cooldown window expires.
                next_expiry = None
                window = store_module.RECEIVING_WINDOW_SECONDS
                for info in agent_activity.values():
                    if info.get("receiving") and not info.get("has_open") and info.get("last_receiving_at"):
                        last_ts = reports._parse_iso_ts(info["last_receiving_at"])
                        if last_ts is not None:
                            exp = last_ts + window + 1
                            if exp > now_ts and (next_expiry is None or exp < next_expiry):
                                next_expiry = exp
                self._receiving_expires_at = next_expiry
            except Exception as exc:  # noqa: BLE001
                today_data = _empty_today()
                stats7_data = _empty_stats("7d")
                agent_activity = {}
                receiving_count = 0
                error_text = clean_text(exc, STR_CAPS["error"]) or "Could not read the work log."
                log_diag(f"snapshot read failed: {error_text}", self._err)

        agents_data, a_trunc = self._detect_agents()
        truncated = truncated or a_trunc
        billing = read_billing()
        agents_data = [dict(a, billing=billing.get(a.get("id"))) for a in agents_data]
        tgroups, tgroups_custom = read_topic_groups()
        tc_map = store_module.read_token_collection()
        impact_enabled = store_module.impact_estimates_enabled()
        impact_snap = impact_module.read_factors()
        impact_table = impact_snap.get("table") or impact_module.default_factor_table()

        snapshot = {
            "v": PROTOCOL_VERSION,
            "type": "snapshot",
            "today": today_data,
            "stats7": stats7_data,
            "agents": agents_data,
            "agent_activity": agent_activity,
            "receiving": receiving_count,
            "token_collection": {
                clean_text(k, STR_CAPS["id"]): bool(v)
                for k, v in list(tc_map.items())[:MAX_AGENTS]
                if isinstance(k, str)
            },
            "impact_estimates_enabled": impact_enabled,
            "impact_factors": _sanitize_impact_snapshot(impact_table),
            "impact_factors_custom": bool(impact_snap.get("is_custom")),
            "impact_factors_can_rollback": bool(impact_snap.get("can_rollback")),
            "impact_factors_problem": _clean_opt(impact_snap.get("problem"), STR_CAPS["problem"]),
            "topic_groups": _sanitize_topic_groups_for_ui(tgroups),
            "topic_groups_custom": tgroups_custom,
            "error": error_text,
            "agents_read_history": store_module.agents_read_history(),
            "ui_mode": store_module.ui_mode(),
        }
        if truncated:
            snapshot["truncated"] = True
        return enforce_snapshot_cap(snapshot, self.max_snapshot_bytes)

    def _db_changed(self) -> bool:
        if self.store is None:
            return self._ensure_store() is not None
        fp = self._fingerprint()
        if fp == self._last_fp:
            return False
        if _ino(fp[0][0]) != self._store_ino:
            # Database removed or replaced: the open connection still reads the
            # old file, so drop it; build_snapshot() opens the current one.
            self.close()
        return True

    def _result(self, req_id, cmd: str | None, ok: bool, message: str, **extra) -> dict:
        res = {
            "v": PROTOCOL_VERSION,
            "type": "result",
            "id": req_id,
            "ok": bool(ok),
            "message": clean_text(message, STR_CAPS["message"]),
        }
        if cmd is not None:
            res["cmd"] = clean_text(cmd, STR_CAPS["cmd"])
        res.update(extra)
        return enforce_result_cap(res, MAX_RESULT_BYTES)

    def handle_command(self, obj: dict) -> tuple[dict, bool, bool]:
        """Execute one parsed JSON object.

        Returns ``(result_dict, emit_snapshot, should_quit)``.
        """
        req_id = _clean_req_id(obj.get("id"))
        raw_cmd = obj.get("cmd")
        if not isinstance(raw_cmd, str) or not raw_cmd.strip():
            return (
                self._result(req_id, None, False, 'Missing "cmd" field.'),
                False,
                False,
            )
        cmd = raw_cmd.strip().lower()
        params = obj
        if cmd in AGENT_COMMANDS:
            self._agents_due = True  # the next snapshot reads the agents' files again

        if cmd == "quit":
            return self._result(req_id, "quit", True, "Stopping."), False, True

        if cmd == "panel":
            is_open = params.get("open")
            if not isinstance(is_open, bool):
                return self._result(req_id, "panel", False, "open must be true or false."), False, False
            self.panel_open = is_open
            if is_open:
                self._agents_due = True  # the panel shows the agents: read them now
                return self._result(req_id, "panel", True, "Panel open."), True, False
            return self._result(req_id, "panel", True, "Panel closed."), False, False

        if cmd == "refresh":
            self._ensure_store()
            if self.store is None:
                return (
                    self._result(
                        req_id, "refresh", False,
                        self.store_error or "Could not open the work log.",
                    ),
                    True,
                    False,
                )
            return self._result(req_id, "refresh", True, "Refreshed."), True, False

        if cmd == "history":
            return self._cmd_history(req_id, params), False, False

        if cmd == "quick_log":
            result = self._cmd_quick_log(req_id, params)
            return result, bool(result.get("ok")), False

        if cmd == "work_get_edit":
            return self._cmd_work_get_edit(req_id, params), False, False

        if cmd == "work_edit":
            result = self._cmd_work_edit(req_id, params)
            return result, bool(result.get("ok")), False

        if cmd == "work_delete":
            result = self._cmd_work_delete(req_id, params)
            return result, bool(result.get("ok")), False

        if cmd == "token_collection":
            result = self._cmd_token_collection(req_id, params)
            return result, bool(result.get("ok")), False

        if cmd == "impact_status":
            return self._result(req_id, "impact_status", True, "Loaded impact factors.",
                                impact=_impact_status_payload()), False, False

        if cmd == "impact_toggle":
            result = self._cmd_impact_toggle(req_id, params)
            return result, bool(result.get("ok")), False

        if cmd == "impact_preview":
            return self._cmd_impact_preview(req_id, params), False, False

        if cmd == "impact_apply":
            result = self._cmd_impact_apply(req_id, params)
            return result, bool(result.get("ok")), False

        if cmd == "impact_rollback":
            result = self._cmd_impact_rollback(req_id, params)
            return result, bool(result.get("ok")), False

        if cmd == "impact_reset":
            result = self._cmd_impact_reset(req_id, params)
            return result, bool(result.get("ok")), False

        if cmd == "stats":
            return self._cmd_stats(req_id, params), False, False

        if cmd == "analyze":
            return self._cmd_analyze(req_id, params), False, False

        if cmd in ("connect", "disconnect", "undo", "guide"):
            return self._cmd_connector(req_id, cmd, params), cmd not in READ_ONLY_COMMANDS, False

        if cmd == "export":
            return self._cmd_export(req_id, params), True, False

        if cmd == "settings":
            result, changed = self._cmd_settings(req_id, params)
            return result, changed, False

        if cmd == "clear_all":
            return self._cmd_clear_all(req_id, params), True, False

        if cmd == "billing":
            result = self._cmd_billing(req_id, params)
            return result, bool(result.get("ok")), False

        if cmd in ("topic_mute", "topic_delete"):
            result = (self._cmd_topic_mute(req_id, params) if cmd == "topic_mute"
                      else self._cmd_topic_delete(req_id, params))
            return result, bool(result.get("ok")), False

        if cmd == "topic_groups":
            return self._cmd_topic_groups(req_id, params), False, False

        if cmd in (
            "topic_groups_save",
            "topic_groups_reset",
            "topic_group_add",
            "topic_group_update",
            "topic_group_move",
            "topic_group_delete",
            "topic_group_pin",
            "topic_group_rule_add",
            "topic_group_rule_update",
            "topic_group_rule_delete",
        ):
            result = self._cmd_topic_group_mutate(req_id, cmd, params)
            return result, bool(result.get("ok")), False

        return (
            self._result(req_id, cmd, False, f"Unknown command: {clean_text(cmd, 32)}."),
            False,
            False,
        )

    def _uncategorised_topics(self) -> list[dict]:
        """Uncategorised topics of all time (§8.14)."""
        st = self._ensure_store()
        if st is None:
            return []
        try:
            rep = st.report(days=None, group_by="topic", group=store_module.UNCATEGORISED_ID)
        except Exception as exc:  # noqa: BLE001
            log_diag(f"uncategorised topics failed: {exc}", self._err)
            return []
        out = []
        for grp in (rep.get("groups") or [])[:100]:
            tkey = grp.get("topic_key") or store_module.topic_key(grp.get("key") or "")
            if not isinstance(tkey, str) or not tkey:
                continue
            shown = clean_text(grp.get("key") or tkey, STR_CAPS["topic"]) or "…"
            out.append({
                "id": tkey.encode("utf-8").hex(),
                "topic": shown,
                "key": clean_text(tkey, STR_CAPS["key"]),
                "works": _clean_int(grp.get("works"), 0),
                "active_seconds": _clean_int(grp.get("active_seconds"), 0),
            })
        return out

    def _cmd_history(self, req_id, params: dict) -> dict:
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "history", False, self.store_error or "Work log unavailable.")
        days = params.get("days", reports.DEFAULT_HISTORY_DAYS)
        day = params.get("day")
        topic = params.get("topic")
        agent = params.get("agent")
        group = params.get("group")
        query = params.get("query")
        before_started_at = params.get("before_started_at")
        before_id = params.get("before_id")
        limit = params.get("limit")
        if day is not None and not isinstance(day, str):
            return self._result(req_id, "history", False, "day must be YYYY-MM-DD.")
        if topic is not None and not isinstance(topic, str):
            return self._result(req_id, "history", False, "topic must be text.")
        if agent is not None and not isinstance(agent, str):
            return self._result(req_id, "history", False, "agent must be text.")
        if group is not None and not isinstance(group, str):
            return self._result(req_id, "history", False, "group must be text.")
        if query is not None and not isinstance(query, str):
            return self._result(req_id, "history", False, "query must be text.")
        if before_started_at is not None and not isinstance(before_started_at, str):
            return self._result(req_id, "history", False, "before_started_at must be text.")
        if before_id is not None and not isinstance(before_id, str):
            return self._result(req_id, "history", False, "before_id must be text.")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int)):
            return self._result(req_id, "history", False, "limit must be a whole number.")
        clean_limit = reports.MAX_LIST_WORKS if limit is None else max(1, min(reports.MAX_LIST_WORKS, limit))
        try:
            raw_days = reports.history(
                st, days=days, day=day, topic=topic, agent=agent, group=group, query=query,
                before_started_at=before_started_at, before_id=before_id, limit=clean_limit,
            )
            clean_days_int = reports._validate_days(days, reports.DEFAULT_HISTORY_DAYS)
            clean_day = reports._validate_day(day)
            total_count = st.count_works(
                days=clean_days_int, day=clean_day, topic=topic, agent=agent,
                group=group, query=query, status="all",
            )
        except Exception as exc:  # noqa: BLE001
            log_diag(f"history failed: {exc}", self._err)
            return self._result(req_id, "history", False, str(exc) or "Could not load history.")
        clean_days, truncated = _sanitize_history(raw_days)
        all_works = [w for d in clean_days for w in d["works"]]
        shown_count = len(all_works)
        next_cursor = None
        if all_works:
            oldest = min(
                all_works,
                key=lambda w: (w.get("started_at") or "", w.get("id") or ""),
            )
            if oldest.get("started_at") and oldest.get("id"):
                next_cursor = {
                    "before_started_at": oldest["started_at"],
                    "before_id": oldest["id"],
                }
        has_more = shown_count >= clean_limit and (
            total_count > shown_count if before_started_at is None else True
        )
        if shown_count < clean_limit:
            has_more = False
            next_cursor = None
        extra = {
            "days": clean_days,
            "total_count": _clean_int(total_count, shown_count),
            "shown_count": shown_count,
            "has_more": has_more,
            "next_cursor": next_cursor if has_more else None,
            "uncategorised_topics": self._uncategorised_topics(),
        }
        if truncated:
            extra["truncated"] = True
        label = "1 work" if shown_count == 1 else f"{shown_count} works"
        return self._result(req_id, "history", True, f"Loaded {label}.", **extra)

    def _cmd_stats(self, req_id, params: dict) -> dict:
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "stats", False, self.store_error or "Work log unavailable.")
        period = params.get("period", "7d")
        group = params.get("group")
        if group is not None and not isinstance(group, str):
            return self._result(req_id, "stats", False, "group must be text.")
        try:
            raw_stats = reports.stats(st, period=period, group=group)
        except Exception as exc:  # noqa: BLE001
            log_diag(f"stats failed: {exc}", self._err)
            return self._result(req_id, "stats", False, str(exc) or "Could not load statistics.")
        clean_st, truncated = _sanitize_stats(raw_stats)
        extra = {"stats": clean_st}
        if truncated:
            extra["truncated"] = True
        return self._result(req_id, "stats", True, "Loaded statistics.", **extra)

    def _cmd_analyze(self, req_id, params: dict) -> dict:
        """Read-only scan of Rules, Skills, and MCP servers."""
        try:
            import analyze as analyze_module
            raw = analyze_module.analyze_setup()
        except Exception as exc:  # noqa: BLE001
            log_diag(f"analyze failed: {exc}", self._err)
            return self._result(req_id, "analyze", False, str(exc) or "Could not analyze setup.")
        return self._result(req_id, "analyze", True, "Analyzed setup.", analysis=raw)

    def _cmd_quick_log(self, req_id, params: dict) -> dict:
        """Log a quick manual entry (e.g. from a browser AI or everyday note)."""
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "quick_log", False, self.store_error or "Work log unavailable.")
        title = params.get("title")
        if not isinstance(title, str) or not title.strip():
            return self._result(req_id, "quick_log", False, "A title is required.")
        summary = params.get("summary")
        if summary is not None and not isinstance(summary, str):
            return self._result(req_id, "quick_log", False, "summary must be text.")
        clean_summary = (summary or "").strip() or title.strip()
        topic = params.get("topic")
        if topic is not None and not isinstance(topic, str):
            return self._result(req_id, "quick_log", False, "topic must be text.")
        agent = params.get("agent")
        if agent is not None and not isinstance(agent, str):
            return self._result(req_id, "quick_log", False, "agent must be text.")
        raw_duration = params.get("duration_minutes", 5)
        if isinstance(raw_duration, bool):
            return self._result(req_id, "quick_log", False, "duration_minutes must be a whole number between 0 and 1440.")
        if isinstance(raw_duration, int):
            duration = raw_duration
        elif isinstance(raw_duration, str) and raw_duration.strip().isdigit():
            duration = int(raw_duration.strip())
        else:
            return self._result(req_id, "quick_log", False, "duration_minutes must be a whole number between 0 and 1440.")
        if duration < 0 or duration > 1440:
            return self._result(req_id, "quick_log", False, "duration_minutes must be a whole number between 0 and 1440.")
        ended_at = params.get("ended_at")
        if ended_at is not None and not isinstance(ended_at, str):
            return self._result(req_id, "quick_log", False, "ended_at must be an ISO timestamp string.")
        repo_name = params.get("repo_name")
        repo_branch = params.get("repo_branch")
        github_url = params.get("github_url")
        for fname, fval in (("repo_name", repo_name), ("repo_branch", repo_branch), ("github_url", github_url)):
            if fval is not None and not isinstance(fval, str):
                return self._result(req_id, "quick_log", False, f"{fname} must be text.")
        try:
            work = st.log(
                title.strip(),
                clean_summary,
                topic=(topic or "").strip() or None,
                agent=(agent or "").strip() or "Manual note",
                client=store_module.MANUAL_ENTRY_CLIENT,
                duration_minutes=duration,
                ended_at=(ended_at or "").strip() or None,
                repo_name=(repo_name or "").strip() or None,
                repo_branch=(repo_branch or "").strip() or None,
                github_url=(github_url or "").strip() or None,
            )
        except store_module.TopicMuted as exc:
            return self._result(req_id, "quick_log", False, str(exc))
        except Exception as exc:  # noqa: BLE001
            log_diag(f"quick_log failed: {exc}", self._err)
            return self._result(req_id, "quick_log", False, str(exc) or "Could not save note.")
        clean_work, _trunc = _sanitize_work(work)
        return self._result(req_id, "quick_log", True, "Saved note.", work=clean_work)

    def _cmd_work_get_edit(self, req_id, params: dict) -> dict:
        """GUI-only plain-text fetch preserving <, >, & verbatim for editing a finished work."""
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "work_get_edit", False, self.store_error or "Work log unavailable.")
        work_id = params.get("work_id")
        if not isinstance(work_id, str) or not work_id.strip():
            return self._result(req_id, "work_get_edit", False, "work_id is required.")
        try:
            work = st.get(work_id.strip())
        except Exception as exc:  # noqa: BLE001
            log_diag(f"work_get_edit failed: {exc}", self._err)
            return self._result(req_id, "work_get_edit", False, str(exc) or "Could not load entry.")
        if work is None or work.get("status") != "done":
            return self._result(req_id, "work_get_edit", False, "Only finished entries can be edited.")
        return self._result(
            req_id, "work_get_edit", True, "Loaded entry.",
            work={
                "id": clean_text(work.get("id"), STR_CAPS["id"]),
                "title": clean_code(work.get("title"), STR_CAPS["title"]),
                "summary": clean_code(work.get("summary"), STR_CAPS["summary"]),
                "updated_at": _clean_opt(work.get("updated_at"), STR_CAPS["timestamp"]),
                "revision": _clean_int(work.get("revision"), 0),
            },
        )

    def _cmd_work_edit(self, req_id, params: dict) -> dict:
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "work_edit", False, self.store_error or "Work log unavailable.")
        work_id = params.get("work_id")
        has_title = "title" in params and params.get("title") is not None
        has_summary = "summary" in params and params.get("summary") is not None
        title = params.get("title")
        summary = params.get("summary")
        expected_updated_at = params.get("expected_updated_at")
        expected_revision = params.get("expected_revision")
        if not isinstance(work_id, str) or not work_id.strip():
            return self._result(req_id, "work_edit", False, "work_id is required.")
        if not has_title and not has_summary:
            return self._result(req_id, "work_edit", False, "Change title or summary before saving.")
        if has_title and (not isinstance(title, str) or not title.strip()):
            return self._result(req_id, "work_edit", False, "A title is required.")
        if has_summary and (not isinstance(summary, str) or not summary.strip()):
            return self._result(req_id, "work_edit", False, "A summary is required.")
        if expected_updated_at is not None and not isinstance(expected_updated_at, str):
            return self._result(req_id, "work_edit", False, "expected_updated_at must be text.")
        if expected_revision is not None and (isinstance(expected_revision, bool) or not isinstance(expected_revision, int)):
            return self._result(req_id, "work_edit", False, "expected_revision must be a whole number.")
        try:
            work = st.edit_finished_work(
                work_id.strip(),
                title=title.strip() if has_title else None,
                summary=summary.strip() if has_summary else None,
                expected_updated_at=expected_updated_at,
                expected_revision=expected_revision,
            )
        except Exception as exc:  # noqa: BLE001
            log_diag(f"work_edit failed: {exc}", self._err)
            return self._result(req_id, "work_edit", False, str(exc) or "Could not update entry.")
        clean_work, _trunc = _sanitize_work(work)
        return self._result(req_id, "work_edit", True, "Updated entry.", work=clean_work)

    def _cmd_work_delete(self, req_id, params: dict) -> dict:
        if params.get("confirm") is not True:
            return self._result(req_id, "work_delete", False, "Deleting needs confirm: true.")
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "work_delete", False, self.store_error or "Work log unavailable.")
        work_id = params.get("work_id")
        expected_updated_at = params.get("expected_updated_at")
        expected_revision = params.get("expected_revision")
        if not isinstance(work_id, str) or not work_id.strip():
            return self._result(req_id, "work_delete", False, "work_id is required.")
        if expected_updated_at is not None and not isinstance(expected_updated_at, str):
            return self._result(req_id, "work_delete", False, "expected_updated_at must be text.")
        if expected_revision is not None and (isinstance(expected_revision, bool) or not isinstance(expected_revision, int)):
            return self._result(req_id, "work_delete", False, "expected_revision must be a whole number.")
        try:
            deleted = st.delete_finished_work(
                work_id.strip(),
                confirm=True,
                expected_updated_at=expected_updated_at,
                expected_revision=expected_revision,
            )
        except Exception as exc:  # noqa: BLE001
            log_diag(f"work_delete failed: {exc}", self._err)
            return self._result(req_id, "work_delete", False, str(exc) or "Could not delete entry.")
        if not deleted:
            return self._result(req_id, "work_delete", False, "Entry was not found.")
        wal_truncated = bool(getattr(st, "last_delete_wal_truncated", True))
        msg = (
            "Deleted entry."
            if wal_truncated
            else "Entry deleted; WAL truncation did not complete, so deleted data may remain in the WAL until a later checkpoint."
        )
        return self._result(req_id, "work_delete", True, msg, deleted=True, wal_truncated=wal_truncated)

    def _cmd_token_collection(self, req_id, params: dict) -> dict:
        agent = params.get("agent")
        enabled = params.get("enabled")
        if not isinstance(agent, str) or not store_module.is_valid_agent_id(agent.strip()):
            return self._result(req_id, "token_collection", False, "Unknown agent id.")
        if not isinstance(enabled, bool):
            return self._result(req_id, "token_collection", False, "enabled must be true or false.")
        clean_agent = agent.strip()
        try:
            write_token_collection(clean_agent, enabled)
        except SettingsError as exc:
            log_diag(f"token_collection write failed: {exc}", self._err)
            return self._result(req_id, "token_collection", False, str(exc))
        return self._result(
            req_id, "token_collection", True,
            "Token collection updated.",
            agent=clean_agent,
            enabled=enabled,
            token_collection=store_module.read_token_collection(),
        )

    def _require_developer_mode(self, req_id, cmd: str) -> dict | None:
        if store_module.ui_mode() != "developer":
            return self._result(req_id, cmd, False, "Switch to Developer mode to manage impact estimates.")
        return None

    def _cmd_impact_toggle(self, req_id, params: dict) -> dict:
        enabled = params.get("enabled")
        if not isinstance(enabled, bool):
            return self._result(req_id, "impact_toggle", False, "enabled must be true or false.")
        if enabled:
            blocked = self._require_developer_mode(req_id, "impact_toggle")
            if blocked is not None:
                return blocked
        try:
            write_impact_estimates_enabled(enabled)
        except SettingsError as exc:
            log_diag(f"impact_toggle write failed: {exc}", self._err)
            return self._result(req_id, "impact_toggle", False, str(exc))
        return self._result(
            req_id, "impact_toggle", True,
            "Impact estimates enabled." if enabled else "Impact estimates disabled.",
            impact_estimates_enabled=enabled,
        )

    def _cmd_impact_preview(self, req_id, params: dict) -> dict:
        raw_json = params.get("json")
        if not isinstance(raw_json, str) or not raw_json.strip():
            return self._result(req_id, "impact_preview", False, "Paste a factor table JSON object first.")
        try:
            candidate = impact_module.parse_factor_json(raw_json)
            current = impact_module.read_factors()["table"]
            diffs = impact_module.diff_factor_tables(current, candidate)
        except impact_module.ImpactFactorError as exc:
            return self._result(req_id, "impact_preview", False, str(exc))
        return self._result(
            req_id, "impact_preview", True,
            "Validated factor table." if diffs else "No changes from the active factor table.",
            table=_sanitize_impact_table(candidate),
            diffs=[clean_text(d, 240) for d in diffs[:40]],
        )

    def _cmd_impact_apply(self, req_id, params: dict) -> dict:
        blocked = self._require_developer_mode(req_id, "impact_apply")
        if blocked is not None:
            return blocked
        raw_json = params.get("json")
        if not isinstance(raw_json, str) or not raw_json.strip():
            return self._result(req_id, "impact_apply", False, "Paste a factor table JSON object first.")
        try:
            candidate = impact_module.parse_factor_json(raw_json)
            impact_module.apply_factors(candidate)
        except impact_module.ImpactFactorError as exc:
            return self._result(req_id, "impact_apply", False, str(exc))
        return self._result(req_id, "impact_apply", True, "Applied factor table.",
                            impact=_impact_status_payload())

    def _cmd_impact_rollback(self, req_id, params: dict) -> dict:
        blocked = self._require_developer_mode(req_id, "impact_rollback")
        if blocked is not None:
            return blocked
        try:
            impact_module.rollback_factors()
        except impact_module.ImpactFactorError as exc:
            return self._result(req_id, "impact_rollback", False, str(exc))
        return self._result(req_id, "impact_rollback", True, "Restored previous factor table.",
                            impact=_impact_status_payload())

    def _cmd_impact_reset(self, req_id, params: dict) -> dict:
        blocked = self._require_developer_mode(req_id, "impact_reset")
        if blocked is not None:
            return blocked
        try:
            impact_module.reset_factors()
        except impact_module.ImpactFactorError as exc:
            return self._result(req_id, "impact_reset", False, str(exc))
        return self._result(req_id, "impact_reset", True, "Reset to built-in factor table.",
                            impact=_impact_status_payload())

    def _cmd_connector(self, req_id, cmd: str, params: dict) -> dict:
        conn = self._load_connect()
        if conn is None:
            return self._result(req_id, cmd, False, CONNECT_UNAVAILABLE_MSG)

        if cmd == "undo":
            try:
                entry = conn.undo()
            except Exception as exc:  # noqa: BLE001
                log_diag(f"undo failed: {exc}", self._err)
                return self._result(req_id, cmd, False, str(exc) or "Undo failed.")
            if entry is None:
                return self._result(req_id, cmd, False, "Nothing to undo.")
            return self._result(
                req_id, cmd, True, "Undid last change.",
                agent=_sanitize_agent(entry), **_warning(entry),
            )

        agent_id = params.get("agent")
        if not isinstance(agent_id, str) or not agent_id.strip():
            return self._result(req_id, cmd, False, "An agent id is required.")
        agent_id = agent_id.strip()

        if cmd == "connect":
            with_rule = params.get("with_rule", True)
            if not isinstance(with_rule, bool):
                return self._result(req_id, cmd, False, "with_rule must be true or false.")
            try:
                entry = conn.connect(agent_id, with_rule=with_rule)
            except Exception as exc:  # noqa: BLE001
                log_diag(f"connect failed: {exc}", self._err)
                return self._result(req_id, cmd, False, str(exc) or "Could not connect agent.")
            cleaned = _sanitize_agent(entry)
            label = cleaned.get("label") or clean_text(agent_id, STR_CAPS["agent"])
            return self._result(req_id, cmd, True, f"Connected {label}.", agent=cleaned,
                                **_warning(entry))

        if cmd == "disconnect":
            try:
                entry = conn.disconnect(agent_id)
            except Exception as exc:  # noqa: BLE001
                log_diag(f"disconnect failed: {exc}", self._err)
                return self._result(req_id, cmd, False, str(exc) or "Could not disconnect agent.")
            cleaned = _sanitize_agent(entry)
            label = cleaned.get("label") or clean_text(agent_id, STR_CAPS["agent"])
            return self._result(req_id, cmd, True, f"Disconnected {label}.", agent=cleaned,
                                **_warning(entry))

        # guide
        try:
            raw_guide = conn.guide(agent_id)
        except Exception as exc:  # noqa: BLE001
            log_diag(f"guide failed: {exc}", self._err)
            return self._result(req_id, cmd, False, str(exc) or "Could not load guide.")
        return self._result(
            req_id, cmd, True, "Loaded setup guide.",
            guide=_sanitize_guide(raw_guide),
        )

    def _cmd_export(self, req_id, params: dict) -> dict:
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "export", False, self.store_error or "Work log unavailable.")
        days = params.get("days", reports.DEFAULT_EXPORT_DAYS)
        day = params.get("day")
        fmt = params.get("fmt", "markdown")
        topic = params.get("topic")
        agent = params.get("agent")
        group = params.get("group")
        query = params.get("query")
        if day is not None and not isinstance(day, str):
            return self._result(req_id, "export", False, "day must be YYYY-MM-DD.")
        if topic is not None and not isinstance(topic, str):
            return self._result(req_id, "export", False, "topic must be text.")
        if agent is not None and not isinstance(agent, str):
            return self._result(req_id, "export", False, "agent must be text.")
        if group is not None and not isinstance(group, str):
            return self._result(req_id, "export", False, "group must be text.")
        if query is not None and not isinstance(query, str):
            return self._result(req_id, "export", False, "query must be text.")
        raw_gnames = params.get("group_names")
        group_names = None
        if isinstance(raw_gnames, dict):
            group_names = {}
            for k, v in list(raw_gnames.items())[:40]:
                if isinstance(k, str) and 1 <= len(k) <= 32 and isinstance(v, str):
                    cleaned_v = clean_text(v, store_module.GROUP_NAME_CAP)
                    if cleaned_v:
                        group_names[k] = cleaned_v
        try:
            path = reports.export(
                st, days=days, day=day, fmt=fmt, topic=topic, agent=agent, group=group,
                query=query, group_names=group_names,
                include_usage=(store_module.ui_mode() == "developer"),
            )
        except Exception as exc:  # noqa: BLE001
            log_diag(f"export failed: {exc}", self._err)
            return self._result(req_id, "export", False, str(exc) or "Export failed.")
        clean_path = clean_text(path, STR_CAPS["path"])
        return self._result(
            req_id, "export", True, f"Saved export to {clean_path}.",
            path=clean_path,
        )

    def _topic_groups_payload(self) -> dict:
        tgroups, is_custom = read_topic_groups()
        return {
            "topic_groups": _sanitize_topic_groups_for_ui(tgroups),
            "topic_groups_custom": is_custom,
        }

    def _settings_payload(self) -> dict:
        info = read_settings()
        return {
            "settings": {"retention_days": info["retention_days"],
                         "agents_read_history": info["agents_read_history"],
                         "ui_mode": info["ui_mode"]},
            **self._topics_payload(),
            **self._topic_groups_payload(),
            **({"problem": clean_text(info["problem"], STR_CAPS["problem"])} if info["problem"] else {}),
        }

    def _topics_payload(self) -> dict:
        """Settings → Topics: the topics of the works kept plus the muted ones,
        [{topic, key, works, muted}] ordered by key, the muted keys, and
        topic_group_map ({id: {group, color, pinned}})."""
        muted = store_module.muted_topics()
        tgroups, matcher = store_module._cached_topic_groups_and_matcher()
        group_meta = {g["id"]: store_module.group_display(g, idx) for idx, g in enumerate(tgroups)}
        group_meta[store_module.UNCATEGORISED_ID] = store_module.group_display({"id": store_module.UNCATEGORISED_ID})
        counts = []
        st = self._ensure_store()
        if st is not None:
            try:
                counts = st.topic_counts()
            except Exception as exc:  # noqa: BLE001
                log_diag(f"topic list failed: {exc}", self._err)
        # Rows by the exact key; the panel gets the key as hex ("id") to send back,
        # and only cleaned text to show ("topic", "key").
        group_map = {}

        def row(key, topic, works):
            shown = clean_text(topic, STR_CAPS["topic"]) or clean_text(key, STR_CAPS["topic"]) or "…"
            tid = key.encode("utf-8").hex()
            gid = matcher.group_of({"topic": topic or key, "title": "", "agent": ""})
            gcolor = group_meta.get(gid, group_meta[store_module.UNCATEGORISED_ID])["color"]
            group_map[tid] = {"group": gid, "color": gcolor, "pinned": key in matcher.pin_map}
            return {"id": tid, "topic": shown,
                    "key": clean_text(key, STR_CAPS["key"]), "works": works,
                    "muted": key in muted}
        rows = {}
        for entry in counts:
            key = entry.get("key")
            if isinstance(key, str) and key:
                rows[key] = row(key, entry.get("topic"), _clean_int(entry.get("works")))
        for key in muted:
            if key not in rows:
                rows[key] = row(key, key, 0)
        return {"topics": [rows[k] for k in sorted(rows)],
                "muted_topics": [clean_text(t, STR_CAPS["key"]) for t in muted],
                "topic_group_map": group_map}

    def _cmd_topic_groups(self, req_id, params: dict) -> dict:
        return self._result(
            req_id, "topic_groups", True, "Loaded topic groups.",
            **self._topic_groups_payload(),
            uncategorised_topics=self._uncategorised_topics(),
        )

    def _cmd_topic_group_mutate(self, req_id, cmd: str, params: dict) -> dict:
        try:
            if cmd == "topic_groups_save":
                write_topic_groups(params.get("groups"))
                msg = "Saved topic groups."
            elif cmd == "topic_groups_reset":
                write_topic_groups(None)
                msg = "Reset topic groups to defaults."
            elif cmd == "topic_group_add":
                _groups, created = add_topic_group(
                    params.get("name") or "",
                    params.get("color") or "",
                    params.get("icon") or "",
                )
                return self._result(
                    req_id, cmd, True, "Added topic group.",
                    group_id=created["id"],
                    **self._settings_payload(),
                    uncategorised_topics=self._uncategorised_topics(),
                )
            elif cmd == "topic_group_update":
                gid = params.get("group_id")
                if not isinstance(gid, str) or not gid:
                    raise SettingsError("group_id is required.")
                update_topic_group(
                    gid,
                    name=params["name"] if "name" in params else None,
                    color=params["color"] if "color" in params else None,
                    icon=params["icon"] if "icon" in params else None,
                )
                msg = "Updated topic group."
            elif cmd == "topic_group_move":
                gid = params.get("group_id")
                direction = params.get("direction")
                if not isinstance(gid, str) or not gid:
                    raise SettingsError("group_id is required.")
                move_topic_group(gid, direction)
                msg = "Moved topic group."
            elif cmd == "topic_group_delete":
                if params.get("confirm") is not True:
                    raise SettingsError("Deleting a group needs confirm: true.")
                gid = params.get("group_id")
                if not isinstance(gid, str) or not gid:
                    raise SettingsError("group_id is required.")
                delete_topic_group(gid)
                msg = "Deleted topic group."
            elif cmd == "topic_group_pin":
                topic = self._clean_topic_param(params)
                if topic is None:
                    raise SettingsError("Which topic? The topic is empty.")
                gid = params.get("group_id")
                if gid is not None and not isinstance(gid, str):
                    raise SettingsError("group_id must be text or null.")
                pin_topic_to_group(topic, gid)
                msg = "Updated topic group assignment."
            elif cmd == "topic_group_rule_add":
                gid = params.get("group_id")
                if not isinstance(gid, str) or not gid:
                    raise SettingsError("group_id is required.")
                add_topic_group_rule(gid, params.get("field"), params.get("match"), params.get("text"))
                msg = "Added rule."
            elif cmd == "topic_group_rule_update":
                gid = params.get("group_id")
                if not isinstance(gid, str) or not gid:
                    raise SettingsError("group_id is required.")
                old_rule = params.get("old_rule")
                if old_rule is None and "old" in params:
                    old_rule = params.get("old")
                update_topic_group_rule(
                    gid, params.get("index"), params.get("field"), params.get("match"), params.get("text"),
                    old_rule=old_rule,
                )
                msg = "Updated rule."
            elif cmd == "topic_group_rule_delete":
                gid = params.get("group_id")
                if not isinstance(gid, str) or not gid:
                    raise SettingsError("group_id is required.")
                delete_topic_group_rule(gid, params.get("index"))
                msg = "Removed rule."
            else:
                raise SettingsError("Unknown topic group command.")
        except SettingsError as exc:
            log_diag(f"{cmd} failed: {exc}", self._err)
            return self._result(req_id, cmd, False, str(exc), **self._settings_payload())
        return self._result(
            req_id, cmd, True, msg,
            **self._settings_payload(),
            uncategorised_topics=self._uncategorised_topics(),
        )

    @staticmethod
    def _clean_topic_param(params: dict):
        """The topic of topic_mute / topic_delete: "topic_id" (the hex of a key from
        Settings → Topics, so < > & survive the way through the panel) or "topic"."""
        topic_id = params.get("topic_id")
        if topic_id is not None:
            if (not isinstance(topic_id, str) or not topic_id or len(topic_id) > 4 * 2 * 60
                    or len(topic_id) % 2 or not re.fullmatch(r"[0-9a-f]+", topic_id)):
                return None
            try:
                topic = bytes.fromhex(topic_id).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                return None
        else:
            topic = params.get("topic")
        if not isinstance(topic, str) or not store_module.sanitize_text(topic, STR_CAPS["topic"]):
            return None
        return topic

    def _cmd_topic_mute(self, req_id, params: dict) -> dict:
        topic = self._clean_topic_param(params)
        if topic is None:
            return self._result(req_id, "topic_mute", False, "Which topic? The topic is empty.")
        mute = params.get("mute")
        if not isinstance(mute, bool):
            return self._result(req_id, "topic_mute", False, "mute must be true or false.")
        try:
            write_muted_topic(topic, mute)
        except SettingsError as exc:
            log_diag(f"topic_mute write failed: {exc}", self._err)
            return self._result(req_id, "topic_mute", False, str(exc))
        return self._result(req_id, "topic_mute", True,
                            "This topic is no longer recorded." if mute
                            else "This topic is recorded again.",
                            key=clean_text(store_module.topic_key(topic), STR_CAPS["key"]),
                            mute=mute, **self._settings_payload())

    def _cmd_topic_delete(self, req_id, params: dict) -> dict:
        if params.get("confirm") is not True:
            return self._result(req_id, "topic_delete", False, "Deleting needs confirm: true.")
        topic = self._clean_topic_param(params)
        if topic is None:
            return self._result(req_id, "topic_delete", False, "Which topic? The topic is empty.")
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "topic_delete", False,
                                self.store_error or "Work log unavailable.")
        try:
            deleted = st.delete_topic(topic, confirm=True)
        except Exception as exc:  # noqa: BLE001
            log_diag(f"topic_delete failed: {exc}", self._err)
            return self._result(req_id, "topic_delete", False,
                                str(exc) or "Could not delete the tasks.")
        label = "1 work" if deleted == 1 else f"{deleted} works"
        return self._result(req_id, "topic_delete", True, f"Deleted {label}.",
                            deleted=_clean_int(deleted),
                            key=clean_text(store_module.topic_key(topic), STR_CAPS["key"]),
                            **self._settings_payload())

    def _cmd_settings(self, req_id, params: dict) -> tuple[dict, bool]:
        """Read the settings, or write retention_days (and prune right away),
        agents_read_history, and/or ui_mode. Values are checked before writing."""
        has_days = "retention_days" in params
        has_read = "agents_read_history" in params
        has_mode = "ui_mode" in params
        if not has_days and not has_read and not has_mode:
            return self._result(req_id, "settings", True, "Loaded settings.",
                                **self._settings_payload()), False
        days = None
        if has_days:
            ok, days = _clean_retention(params.get("retention_days"))
            if not ok:
                return self._result(req_id, "settings", False,
                                    "Keep history must be 30, 90 or 365 days, or forever."), False
        read_history = params.get("agents_read_history")
        if has_read and not isinstance(read_history, bool):
            return self._result(req_id, "settings", False,
                                "Assistants may read the history must be on or off."), False
        mode = params.get("ui_mode")
        if has_mode and (not isinstance(mode, str) or mode not in store_module.UI_MODES):
            return self._result(req_id, "settings", False,
                                "Experience mode must be everyday or developer."), False

        def change(data):
            if has_days:
                data["retention_days"] = days
            if has_read:
                data["agents_read_history"] = read_history
            if has_mode:
                data["ui_mode"] = mode
        try:
            write_config(change)
        except SettingsError as exc:
            log_diag(f"settings write failed: {exc}", self._err)
            return self._result(req_id, "settings", False, str(exc),
                                **self._settings_payload()), False
        pruned = 0
        st = self._ensure_store() if has_days else None
        if st is not None:
            try:
                pruned = st.prune()
            except Exception as exc:  # noqa: BLE001
                log_diag(f"prune after settings failed: {exc}", self._err)
        return self._result(req_id, "settings", True, "Saved settings.", pruned=_clean_int(pruned),
                            **self._settings_payload()), True

    def _cmd_billing(self, req_id, params: dict) -> dict:
        """How the user pays for an agent; new works of that agent copy it (store)."""
        agent = params.get("agent")
        kind = params.get("type")
        is_known = isinstance(agent, str) and agent in BILLING_AGENT_IDS
        if not is_known and isinstance(agent, str):
            conn = self._load_connect()
            if conn is not None and hasattr(conn, "is_known_agent_id"):
                try:
                    is_known = bool(conn.is_known_agent_id(agent))
                except Exception:  # noqa: BLE001
                    is_known = False
            elif conn is not None and hasattr(conn, "known_agent_ids"):
                try:
                    is_known = agent in conn.known_agent_ids()
                except Exception:  # noqa: BLE001
                    is_known = False
        if not isinstance(agent, str) or (
            not is_known and not (kind is None and store_module.is_valid_agent_id(agent))
        ):
            return self._result(req_id, "billing", False, "Unknown agent.")
        if kind is not None and kind not in store_module.BILLING_TYPES:
            return self._result(req_id, "billing", False,
                                "The payment type must be subscription, per_use, local, free or none.")
        plan = params.get("plan")
        if plan is not None and not isinstance(plan, str):
            return self._result(req_id, "billing", False, "The plan must be text.")
        plan = clean_text(store_module.sanitize_text(plan, store_module.BILLING_PLAN_CAP), store_module.BILLING_PLAN_CAP) if plan else ""
        try:
            write_billing(agent, kind, plan or None)
        except SettingsError as exc:
            log_diag(f"billing write failed: {exc}", self._err)
            return self._result(req_id, "billing", False, str(exc))
        return self._result(req_id, "billing", True, "Saved the payment type.",
                            agent=agent, billing=read_billing().get(agent))

    def _cmd_clear_all(self, req_id, params: dict) -> dict:
        if params.get("confirm") is not True:
            return self._result(req_id, "clear_all", False, "Clearing needs confirm: true.")
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "clear_all", False, self.store_error or "Work log unavailable.")
        try:
            deleted = st.clear_all()
        except Exception as exc:  # noqa: BLE001
            log_diag(f"clear_all failed: {exc}", self._err)
            return self._result(req_id, "clear_all", False, str(exc) or "Could not clear the history.")
        label = "1 work" if deleted == 1 else f"{deleted} works"
        return self._result(req_id, "clear_all", True, f"Deleted {label}.", deleted=_clean_int(deleted))

    def handle_line(self, raw_line: bytes) -> tuple[dict | None, bool, bool]:
        """Parse and dispatch one raw line (without trailing newline)."""
        stripped = raw_line.strip()
        if not stripped:
            return None, False, False
        try:
            text = stripped.decode("utf-8")
        except UnicodeDecodeError:
            log_diag("received non-UTF-8 command line", self._err)
            return self._result(None, None, False, "Command must be valid UTF-8 JSON."), False, False
        try:
            obj = json.loads(text)
        except (ValueError, RecursionError):
            log_diag("received malformed JSON command", self._err)
            return self._result(None, None, False, "Command must be valid JSON."), False, False
        if not isinstance(obj, dict):
            return self._result(None, None, False, "Command must be a JSON object."), False, False
        try:
            return self.handle_command(obj)
        except Exception as exc:  # noqa: BLE001
            log_diag(f"unexpected error: {type(exc).__name__}: {exc}", self._err)
            req_id = _clean_req_id(obj.get("id"))
            return self._result(req_id, None, False, "Internal error handling command."), False, False

    def _write(self, out_stream, obj: dict) -> bool:
        data = _encode_line(obj)
        try:
            out_stream.write(data)
            out_stream.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def _process_chunk(self, chunk: bytes, buf: bytearray, discarding: bool,
                       out_stream) -> tuple[bool, bool, bool]:
        """Consume bytes into bounded line buffer.

        Returns ``(discarding, should_quit, write_ok)``.
        """
        idx = 0
        length = len(chunk)
        while idx < length:
            nl = chunk.find(b"\n", idx)
            if discarding:
                if nl < 0:
                    return True, False, True
                err_res = self._result(
                    None, None, False, "Command line is too long (maximum 64 KiB)."
                )
                log_diag("discarded oversized stdin line", self._err)
                if not self._write(out_stream, err_res):
                    return False, True, False
                discarding = False
                idx = nl + 1
                continue

            if nl >= 0:
                seg_len = nl - idx
                if len(buf) + seg_len > MAX_LINE_BYTES:
                    buf.clear()
                    err_res = self._result(
                        None, None, False, "Command line is too long (maximum 64 KiB)."
                    )
                    log_diag("discarded oversized stdin line", self._err)
                    if not self._write(out_stream, err_res):
                        return False, True, False
                else:
                    buf.extend(chunk[idx:nl])
                    line = bytes(buf)
                    buf.clear()
                    res, emit_snap, quit_now = self.handle_line(line)
                    if res is not None and not self._write(out_stream, res):
                        return False, True, False
                    if quit_now:
                        return False, True, True
                    if emit_snap and not self._write(out_stream, self.build_snapshot()):
                        return False, True, False
                idx = nl + 1
            else:
                rem = length - idx
                if len(buf) + rem > MAX_LINE_BYTES:
                    buf.clear()
                    discarding = True
                else:
                    buf.extend(chunk[idx:])
                break
        return discarding, False, True

    def _finish_eof(self, buf: bytearray, discarding: bool, out_stream) -> None:
        if discarding:
            err_res = self._result(
                None, None, False, "Command line is too long (maximum 64 KiB)."
            )
            log_diag("discarded oversized stdin line at EOF", self._err)
            self._write(out_stream, err_res)
            return
        if buf:
            res, emit_snap, quit_now = self.handle_line(bytes(buf))
            buf.clear()
            if res is not None and not self._write(out_stream, res):
                return
            if not quit_now and emit_snap:
                self._write(out_stream, self.build_snapshot())

    def serve(self, in_stream, out_stream) -> int:
        """Run the JSON-lines loop until quit or stdin EOF."""
        try:
            self.check_orphans(force=True)
            if not self._write(out_stream, self.build_snapshot()):
                return 0

            fd = None
            try:
                fd = in_stream.fileno()
            except (AttributeError, OSError, ValueError):
                fd = None

            if fd is None:
                return self._serve_stream(in_stream, out_stream)
            return self._serve_fd(fd, out_stream)
        finally:
            self.close()

    def _serve_stream(self, in_stream, out_stream) -> int:
        """Fallback loop for in-memory binary streams without an OS fileno."""
        buf = bytearray()
        discarding = False
        while True:
            chunk = in_stream.read(READ_CHUNK)
            if not chunk:
                self._finish_eof(buf, discarding, out_stream)
                return 0
            discarding, should_quit, write_ok = self._process_chunk(
                chunk, buf, discarding, out_stream
            )
            if should_quit or not write_ok:
                return 0

    def _serve_fd(self, fd: int, out_stream) -> int:
        """Selector-driven loop: instant stdin reads + 2 s DB change polling."""
        selector_cls = getattr(selectors, "PollSelector", selectors.SelectSelector)
        buf = bytearray()
        discarding = False
        next_poll = time.monotonic() + self.poll_interval

        with selector_cls() as sel:
            sel.register(fd, selectors.EVENT_READ)
            while True:
                now = time.monotonic()
                wait = max(0.0, next_poll - now)
                try:
                    events = sel.select(timeout=wait)
                except InterruptedError:
                    continue

                if events:
                    try:
                        chunk = os.read(fd, READ_CHUNK)
                    except InterruptedError:
                        continue
                    except OSError as exc:
                        log_diag(f"stdin read error: {exc.strerror}", self._err)
                        return 0
                    if not chunk:
                        self._finish_eof(buf, discarding, out_stream)
                        return 0
                    discarding, should_quit, write_ok = self._process_chunk(
                        chunk, buf, discarding, out_stream
                    )
                    if should_quit or not write_ok:
                        return 0

                now = time.monotonic()
                if now >= next_poll:
                    next_poll = now + self.poll_interval
                    if self.poll():
                        if not self._write(out_stream, self.build_snapshot()):
                            return 0


def main(argv=None) -> int:
    os.umask(0o077)

    def _terminate(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _terminate)
    helper = Monitor()
    try:
        return helper.serve(sys.stdin.buffer, sys.stdout.buffer)
    except (KeyboardInterrupt, SystemExit):
        return 0
    finally:
        helper.close()


if __name__ == "__main__":
    sys.exit(main())
