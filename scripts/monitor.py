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
READ_ONLY_COMMANDS = ("history", "stats", "guide")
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
        "active_seconds": _clean_int(work.get("active_seconds"), 0),
        "paused_at": _clean_opt(work.get("paused_at"), STR_CAPS["timestamp"]),
        "input_tokens": _clean_nullable_int(work.get("input_tokens")),
        "output_tokens": _clean_nullable_int(work.get("output_tokens")),
        "cost_usd": _clean_nullable_float(work.get("cost_usd")),
        "billing": work.get("billing") if work.get("billing") in store_module.BILLING_TYPES else None,
        "billing_plan": _clean_opt(work.get("billing_plan"), store_module.BILLING_PLAN_CAP),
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
            out.append({
                "key": clean_text(entry.get("key") or "unknown", STR_CAPS["key"]),
                "works": _clean_int(entry.get("works"), 0),
                "active_seconds": _clean_int(entry.get("active_seconds"), 0),
                "share": _clean_share(entry.get("share")),
            })
        return out

    by_agent = clean_groups("by_agent")
    by_topic = clean_groups("by_topic")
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
        daily.append({
            "day": clean_text(entry.get("day"), STR_CAPS["day"]),
            "active_seconds": _clean_int(entry.get("active_seconds"), 0),
            "by_agent": clean_map,
        })

    period = clean_text(raw_stats.get("period") or "7d", 16)
    return {
        "period": period,
        "totals": totals,
        "by_agent": by_agent,
        "by_topic": by_topic,
        "by_billing": by_billing,
        "daily": daily,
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
        days_out.append({
            "day": clean_text(entry.get("day"), STR_CAPS["day"]),
            "works": works_out,
        })
    return days_out, truncated


def _today_iso() -> str:
    return _dt.datetime.now().astimezone().date().isoformat()


def _empty_today() -> dict:
    return {"day": _today_iso(), "live": [], "done": []}


def _empty_stats(period: str = "7d") -> dict:
    return {
        "period": period,
        "totals": {
            "works": 0,
            "active_seconds": 0,
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
        },
        "by_agent": [],
        "by_topic": [],
        "by_billing": [],
        "daily": [],
    }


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
    snap["stats7"] = stats_obj

    snap["agents"] = list(snap.get("agents") or [])
    snap["truncated"] = True

    # 1. Drop oldest finished items from today.done (sorted newest-first -> end is oldest).
    while today_obj["done"] and len(_encode_line(snap)) > max_bytes:
        today_obj["done"].pop()

    # 2. Drop oldest live items from today.live (sorted newest-first -> end is oldest).
    while today_obj["live"] and len(_encode_line(snap)) > max_bytes:
        today_obj["live"].pop()

    # 3. Drop oldest days from stats7.daily (sorted oldest-first -> index 0 is oldest).
    while stats_obj["daily"] and len(_encode_line(snap)) > max_bytes:
        stats_obj["daily"].pop(0)

    # 4. Drop smallest groups from stats7.by_topic / by_agent, then agents.
    for container, key in (
        (stats_obj, "by_topic"),
        (stats_obj, "by_agent"),
        (snap, "agents"),
    ):
        lst = container[key]
        while lst and len(_encode_line(snap)) > max_bytes:
            lst.pop()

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

    # History result: days are newest-first; drop oldest works from the last day first.
    if isinstance(res.get("days"), list):
        days = [{"day": d.get("day"), "works": list(d.get("works") or [])}
                for d in res["days"] if isinstance(d, dict)]
        res["days"] = days
        while days and len(_encode_line(res)) > max_bytes:
            last = days[-1]
            if last["works"]:
                last["works"].pop()
            if not last["works"]:
                days.pop()
        if len(_encode_line(res)) <= max_bytes:
            return res

    # Stats result: drop oldest daily entries, then smallest groups.
    if isinstance(res.get("stats"), dict):
        st = dict(res["stats"])
        st["daily"] = list(st.get("daily") or [])
        st["by_topic"] = list(st.get("by_topic") or [])
        st["by_agent"] = list(st.get("by_agent") or [])
        res["stats"] = st
        while st["daily"] and len(_encode_line(res)) > max_bytes:
            st["daily"].pop(0)
        for key in ("by_topic", "by_agent"):
            while st[key] and len(_encode_line(res)) > max_bytes:
                st[key].pop()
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
    """{"retention_days": int|None, "agents_read_history": bool, "problem": str|None}
    as the store and the MCP server read them (an unusable file: read history off)."""
    config = store_module._read_config()
    read_history = store_module.agents_read_history(config) if config is not None else False
    if config is None:
        return {"retention_days": store_module.DEFAULT_RETENTION_DAYS,
                "agents_read_history": False,
                "problem": "The settings file " + store_module.config_path() + " cannot be used "
                           "(damaged, or other accounts can change it or its folder), so old "
                           "works are not deleted and nothing is saved. Fix or delete it."}
    value = config.get("retention_days", store_module.DEFAULT_RETENTION_DAYS)
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
        return {"retention_days": store_module.DEFAULT_RETENTION_DAYS,
                "agents_read_history": read_history,
                "problem": "The settings file holds an unknown history length, so old works "
                           "are not deleted. Saving a choice here fixes it."}
    return {"retention_days": value, "agents_read_history": read_history, "problem": None}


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


def read_billing() -> dict:
    """{agent id: {"type", "plan"}} from config.json; {} when unset or unusable."""
    config = store_module._read_config()
    billing = config.get("billing") if isinstance(config, dict) else None
    out = {}
    if not isinstance(billing, dict):
        return out
    for key in BILLING_AGENT_IDS:
        entry = billing.get(key)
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


def write_config(change) -> str:
    """Apply change(data) to config.json and write it atomically (mkstemp, 0600,
    fsync, replace).  Returns the file's path.

    The folder is created 0700.  Other keys of the existing file are kept.  An
    existing file is never replaced unless it is usable: a symlinked, foreign or
    group/other-writable folder or file, or a file that cannot be read or holds
    damaged JSON (or no JSON object) is refused with a readable SettingsError,
    so a damaged file (perhaps "keep forever") is not silently reset."""
    path = store_module.config_path()
    folder = os.path.dirname(path)
    old = os.umask(0o077)
    try:
        try:
            os.makedirs(folder, 0o700)
        except FileExistsError:
            pass
        except OSError as exc:
            raise SettingsError("The settings folder could not be created.") from exc
        _check_own_dir(folder)
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            st = None
        if st is not None:
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                raise SettingsError("The settings file is not a plain file.")
            if st.st_uid != os.geteuid():
                raise SettingsError("The settings file belongs to another account.")
            if st.st_mode & 0o022:
                raise SettingsError("Other accounts can change the settings file " + path
                                    + ", so it was not changed. Fix its permissions or delete it.")
        current = store_module._read_config() if st is not None else {}
        if not isinstance(current, dict):
            raise SettingsError("The settings file " + path + " cannot be read or is damaged, "
                                "so it was not replaced. Fix or delete it, then try again.")
        data = dict(current)
        change(data)
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        fd, tmp = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=folder)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fd = -1
                fh.write(text)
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
    except OSError as exc:
        raise SettingsError("The settings file could not be written.") from exc
    finally:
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
        return self._db_changed()

    def _fingerprint(self):
        """Database + WAL signature and the local day (a new day changes "today")."""
        now = self._now()
        day = _dt.datetime.fromtimestamp(int(now)).date()
        return db_fingerprint(self._db_path()), day

    def build_snapshot(self) -> dict:
        truncated = False
        error_text = None
        st = self._ensure_store()
        # Taken before reading, so a write during the read is seen at the next poll.
        self._last_fp = self._fingerprint()
        if st is None:
            today_data = _empty_today()
            stats7_data = _empty_stats("7d")
            error_text = self.store_error
        else:
            try:
                raw_today = reports.today(st)
                raw_stats7 = reports.stats(st, period="7d")
                today_data, t_trunc = _sanitize_today(raw_today)
                stats7_data, s_trunc = _sanitize_stats(raw_stats7)
                truncated = t_trunc or s_trunc
                self._has_live = bool(today_data["live"])
            except Exception as exc:  # noqa: BLE001
                today_data = _empty_today()
                stats7_data = _empty_stats("7d")
                error_text = clean_text(exc, STR_CAPS["error"]) or "Could not read the work log."
                log_diag(f"snapshot read failed: {error_text}", self._err)

        agents_data, a_trunc = self._detect_agents()
        truncated = truncated or a_trunc
        billing = read_billing()
        agents_data = [dict(a, billing=billing.get(a.get("id"))) for a in agents_data]

        snapshot = {
            "v": PROTOCOL_VERSION,
            "type": "snapshot",
            "today": today_data,
            "stats7": stats7_data,
            "agents": agents_data,
            "error": error_text,
            "agents_read_history": store_module.agents_read_history(),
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

        if cmd == "stats":
            return self._cmd_stats(req_id, params), False, False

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

        return (
            self._result(req_id, cmd, False, f"Unknown command: {clean_text(cmd, 32)}."),
            False,
            False,
        )

    def _cmd_history(self, req_id, params: dict) -> dict:
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "history", False, self.store_error or "Work log unavailable.")
        days = params.get("days", reports.DEFAULT_HISTORY_DAYS)
        topic = params.get("topic")
        agent = params.get("agent")
        if topic is not None and not isinstance(topic, str):
            return self._result(req_id, "history", False, "topic must be text.")
        if agent is not None and not isinstance(agent, str):
            return self._result(req_id, "history", False, "agent must be text.")
        try:
            raw_days = reports.history(st, days=days, topic=topic, agent=agent)
        except Exception as exc:  # noqa: BLE001
            log_diag(f"history failed: {exc}", self._err)
            return self._result(req_id, "history", False, str(exc) or "Could not load history.")
        clean_days, truncated = _sanitize_history(raw_days)
        count = sum(len(d["works"]) for d in clean_days)
        extra = {"days": clean_days}
        if truncated:
            extra["truncated"] = True
        label = "1 work" if count == 1 else f"{count} works"
        return self._result(req_id, "history", True, f"Loaded {label}.", **extra)

    def _cmd_stats(self, req_id, params: dict) -> dict:
        st = self._ensure_store()
        if st is None:
            return self._result(req_id, "stats", False, self.store_error or "Work log unavailable.")
        period = params.get("period", "7d")
        try:
            raw_stats = reports.stats(st, period=period)
        except Exception as exc:  # noqa: BLE001
            log_diag(f"stats failed: {exc}", self._err)
            return self._result(req_id, "stats", False, str(exc) or "Could not load statistics.")
        clean_st, truncated = _sanitize_stats(raw_stats)
        extra = {"stats": clean_st}
        if truncated:
            extra["truncated"] = True
        return self._result(req_id, "stats", True, "Loaded statistics.", **extra)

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
        fmt = params.get("fmt", "markdown")
        try:
            path = reports.export(st, days=days, fmt=fmt)  # Markdown only
        except Exception as exc:  # noqa: BLE001
            log_diag(f"export failed: {exc}", self._err)
            return self._result(req_id, "export", False, str(exc) or "Export failed.")
        clean_path = clean_text(path, STR_CAPS["path"])
        return self._result(
            req_id, "export", True, f"Saved export to {clean_path}.",
            path=clean_path,
        )

    def _settings_payload(self) -> dict:
        info = read_settings()
        return {
            "settings": {"retention_days": info["retention_days"],
                         "agents_read_history": info["agents_read_history"]},
            **self._topics_payload(),
            **({"problem": clean_text(info["problem"], STR_CAPS["problem"])} if info["problem"] else {}),
        }

    def _topics_payload(self) -> dict:
        """Settings → Topics: the topics of the works kept plus the muted ones,
        [{topic, key, works, muted}] ordered by key, and the muted keys."""
        muted = store_module.muted_topics()
        counts = []
        st = self._ensure_store()
        if st is not None:
            try:
                counts = st.topic_counts()
            except Exception as exc:  # noqa: BLE001
                log_diag(f"topic list failed: {exc}", self._err)
        # Rows by the exact key; the panel gets the key as hex ("id") to send back,
        # and only cleaned text to show ("topic", "key").
        def row(key, topic, works):
            shown = clean_text(topic, STR_CAPS["topic"]) or clean_text(key, STR_CAPS["topic"]) or "…"
            return {"id": key.encode("utf-8").hex(), "topic": shown,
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
                "muted_topics": [clean_text(t, STR_CAPS["key"]) for t in muted]}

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
        """Read the settings, or write retention_days (and prune right away) and/or
        agents_read_history.  Both values are checked before anything is written."""
        has_days = "retention_days" in params
        has_read = "agents_read_history" in params
        if not has_days and not has_read:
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

        def change(data):
            if has_days:
                data["retention_days"] = days
            if has_read:
                data["agents_read_history"] = read_history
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
        if not isinstance(agent, str) or agent not in BILLING_AGENT_IDS:
            return self._result(req_id, "billing", False, "Unknown agent.")
        kind = params.get("type")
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
