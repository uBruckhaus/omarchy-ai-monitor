"""AI Monitor work log storage (milestone 1).

One SQLite database (WAL) shared by every AI Monitor process: each agent's MCP
server, the bar widget helper and, later, a Maprisma desktop app.  This module
is the only code that writes it.  Every text is cleaned at the write boundary:
control characters removed, lengths capped and common secrets replaced with
``[REDACTED]``.

Python 3 standard library only.  No network, no subprocesses, no signals.
See docs/CONTRACT.md for the binding API and docs/CONTRACT.md "Decisions".
"""

from __future__ import annotations

import datetime as _dt
import functools
import itertools
import json
import math
import os
import re
import secrets
import sqlite3
import stat
import threading
import time
from contextlib import contextmanager
from pathlib import Path

__all__ = [
    "StoreError",
    "Store",
    "open_store",
    "default_data_dir",
    "config_path",
    "read_starttime",
    "sanitize_text",
    "sanitize_list",
    "redact_secrets",
    "SCHEMA_VERSION",
    "agent_key",
    "BILLING_TYPES",
    "TopicMuted",
    "topic_key",
    "GROUP_BY",
    "UNCATEGORISED_ID",
    "GROUP_ICONS",
    "GROUP_PALETTE",
    "DEFAULT_TOPIC_GROUPS",
    "MAX_TOPIC_GROUPS",
    "MAX_GROUP_TOPICS",
    "MAX_TOTAL_GROUP_TOPICS",
    "MAX_GROUP_RULES",
    "EXPORT_LIMIT",
    "clean_group_name",
    "REGEX_TOO_COMPLEX_ERROR",
    "validate_group_regex",
    "default_topic_groups",
    "topic_groups_version_unknown",
    "clean_topic_groups",
    "topic_groups",
    "group_display",
    "group_of",
    "new_group_id",
    "UI_MODES",
    "DEFAULT_UI_MODE",
    "ui_mode",
    "MANUAL_ENTRY_CLIENT",
    "RECEIVING_WINDOW_SECONDS",
    "token_collection_for",
    "read_token_collection",
    "impact_estimates_enabled",
    "clean_git_sha",
    "clean_repo_url",
]

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

SCHEMA_VERSION = 5
MANUAL_ENTRY_CLIENT = "manual-quick-note"
RECEIVING_WINDOW_SECONDS = 300
APP_DIR = "ai-monitor"
DB_NAME = "ai-monitor.sqlite3"
CONFIG_NAME = "config.json"
BUSY_TIMEOUT_MS = 5000
CONFIG_MAX_BYTES = 64 * 1024
DEFAULT_RETENTION_DAYS = 365
MAX_RETENTION_DAYS = 36500
NOTES_PER_WORK = 50
MAX_DURATION_MINUTES = 1440
MAX_DAYS = 365
MAX_LIMIT = 100
EXPORT_LIMIT = 50_000
REPORT_ITEMS = 100
REPORT_GROUPS = 400
ACTIVE_LIMIT = 100
ORPHAN_SCAN_LIMIT = 1000
AUTO_CLOSE_LIMIT = 1000
PRUNE_BATCH = 500
PRUNE_MAX_BATCHES = 10
MAX_TOKENS = 10**13
MAX_COST_USD = 1_000_000.0
PID_MAX = 4_194_304
PROC_STAT_READ = 4096
DEFAULT_TOPIC = "General"
# config.json "muted_topics": topics the user switched off in Settings → Topics.
MAX_MUTED_TOPICS = 100
TOPIC_LIST_LIMIT = 200

CAPS = {
    "title": 160,
    "topic": 60,
    "description": 500,
    "note": 240,
    "summary": 2000,
    "highlight": 200,
    "tag": 40,
    "agent": 80,
    "model": 120,
    "client": 120,
    "language": 35,
    "query": 200,
    "repo_name": 120,
    "repo_branch": 120,
    "git_sha": 40,
    "github_url": 300,
}
UI_MODES = ("everyday", "developer")
DEFAULT_UI_MODE = "everyday"
MAX_HIGHLIGHTS = 12
MAX_TAGS = 12

STATUSES = ("active", "paused", "done")
FINISH_OUTCOMES = ("done", "partial", "cancelled")
OUTCOMES = FINISH_OUTCOMES + ("auto_closed",)
NOTE_KINDS = ("start", "note", "pause", "resume", "finish", "auto_closed")
GROUP_BY = ("day", "topic", "agent", "group")
# How the user pays for an agent (config.json "billing", set in the panel per agent).
BILLING_TYPES = ("subscription", "per_use", "local", "free")
BILLING_PLAN_CAP = 40

# Topic groups (docs/TOPIC-GROUPS.md, shared with Maprisma AI Monitor).
UNCATEGORISED_ID = "uncategorised"
UNCATEGORISED_DEFAULT = {
    "id": UNCATEGORISED_ID,
    "name": "Uncategorised",
    "color": "#6e738d",
    "icon": "help",
}
MAX_TOPIC_GROUPS = 32
MAX_GROUP_TOPICS = 500
MAX_TOTAL_GROUP_TOPICS = 1000
MAX_GROUP_RULES = 20
GROUP_NAME_CAP = 40
GROUP_RULE_TEXT_CAP = 80
GROUP_REGEX_SUBJECT_CAP = 200
GROUP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
GROUP_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
RULE_FIELDS = ("topic", "title", "agent")
RULE_MATCHES = ("contains", "is", "regex")
_REGEX_ALLOWED_SHORTHANDS = frozenset("dsDS")
_REGEX_ALLOWED_ESCAPED_PUNCT = frozenset(r".\()[]{}*+?|^$/")
_REGEX_MAX_QUANT = 100
GROUP_ICONS = (
    "code", "mail", "image", "computer", "edit", "school", "home", "event",
    "folder", "help", "chart", "music", "game", "work", "star", "build",
)
GROUP_PALETTE = (
    "#4dd6c8", "#f5a97f", "#c6a0f6", "#8aadf4",
    "#eed49f", "#a6da95", "#f0c6c6", "#ee99a0",
)
DEFAULT_TOPIC_GROUPS = (
    {
        "id": "coding",
        "name": "Vibe coding",
        "color": "#4dd6c8",
        "icon": "code",
        "rules": ("code", "app", "plugin", "website", "maprisma", "script", "bug"),
    },
    {
        "id": "mail",
        "name": "Mail & Office",
        "color": "#f5a97f",
        "icon": "mail",
        "rules": ("mail", "email", "office", "calendar", "invoice"),
    },
    {
        "id": "media",
        "name": "Images & Media",
        "color": "#c6a0f6",
        "icon": "image",
        "rules": ("image", "photo", "picture", "video", "audio", "design"),
    },
    {
        "id": "system",
        "name": "PC setup & System",
        "color": "#8aadf4",
        "icon": "computer",
        "rules": ("setup", "linux", "system", "desktop", "driver", "install",
                  "omarchy", "kde", "cosmic", "hyprland"),
    },
    {
        "id": "writing",
        "name": "Writing",
        "color": "#eed49f",
        "icon": "edit",
        "rules": ("writing", "text", "letter", "docs", "translation"),
    },
    {
        "id": "research",
        "name": "Research & Learning",
        "color": "#a6da95",
        "icon": "school",
        "rules": ("research", "learn", "compare", "study"),
    },
    {
        "id": "home",
        "name": "Smart home",
        "color": "#f0c6c6",
        "icon": "home",
        "rules": ("home assistant", "smart home", "lights", "hue"),
    },
    {
        "id": "personal",
        "name": "Planning & Personal",
        "color": "#ee99a0",
        "icon": "event",
        "rules": ("plan", "trip", "holiday", "recipe", "shopping"),
    },
)
_DEFAULT_GROUPS_BY_ID = {entry["id"]: entry for entry in DEFAULT_TOPIC_GROUPS}

# Names agents report (MCP clientInfo.name, or the free agent name a tool call
# gives) -> the connect.py agent id, which keys config.json "billing".  Checked in
# this order (Antigravity before Gemini).  Seen in the clients (2026-12-05):
# Claude Code "claude-code", Codex "codex-mcp-client", Antigravity "antigravity-client",
# Gemini CLI "gemini-cli-mcp-client".  The panel's Model.js uses the same table.
AGENT_ALIASES = (
    ("agy", re.compile(r"antigravity|(^|[^a-z])agy([^a-z]|$)", re.I)),
    ("claude", re.compile(r"claude", re.I)),
    ("gemini", re.compile(r"gemini", re.I)),
    ("opencode", re.compile(r"open.?code", re.I)),
    ("copilot", re.compile(r"copilot", re.I)),
    ("lmstudio", re.compile(r"lm.?studio|(^|[^a-z])lms([^a-z]|$)", re.I)),
    ("codex", re.compile(r"codex", re.I)),
    ("goose", re.compile(r"goose", re.I)),
    ("pi", re.compile(r"^pi(?:[\s_-]+(?:coding[\s_-]*)?agent)?$", re.I)),
)

# MCP client names (clientInfo.name) of the known agents -> the name people know.
# Only exact client names: anything else (an agent's own wording) stays as it is.
CLIENT_LABELS = {
    "claude-code": "Claude Code",
    "codex-mcp-client": "Codex",
    "antigravity-client": "Antigravity",
    "gemini-cli-mcp-client": "Gemini CLI",
    "opencode": "OpenCode",
    "lmstudio": "LM Studio",
    "lm-studio": "LM Studio",
    "goose": "Goose",
    "pi": "Pi",
    "pi-coding-agent": "Pi",
}


# Names an agent may write itself ("Antigravity (agy)", "OpenAI Codex") -> one
# readable name per known agent. Claude needs "code": Claude Desktop is another app.
LABEL_PATTERNS = (
    ("Antigravity", re.compile(r"antigravity|(^|[^a-z])agy([^a-z]|$)", re.I)),
    ("Claude Code", re.compile(r"claude[\s_-]*code", re.I)),
    ("Gemini CLI", re.compile(r"gemini[\s_-]*cli", re.I)),
    ("OpenCode", re.compile(r"^open[\s_-]?code\b", re.I)),
    ("Copilot CLI", re.compile(r"copilot[\s_-]*cli", re.I)),
    ("LM Studio", re.compile(r"lm[\s_-]?studio", re.I)),
    ("Codex", re.compile(r"codex", re.I)),
    ("Goose", re.compile(r"^goose\b", re.I)),
    ("Pi", re.compile(r"^pi(?:[\s_-]+(?:coding[\s_-]*)?agent)?$", re.I)),
)

_DYNAMIC_AGENT_ID_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,39}\Z")


def is_valid_agent_id(agent_id) -> bool:
    """Whether agent_id is a safe normalized identifier (built-in or dynamic)."""
    return isinstance(agent_id, str) and bool(_DYNAMIC_AGENT_ID_RE.fullmatch(agent_id))


def normalize_agent_slug(name) -> str | None:
    """Normalize an agent display or MCP client name to a safe lowercase slug."""
    if not isinstance(name, str) or not name.strip():
        return None
    text = name.strip()[:200].lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", text).strip("-")
    return slug if is_valid_agent_id(slug) else None


def agent_label(name):
    """The readable agent name for a known agent or MCP client name; others unchanged."""
    if not isinstance(name, str) or not name.strip():
        return name
    exact = CLIENT_LABELS.get(name.strip().lower())
    if exact:
        return exact
    for label, pattern in LABEL_PATTERNS:
        if pattern.search(name):
            return label
    return name


def _normalize_agents(conn) -> None:
    """Older entries (or agents running older code) may carry raw names: unify them."""
    rows = conn.execute("SELECT DISTINCT agent FROM works WHERE agent IS NOT NULL LIMIT 500").fetchall()
    for (raw,) in rows:
        label = agent_label(raw)
        if label != raw:
            conn.execute("UPDATE works SET agent = ? WHERE agent = ?", (label, raw))


_PUBLIC_COLUMNS = (
    "id", "title", "topic", "description", "summary", "status", "outcome",
    "agent", "model", "client", "language", "started_at", "updated_at",
    "ended_at", "active_seconds", "paused_at", "input_tokens",
    "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "reasoning_tokens", "cost_usd", "billing", "billing_plan",
    "repo_name", "repo_branch", "git_base_sha", "git_head_sha", "github_url",
)
_WORK_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,64}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_GIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_REPO_URL_RE = re.compile(
    r"^https://(?:github\.com|gitlab\.com|codeberg\.org)/[A-Za-z0-9._-]+/[A-Za-z0-9._/-]{1,220}$"
)


class StoreError(Exception):
    """A user-readable problem, safe to show to the agent."""


class TopicMuted(StoreError):
    """The work's topic is switched off (config.json "muted_topics"): nothing is stored.

    Not a failure for the agent: the MCP server answers with a plain, non-error
    text (it checks ``topic_muted``) and never names the muted topics."""

    topic_muted = True

    def __init__(self, message="This topic is not recorded: the user switched it off "
                               "in AI Monitor."):
        super().__init__(message)


def _euid() -> int:
    return os.geteuid()


# --------------------------------------------------------------------------
# Sanitizing
# --------------------------------------------------------------------------

_SURROGATES = re.compile("[\ud800-\udfff]")
_NEWLINES = re.compile("\r\n|[\r\x0b\x0c\x85  ]")
_CONTROL = re.compile(
    "[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f"
    "​‎‏‪-‮⁠⁦-⁩﻿￹-￻]"
)
_SPACES = re.compile(r"[ \t]+")
_MANY_NEWLINES = re.compile(r"\n{3,}")
_REDACTED = "[REDACTED]"

_PEM_HEADER_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ")
_PEM_TAIL_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ ")


def _find_pem_delimiter(text: str, marker: str, start: int) -> tuple[int, int] | None:
    """Linear-time search for `-----<marker>[A-Z0-9 ]*PRIVATE KEY[A-Z ]*-----`."""
    n = len(text)
    pos = start
    mlen = len(marker)
    while pos < n:
        idx = text.find(marker, pos)
        if idx < 0:
            return None
        i = idx + mlen
        while i < n and text[i] in _PEM_HEADER_CHARS:
            i += 1
        if text.startswith("-----", i):
            label = text[idx + mlen : i]
            pk = label.rfind("PRIVATE KEY")
            if pk >= 0:
                tail = label[pk + len("PRIVATE KEY") :]
                if all(ch in _PEM_TAIL_CHARS for ch in tail):
                    return idx, i + 5
            pos = i
        else:
            pos = max(idx + mlen, i)
    return None


class _LinearPemRedactor:
    def sub(self, repl: str, text: str) -> str:
        if "-----BEGIN" not in text:
            return text
        out: list[str] = []
        pos = 0
        n = len(text)
        while pos < n:
            begin = _find_pem_delimiter(text, "-----BEGIN", pos)
            if begin is None:
                out.append(text[pos:])
                break
            b_start, b_end = begin
            out.append(text[pos:b_start])
            out.append(repl)
            end = _find_pem_delimiter(text, "-----END", b_end)
            if end is None:
                pos = n
                break
            pos = end[1]
        return "".join(out)


_B64URL_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
_ALNUM_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")


class _LinearJwtRedactor:
    """Linear O(n) JWT redactor preserving `(?<![A-Za-z0-9])eyJ...` boundary without backtracking."""

    def sub(self, repl: str, text: str) -> str:
        if "eyJ" not in text:
            return text
        out: list[str] = []
        n = len(text)
        last_emit = 0
        pos = 0
        while pos < n:
            idx = text.find("eyJ", pos)
            if idx < 0:
                break
            if idx > 0 and text[idx - 1] in _ALNUM_CHARS:
                pos = idx + 3
                continue
            # Scan first base64url segment (starts with 'eyJ', needs >= 10 more chars before '.')
            i = idx + 3
            while i < n and text[i] in _B64URL_CHARS:
                i += 1
            if i - (idx + 3) < 10 or i >= n or text[i] != ".":
                # No dot after this base64url run — skip past the whole run in O(1) amortized!
                pos = i
                continue
            # Scan second base64url segment (>= 10 chars before '.')
            j = i + 1
            while j < n and text[j] in _B64URL_CHARS:
                j += 1
            if j - (i + 1) < 10 or j >= n or text[j] != ".":
                pos = j
                continue
            # Scan third base64url segment (>= 10 chars)
            k = j + 1
            while k < n and text[k] in _B64URL_CHARS:
                k += 1
            if k - (j + 1) < 10:
                pos = k
                continue
            out.append(text[last_emit:idx])
            out.append(repl)
            last_emit = k
            pos = k
        if last_emit == 0:
            return text
        out.append(text[last_emit:])
        return "".join(out)


# (name, pattern, replacement); applied in this order.
SECRET_PATTERNS = (
    ("pem_private_key", _LinearPemRedactor(), _REDACTED),
    ("url_credentials", re.compile(
        r"\b([A-Za-z][A-Za-z0-9+.\-]{0,20}://)[^\s/@:]*:[^\s/@]+@"),
        r"\1" + _REDACTED + "@"),
    ("bearer", re.compile(
        r"(?i)\b(bearer)\s+(?=[A-Za-z._~+/\-]*[0-9])[A-Za-z0-9._~+/\-]{16,}=*"),
        r"\1 " + _REDACTED),
    ("sk_key", re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{16,}"), _REDACTED),
    ("github_token", re.compile(
        r"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
        _REDACTED),
    ("google_api_key", re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_\-]{30,}"), _REDACTED),
    ("slack_token", re.compile(r"(?<![A-Za-z0-9])xox[a-z]-[A-Za-z0-9\-]{10,}"), _REDACTED),
    ("aws_access_key", re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Za-z])"),
     _REDACTED),
    ("huggingface_token", re.compile(r"(?<![A-Za-z0-9])hf_[A-Za-z0-9]{30,}"), _REDACTED),
    ("jwt", _LinearJwtRedactor(), _REDACTED),
    ("keyword_token", re.compile(
        r"(?i)((?:key|token|secret|passw(?:or)?d|pwd)[A-Za-z0-9_\-]*[\"']?"
        r"\s*(?:(?:[:=]|\bis\b)\s*)?[\"']?)[A-Za-z0-9+/_\-]{32,}={0,2}"),
        r"\1" + _REDACTED),
    ("password_assignment", re.compile(
        r"(?i)\b(passw(?:or)?d|passwd|pwd)(\s*[:=]\s*)(?!\[REDACTED\])[^\s,;]+"),
        r"\1\2" + _REDACTED),
)


def redact_secrets(text: str) -> str:
    """Replace common secret shapes with [REDACTED]."""
    for _name, pattern, repl in SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def _coerce_text(value, window: int) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value[:window]  # also turns a str subclass into a plain str
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value[: window * 4]).decode("utf-8", "replace")[:window]
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)[:window]
    return ""


def _sanitize(value, cap: int, multiline: bool) -> str:
    cap = max(1, int(cap))
    window = cap * 2 + 8192  # bounded work on huge input; secrets near the cap still match
    text = _coerce_text(value, window)
    if not text:
        return ""
    text = _SURROGATES.sub("", text)
    text = _NEWLINES.sub("\n", text)
    text = text.replace("\t", " ")
    text = _CONTROL.sub("", text)
    if multiline:
        text = "\n".join(_SPACES.sub(" ", line).strip() for line in text.split("\n"))
        text = _MANY_NEWLINES.sub("\n\n", text)
    else:
        text = _SPACES.sub(" ", text.replace("\n", " "))
    text = redact_secrets(text).strip()
    if len(text) > cap:
        text = text[: cap - 1].rstrip() + "…"
    return text


def sanitize_text(value, cap: int, *, multiline: bool = False) -> str:
    """Clean one text for storage. Never raises; odd input becomes ''."""
    try:
        return _sanitize(value, cap, multiline)
    except Exception:  # noqa: BLE001 - the write boundary must never fail on input
        return ""


def sanitize_list(value, cap: int, max_items: int, *, casefold_dedupe: bool = False) -> list:
    """Clean a list of short texts: drop empties and duplicates, keep order. Never raises."""
    try:
        if isinstance(value, (str, bytes)):
            items = [value]
        elif isinstance(value, (list, tuple)):
            items = itertools.islice(value, max_items * 8 + 32)
        else:
            return []
        out, seen = [], set()
        for item in items:
            text = sanitize_text(item, cap)
            if not text:
                continue
            key = text.casefold() if casefold_dedupe else text
            if key in seen:
                continue
            seen.add(key)
            out.append(text)
        return out
    except Exception:  # noqa: BLE001
        return []


def _merge(existing: list, new: list, max_items: int, *, keep: str, casefold: bool) -> list:
    out, seen = [], set()
    for text in list(existing) + list(new):
        key = text.casefold() if casefold else text
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
    if len(out) > max_items:
        out = out[-max_items:] if keep == "newest" else out[:max_items]
    return out


def _load_list(raw) -> list:
    """Read a *_json column defensively (another app may have written it)."""
    if not isinstance(raw, str) or len(raw) > 200_000:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return []
    if not isinstance(data, list):
        return []
    return [x for x in data[:50] if isinstance(x, str)]


def _dump_list(items: list) -> str:
    return json.dumps(items, ensure_ascii=False)


# --------------------------------------------------------------------------
# Numbers and times
# --------------------------------------------------------------------------

def _number(name: str, value, *, integer: bool):
    if value is None:
        return None
    if isinstance(value, bool):
        raise StoreError(f"{name} must be a number.")
    if isinstance(value, str):
        try:
            value = float(value.strip()[:40])
        except ValueError:
            raise StoreError(f"{name} must be a number.") from None
    if not isinstance(value, (int, float)):
        raise StoreError(f"{name} must be a number.")
    if isinstance(value, float) and not math.isfinite(value):
        raise StoreError(f"{name} must be a finite number.")
    return int(value) if integer else float(value)


def _tokens(name: str, value):
    value = _number(name, value, integer=True)
    if value is None:
        return None
    if value < 0:
        raise StoreError(f"{name} cannot be negative.")
    return min(value, MAX_TOKENS)


def _cost(value):
    value = _number("cost_usd", value, integer=False)
    if value is None:
        return None
    if value < 0:
        raise StoreError("cost_usd cannot be negative.")
    return round(min(value, MAX_COST_USD), 6)


def _duration_seconds(value):
    value = _number("duration_minutes", value, integer=False)
    if value is None:
        return None
    minutes = min(max(int(round(value)), 0), MAX_DURATION_MINUTES)
    return minutes * 60


def _clamp_int(value, lo: int, hi: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return default
    try:
        number = float(value) if not isinstance(value, int) else value
        if isinstance(number, float):
            if not math.isfinite(number):
                return default
            number = int(number)
    except (ValueError, OverflowError):
        return default
    return min(max(number, lo), hi)


def _owner_pid(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= PID_MAX:
        raise StoreError("owner_pid must be a process id.")
    return value


def _owner_starttime(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StoreError("owner_starttime must be a non-negative whole number.")
    return value


def agent_key(name) -> str | None:
    """The connect.py id ("claude", "agy" …) for an agent name, or None when unknown."""
    if not isinstance(name, str) or not name.strip():
        return None
    text = name.strip()[:200]
    for key, pattern in AGENT_ALIASES:
        if text.lower() == key or pattern.search(text):
            return key
    return None


_TOPIC_MARKUP = str.maketrans("", "", "<>&")


def _key_norm(text) -> str:
    """Spaces collapsed, casefolded, capped at 60 (casefold can make text longer)."""
    return " ".join(str(text).split()).casefold()[: CAPS["topic"]].rstrip()


def topic_key(topic) -> str:
    """The exact form topics are switched off and deleted by: cleaned like a stored
    topic, spaces collapsed, casefolded, capped.  "Q&A" and "QA" stay different
    topics.  Empty is the default topic.  Repeated until it no longer changes
    (casefold can make a secret pattern match, or redaction text grow), so every
    key is a fixed point: topic_key(topic_key(t)) == topic_key(t)."""
    key = _key_norm(sanitize_text(topic, CAPS["topic"]) or DEFAULT_TOPIC)
    for _ in range(4):
        again = _key_norm(sanitize_text(key, CAPS["topic"]) or DEFAULT_TOPIC)
        if again == key:
            break
        key = again
    return key


def topic_loose(topic) -> str:
    """For filters only (History, work_list, work_report): like topic_key without
    < > &, because the panel shows topics without them.  Never used to delete."""
    return " ".join(topic_key(topic).translate(_TOPIC_MARKUP).split())


_RULE_CTRL_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f"
    "\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2060\u2066-\u2069\ufeff\ufff9-\ufffb"
    "\ud800-\udfff]"
)


def _fold_text(value) -> str:
    """Casefolded, spaces folded, control chars -> space (no cap, no redaction).
    Used for contains/is/regex topic-group rules on title/agent and rule texts."""
    if not isinstance(value, str):
        return ""
    text = _RULE_CTRL_RE.sub(" ", value)
    return " ".join(text.split()).casefold()


def clean_group_name(value) -> str:
    """Clean a topic group name like stored text (control chars, secret redaction,
    max 40 chars with '…' when cut)."""
    if not isinstance(value, str):
        return ""
    return sanitize_text(value, GROUP_NAME_CAP)


def _clean_rule_text(value) -> str:
    """Clean a non-regex rule text: control chars -> space, spaces folded, trimmed."""
    if not isinstance(value, str):
        return ""
    text = _RULE_CTRL_RE.sub(" ", value)
    return " ".join(text.split())


REGEX_TOO_COMPLEX_ERROR = (
    "Too complex: use at most one ?, *, + or {n,m}, "
    "and only after a single character or class."
)


_REGEX_MAX_BRANCH_BUDGET = 200


def _parse_regex_subset(pattern: str) -> str | None:
    """Validate pattern against the §8.6/§11 shared Dart/Python regex subset.

    Returns None when valid, or an error message string when invalid.
    """
    n = len(pattern)
    pos = 0
    variable_count = 0
    brace_total = 0
    alt_group_count = 0
    top_alts = 1
    group_alts = 1
    too_complex = False

    def parse_class() -> str | None:
        nonlocal pos
        if pos < n and pattern[pos] == "^":
            pos += 1
        count = 0
        while pos < n and pattern[pos] != "]":
            c = pattern[pos]
            if c == "[":
                return "POSIX classes and nested brackets are not supported."
            if c == "\\":
                pos += 1
                if pos >= n:
                    return "Trailing backslash in character class."
                esc = pattern[pos]
                pos += 1
                if esc in _REGEX_ALLOWED_SHORTHANDS:
                    is_single, start_ord = False, -1
                elif esc in _REGEX_ALLOWED_ESCAPED_PUNCT:
                    is_single, start_ord = True, ord(esc)
                else:
                    return f"Unsupported escape \\{esc}."
            else:
                pos += 1
                is_single, start_ord = True, ord(c)
            count += 1
            if pos < n and pattern[pos] == "-" and pos + 1 < n and pattern[pos + 1] != "]":
                if not is_single:
                    return "Invalid range in character class."
                pos += 1
                ec = pattern[pos]
                if ec == "[":
                    return "POSIX classes and nested brackets are not supported."
                if ec == "\\":
                    pos += 1
                    if pos >= n:
                        return "Trailing backslash in character class."
                    esc2 = pattern[pos]
                    pos += 1
                    if esc2 in _REGEX_ALLOWED_ESCAPED_PUNCT:
                        end_ord = ord(esc2)
                    else:
                        return "Invalid range endpoint in character class."
                else:
                    pos += 1
                    end_ord = ord(ec)
                if start_ord > end_ord:
                    return "Character range is out of order."
        if pos >= n or pattern[pos] != "]":
            return "Unclosed character class."
        if count == 0:
            return "Empty character class is not allowed."
        pos += 1
        return None

    def parse_quantifier() -> str | None:
        nonlocal pos, variable_count, brace_total, too_complex
        if pos >= n:
            return None
        c = pattern[pos]
        is_variable = False
        brace_add = 0
        if c in "*+?":
            pos += 1
            is_variable = True
        elif c == "{":
            pos += 1
            start = pos
            while pos < n and "0" <= pattern[pos] <= "9":
                pos += 1
            if pos == start or pos - start > 3:
                return "Invalid quantifier."
            lo = int(pattern[start:pos])
            if lo > _REGEX_MAX_QUANT:
                return f"Quantifier exceeds {_REGEX_MAX_QUANT}."
            if pos < n and pattern[pos] == ",":
                pos += 1
                if pos < n and pattern[pos] == "}":
                    pos += 1
                    is_variable = True
                    brace_add = lo
                else:
                    m_start = pos
                    while pos < n and "0" <= pattern[pos] <= "9":
                        pos += 1
                    if pos == m_start or pos - m_start > 3 or pos >= n or pattern[pos] != "}":
                        return "Invalid quantifier."
                    hi = int(pattern[m_start:pos])
                    if hi > _REGEX_MAX_QUANT:
                        return f"Quantifier exceeds {_REGEX_MAX_QUANT}."
                    if hi < lo:
                        return "Quantifier range is out of order."
                    pos += 1
                    is_variable = hi > lo
                    brace_add = hi
            elif pos < n and pattern[pos] == "}":
                pos += 1
                brace_add = lo
            else:
                return "Invalid quantifier."
        else:
            return None

        if pos < n and pattern[pos] == "?":
            pos += 1
        if pos < n and pattern[pos] in "*+?{":
            return "Possessive or chained quantifiers are not supported."
        if brace_add:
            brace_total += brace_add
            if brace_total > _REGEX_MAX_QUANT:
                too_complex = True
        if is_variable:
            variable_count += 1
            if variable_count > 1:
                too_complex = True
        return None

    def parse_alternation(depth: int) -> str | None:
        nonlocal pos, alt_group_count, top_alts, group_alts, too_complex
        if depth > 40:
            return "Pattern nesting is too deep."
        alts = 1
        while True:
            while pos < n and pattern[pos] not in "|)":
                c = pattern[pos]
                if c in "^$":
                    pos += 1
                    if pos < n and pattern[pos] in "*+?{":
                        return "Anchors cannot be quantified."
                elif c == ".":
                    pos += 1
                    err = parse_quantifier()
                    if err:
                        return err
                elif c == "(":
                    pos += 1
                    if pos < n and pattern[pos] == "?":
                        if pos + 1 < n and pattern[pos + 1] == ":":
                            pos += 2
                        else:
                            return "Only (?:...) non-capturing groups are supported."
                    err = parse_alternation(depth + 1)
                    if err:
                        return err
                    if pos >= n or pattern[pos] != ")":
                        return "Unclosed group."
                    pos += 1
                    if pos < n and pattern[pos] in "*+?{":
                        # A quantified group is too complex (§11.1), but finish the
                        # syntax check first so broken patterns say "not valid".
                        too_complex = True
                        err = parse_quantifier()
                        if err:
                            return err
                elif c == "[":
                    pos += 1
                    err = parse_class()
                    if err:
                        return err
                    err = parse_quantifier()
                    if err:
                        return err
                elif c == "\\":
                    pos += 1
                    if pos >= n:
                        return "Trailing backslash."
                    esc = pattern[pos]
                    pos += 1
                    if esc not in _REGEX_ALLOWED_SHORTHANDS and esc not in _REGEX_ALLOWED_ESCAPED_PUNCT:
                        return f"Unsupported escape \\{esc}."
                    err = parse_quantifier()
                    if err:
                        return err
                elif c in "*+?{}":
                    return f"Unexpected '{c}'."
                elif c == "]":
                    return "Unescaped ']' is not allowed."
                else:
                    pos += 1
                    err = parse_quantifier()
                    if err:
                        return err
            if pos < n and pattern[pos] == "|":
                alts += 1
                pos += 1
                continue
            break
        if depth == 0:
            top_alts = alts
        elif alts > 1:
            alt_group_count += 1
            if alt_group_count > 1:
                too_complex = True
            group_alts = alts
        return None

    err = parse_alternation(0)
    if err is not None:
        return err
    if pos != n:
        return "Unexpected ')' in pattern."
    if too_complex or top_alts * group_alts * (brace_total + 1) > _REGEX_MAX_BRANCH_BUDGET:
        return REGEX_TOO_COMPLEX_ERROR
    return None


def validate_group_regex(pattern) -> tuple[bool, str | None]:
    """Validate a regex rule pattern against the §8.6/§11 shared subset (1..80 chars, no control chars)."""
    if not isinstance(pattern, str) or not pattern:
        return False, "Pattern must not be empty."
    if len(pattern) > GROUP_RULE_TEXT_CAP:
        return False, f"Pattern must be at most {GROUP_RULE_TEXT_CAP} characters."
    if _RULE_CTRL_RE.search(pattern):
        return False, "Pattern contains unsupported characters."
    err = _parse_regex_subset(pattern)
    if err is not None:
        return False, err
    try:
        re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        return False, f"Invalid regular expression: {exc}"
    return True, None


def default_topic_groups() -> list[dict]:
    """Default topic groups (docs/TOPIC-GROUPS.md §5/§8.9): empty name/color/icon, default rules."""
    out = []
    for entry in DEFAULT_TOPIC_GROUPS:
        out.append({
            "id": entry["id"],
            "name": "",
            "color": "",
            "icon": "",
            "topics": [],
            "rules": [{"field": "topic", "match": "contains", "text": w}
                      for w in entry["rules"]],
        })
    return out


def topic_groups_version_unknown(raw) -> bool:
    """True when topic_groups carries a version value other than missing or 1 (§8.3)."""
    if not isinstance(raw, dict) or "version" not in raw:
        return False
    ver = raw["version"]
    return isinstance(ver, bool) or ver != 1


def clean_topic_groups(raw) -> list[dict]:
    """Validate and clean a config.json "topic_groups" value (§8.3/8.4/8.5/8.8/8.9).

    None or an invalid top-level value returns default_topic_groups().
    Unknown version still reads and cleans groups (writes are refused separately).
    An explicit empty groups list returns [].  Invalid entries are dropped.
    """
    if raw is None or not isinstance(raw, dict):
        return default_topic_groups()
    raw_groups = raw.get("groups")
    if not isinstance(raw_groups, list):
        return default_topic_groups()

    cleaned = []
    seen_ids = set()
    seen_topics = set()
    for entry in raw_groups[:MAX_TOPIC_GROUPS]:
        if not isinstance(entry, dict):
            continue
        gid = entry.get("id")
        if (not isinstance(gid, str) or gid == UNCATEGORISED_ID
                or not GROUP_ID_RE.fullmatch(gid) or gid in seen_ids):
            continue
        seen_ids.add(gid)

        name = clean_group_name(entry.get("name"))
        raw_color = entry.get("color")
        if isinstance(raw_color, str) and GROUP_COLOR_RE.fullmatch(raw_color):
            color = raw_color.lower()
        else:
            color = ""
        raw_icon = entry.get("icon")
        if isinstance(raw_icon, str) and raw_icon in GROUP_ICONS:
            icon = raw_icon
        else:
            icon = ""

        topics = []
        raw_topics = entry.get("topics")
        if isinstance(raw_topics, list):
            for t in raw_topics[:MAX_GROUP_TOPICS]:
                if len(seen_topics) >= MAX_TOTAL_GROUP_TOPICS:
                    break
                if not isinstance(t, str) or not sanitize_text(t, CAPS["topic"]):
                    continue
                tkey = topic_key(t)
                if not tkey or tkey in seen_topics:
                    continue
                seen_topics.add(tkey)
                topics.append(tkey)

        rules = []
        raw_rules = entry.get("rules")
        if isinstance(raw_rules, list):
            for rule in raw_rules[:MAX_GROUP_RULES]:
                if not isinstance(rule, dict):
                    continue
                field = rule.get("field")
                match = rule.get("match")
                text = rule.get("text")
                if field not in RULE_FIELDS or match not in RULE_MATCHES:
                    continue
                if not isinstance(text, str):
                    continue
                if match == "regex":
                    ok, _err = validate_group_regex(text)
                    if not ok:
                        continue
                    rules.append({"field": field, "match": "regex", "text": text})
                else:
                    clean_text_val = _clean_rule_text(text)
                    if not 1 <= len(clean_text_val) <= GROUP_RULE_TEXT_CAP:
                        continue
                    if not _fold_text(clean_text_val):
                        continue
                    rules.append({"field": field, "match": match, "text": clean_text_val})

        cleaned.append({
            "id": gid,
            "name": name,
            "color": color,
            "icon": icon,
            "topics": topics,
            "rules": rules,
        })
    return cleaned


def _copy_groups(groups: list[dict]) -> list[dict]:
    return [
        {
            "id": g["id"],
            "name": g["name"],
            "color": g["color"],
            "icon": g["icon"],
            "topics": list(g["topics"]),
            "rules": [dict(r) for r in g["rules"]],
        }
        for g in groups
    ]


_MATCHER_CACHE_LOCK = threading.Lock()
_MATCHER_CACHE: dict[str, "_GroupMatcher"] = {}
_MATCHER_CACHE_MAX = 16
_CONFIG_GROUPS_CACHE: tuple[str, bytes | None, list[dict], "_GroupMatcher"] | None = None


def _matcher_for_groups(groups: list[dict]) -> "_GroupMatcher":
    try:
        key = json.dumps(groups, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return _GroupMatcher(groups)
    with _MATCHER_CACHE_LOCK:
        cached = _MATCHER_CACHE.get(key)
        if cached is not None:
            return cached
    matcher = _GroupMatcher(groups)
    with _MATCHER_CACHE_LOCK:
        if len(_MATCHER_CACHE) >= _MATCHER_CACHE_MAX:
            _MATCHER_CACHE.pop(next(iter(_MATCHER_CACHE)))
        _MATCHER_CACHE[key] = matcher
    return matcher


def _cached_topic_groups_and_matcher(config=None) -> tuple[list[dict], "_GroupMatcher"]:
    """Return (groups, compiled_matcher) cached per config content (§8.16)."""
    global _CONFIG_GROUPS_CACHE
    if config is not None:
        if not isinstance(config, dict) or "topic_groups" not in config:
            groups = default_topic_groups()
        else:
            groups = clean_topic_groups(config.get("topic_groups"))
        return groups, _matcher_for_groups(groups)

    path, raw_bytes = _read_config_bytes()
    with _MATCHER_CACHE_LOCK:
        if (_CONFIG_GROUPS_CACHE is not None
                and _CONFIG_GROUPS_CACHE[0] == path
                and _CONFIG_GROUPS_CACHE[1] == raw_bytes):
            return _CONFIG_GROUPS_CACHE[2], _CONFIG_GROUPS_CACHE[3]

    if raw_bytes in (None, b""):
        groups = default_topic_groups()
    else:
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except (ValueError, RecursionError, UnicodeDecodeError):
            data = None
        if not isinstance(data, dict) or "topic_groups" not in data:
            groups = default_topic_groups()
        else:
            groups = clean_topic_groups(data.get("topic_groups"))
    matcher = _matcher_for_groups(groups)
    with _MATCHER_CACHE_LOCK:
        _CONFIG_GROUPS_CACHE = (path, raw_bytes, groups, matcher)
    return groups, matcher


def topic_groups(config=None) -> list[dict]:
    """Effective cleaned topic groups from config.json (or defaults when absent/invalid)."""
    groups, _matcher = _cached_topic_groups_and_matcher(config)
    return _copy_groups(groups)


def group_display(group: dict | None, index: int = 0) -> dict:
    """Resolve display metadata {id, name, color, icon} for a group dict or uncategorised."""
    if not isinstance(group, dict) or group.get("id") == UNCATEGORISED_ID:
        return dict(UNCATEGORISED_DEFAULT)
    gid = str(group.get("id") or UNCATEGORISED_ID)
    default_info = _DEFAULT_GROUPS_BY_ID.get(gid)
    raw_name = group.get("name") or ""
    name = raw_name if raw_name else (default_info["name"] if default_info else gid)
    raw_color = group.get("color") or ""
    if raw_color:
        color = raw_color
    elif default_info:
        color = default_info["color"]
    else:
        color = GROUP_PALETTE[index % len(GROUP_PALETTE)]
    raw_icon = group.get("icon") or ""
    if raw_icon:
        icon = raw_icon
    elif default_info:
        icon = default_info["icon"]
    else:
        icon = "folder"
    return {"id": gid, "name": name, "color": color, "icon": icon}


def new_group_id(existing_ids=()) -> str:
    """Generate a unique user group id: g-<8 hex>."""
    taken = set(existing_ids)
    taken.add(UNCATEGORISED_ID)
    for _ in range(64):
        candidate = "g-" + secrets.token_hex(4)
        if candidate not in taken:
            return candidate
    raise StoreError("Could not generate a unique group id.")


class _GroupMatcher:
    """Compiled topic group assignment engine: pinned > rules > uncategorised."""

    def __init__(self, groups: list[dict]):
        self.groups = groups
        self.pin_map: dict[str, str] = {}
        self.rules: list[tuple[str, str, str, object]] = []
        for grp in groups:
            gid = grp["id"]
            for tkey in grp.get("topics") or ():
                if tkey not in self.pin_map:
                    self.pin_map[tkey] = gid
            for rule in grp.get("rules") or ():
                field = rule.get("field")
                match = rule.get("match")
                text = rule.get("text")
                if field not in RULE_FIELDS or match not in RULE_MATCHES or not isinstance(text, str):
                    continue
                if match == "regex":
                    ok, _err = validate_group_regex(text)
                    if not ok:
                        continue
                    try:
                        compiled = re.compile(text, re.IGNORECASE)
                    except re.error:
                        continue
                    self.rules.append((gid, field, "regex", compiled))
                else:
                    cleaned = _clean_rule_text(text)
                    if not 1 <= len(cleaned) <= GROUP_RULE_TEXT_CAP:
                        continue
                    folded = _fold_text(cleaned)
                    if folded:
                        self.rules.append((gid, field, match, folded))

    def group_of(self, item) -> str:
        if isinstance(item, dict):
            raw_topic = item.get("topic")
            raw_title = item.get("title")
            raw_agent = item.get("agent")
        else:
            keys = item.keys() if hasattr(item, "keys") else ()
            raw_topic = item["topic"] if "topic" in keys else None
            raw_title = item["title"] if "title" in keys else None
            raw_agent = item["agent"] if "agent" in keys else None

        tkey = topic_key(raw_topic)
        pinned = self.pin_map.get(tkey)
        if pinned is not None:
            return pinned

        folded_title = None
        folded_agent = None
        for gid, field, match, target in self.rules:
            if field == "topic":
                subject = tkey
            elif field == "title":
                if folded_title is None:
                    folded_title = _fold_text(raw_title)
                subject = folded_title
            else:
                if folded_agent is None:
                    folded_agent = _fold_text(raw_agent)
                subject = folded_agent

            if match == "contains":
                if target in subject:
                    return gid
            elif match == "is":
                if subject == target:
                    return gid
            elif match == "regex":
                if target.search(subject[:GROUP_REGEX_SUBJECT_CAP]):
                    return gid
        return UNCATEGORISED_ID


def group_of(item, groups=None) -> str:
    """Assign a work item {topic, title, agent} to a group id (pinned > rules > uncategorised)."""
    if groups is None:
        _groups, matcher = _cached_topic_groups_and_matcher()
    else:
        matcher = _matcher_for_groups(groups)
    return matcher.group_of(item)


def muted_topics(config=None) -> list:
    """config.json "muted_topics" as topic keys, in order, without duplicates, at most
    MAX_MUTED_TOPICS.  A missing, unusable or wrong value (not a list) mutes nothing;
    entries that are not text are skipped."""
    if config is None:
        config = _read_config()
    raw = config.get("muted_topics") if isinstance(config, dict) else None
    if not isinstance(raw, list):
        return []
    out, seen = [], set()
    for item in itertools.islice(raw, MAX_MUTED_TOPICS * 4):
        if not isinstance(item, str):
            continue
        # The same key function as every work, also for hand-written entries.
        if not sanitize_text(item, CAPS["topic"]):
            continue
        key = topic_key(item)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
        if len(out) >= MAX_MUTED_TOPICS:
            break
    return out


def agents_read_history(config=None) -> bool:
    """config.json "agents_read_history" (Settings → Assistants may read the history).

    True only for a real JSON true; missing, any other value or a config that is
    missing, unsafe or unusable (see _read_config) means False: connected agents
    may then only write their own works (the MCP server offers no read tools)."""
    if config is None:
        config = _read_config()
    return isinstance(config, dict) and config.get("agents_read_history") is True


def ui_mode(config=None) -> str:
    """config.json "ui_mode" ("everyday" or "developer", default "everyday")."""
    if config is None:
        config = _read_config()
    raw = config.get("ui_mode") if isinstance(config, dict) else None
    return "developer" if raw == "developer" else DEFAULT_UI_MODE


def _normalize_agent_slug(name) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return None
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-")
    if not slug or len(slug) > 64:
        return None
    return slug


def token_collection_for(agent, *, config=None, read_disk: bool = True) -> bool:
    """config.json "token_collection[agent_id]" (default True).

    Fails closed (False) when config.json exists but is damaged or unsafe.
    """
    if config is None and read_disk:
        config = _read_config()
    if not isinstance(config, dict):
        return False
    candidates: list[str] = []
    if isinstance(agent, str) and "/" in agent:
        base = agent.split("/", 1)[0].strip()
        base_key = agent_key(base)
        if base_key:
            candidates.append(base_key)
    full_key = agent_key(agent)
    if full_key and full_key not in candidates:
        candidates.append(full_key)
    full_slug = _normalize_agent_slug(agent)
    if full_slug and full_slug not in candidates:
        candidates.append(full_slug)
    if not candidates:
        return True
    raw = config.get("token_collection")
    if not isinstance(raw, dict):
        return True
    for k in candidates:
        if raw.get(k) is False:
            return False
    return True


def read_token_collection(*, config=None) -> dict[str, bool]:
    """Return valid per-agent boolean overrides from config.json["token_collection"]."""
    if config is None:
        config = _read_config()
    raw = config.get("token_collection") if isinstance(config, dict) else None
    if not isinstance(raw, dict):
        return {}
    out: dict[str, bool] = {}
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, bool) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", k):
            out[k] = v
    return out


def impact_estimates_enabled(*, config=None, read_disk: bool = True) -> bool:
    """config.json "impact_estimates_enabled" (opt-in, default False, fails closed)."""
    if config is None and read_disk:
        config = _read_config()
    return isinstance(config, dict) and config.get("impact_estimates_enabled") is True


def _local_day_start_ts(d: _dt.date) -> int:
    """Epoch seconds at local midnight for calendar date ``d`` (historical DST-accurate)."""
    return int(_dt.datetime(d.year, d.month, d.day).astimezone().astimezone(_dt.timezone.utc).timestamp())


def _parse_local_day_bounds(raw_day) -> tuple[str, str, str] | None:
    if raw_day is None:
        return None
    if not isinstance(raw_day, str):
        raise StoreError("day must be YYYY-MM-DD.")
    clean = raw_day.strip()
    if not _DAY_RE.match(clean):
        raise StoreError("day must be YYYY-MM-DD.")
    try:
        d = _dt.date.fromisoformat(clean)
    except ValueError:
        raise StoreError("day must be YYYY-MM-DD.") from None
    return (
        clean,
        _iso(_local_day_start_ts(d)),
        _iso(_local_day_start_ts(d + _dt.timedelta(days=1))),
    )


def clean_git_sha(value) -> str | None:
    """Return a validated lowercase git hex SHA (7-40 chars) or None."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not _GIT_SHA_RE.match(s):
        return None
    return s.lower()


def clean_repo_url(value) -> str | None:
    """Return a validated https:// GitHub/GitLab/Codeberg URL or None."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if len(s) > CAPS["github_url"] or ".." in s:
        return None
    if not _REPO_URL_RE.match(s):
        return None
    # Never store a URL containing a recognized access-token/secret pattern.
    if redact_secrets(s) != s:
        return None
    return s


def _highlights_search_text(raw) -> str:
    return "\n".join(_load_list(raw))


def billing_for(agent) -> tuple:
    """(type, plan) set for this agent in config.json "billing", or (None, None).

    An unknown agent, a missing/unusable config or an unknown type give (None, None);
    the plan is kept only for subscriptions."""
    key = agent_key(agent) or normalize_agent_slug(agent)
    if key is None:
        return None, None
    config = _read_config()
    billing = config.get("billing") if isinstance(config, dict) else None
    entry = billing.get(key) if isinstance(billing, dict) else None
    if not isinstance(entry, dict):
        return None, None
    kind = entry.get("type")
    if kind not in BILLING_TYPES:
        return None, None
    plan = sanitize_text(entry.get("plan"), BILLING_PLAN_CAP) if kind == "subscription" else ""
    return kind, (plan or None)


def _iso(ts: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(ts)))


def _parse_iso(text) -> int | None:
    """UTC ISO-8601 text -> epoch seconds; None when unreadable."""
    if not isinstance(text, str) or not 10 <= len(text) <= 40:
        return None
    try:
        parsed = _dt.datetime.fromisoformat(text.strip().replace("z", "Z"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    try:
        return int(parsed.timestamp())
    except (OverflowError, OSError, ValueError):
        return None


def _parse_user_time(text) -> int:
    """started_at from an agent: ISO-8601; naive times are local time."""
    if not isinstance(text, str) or not 10 <= len(text.strip()) <= 40:
        raise StoreError("started_at must be an ISO-8601 time such as 2026-12-05T14:30:00Z.")
    try:
        parsed = _dt.datetime.fromisoformat(text.strip())
    except ValueError:
        raise StoreError(
            "started_at must be an ISO-8601 time such as 2026-12-05T14:30:00Z.") from None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()  # naive -> local time
    try:
        return int(parsed.timestamp())
    except (OverflowError, OSError, ValueError):
        raise StoreError("started_at is out of range.") from None


# --------------------------------------------------------------------------
# Paths and file checks
# --------------------------------------------------------------------------

def _xdg(var: str, fallback: str) -> str:
    value = os.environ.get(var, "")
    if value and os.path.isabs(value):
        return value
    return os.path.join(os.path.expanduser("~"), fallback)


def default_data_dir() -> str:
    return os.path.join(_xdg("XDG_DATA_HOME", ".local/share"), APP_DIR)


def config_path() -> str:
    return os.path.join(_xdg("XDG_CONFIG_HOME", ".config"), APP_DIR, CONFIG_NAME)


def _prepare_data_dir(path: str) -> str:
    path = os.path.abspath(path)
    old = os.umask(0o077)
    try:
        try:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        except OSError as exc:
            raise StoreError(f"Cannot create the data folder {path}: {exc.strerror}.") from None
    finally:
        os.umask(old)
    try:
        lst = os.lstat(path)
    except OSError as exc:
        raise StoreError(f"Cannot use the data folder {path}: {exc.strerror}.") from None
    if stat.S_ISLNK(lst.st_mode):
        raise StoreError(f"Refusing the data folder {path}: it is a symbolic link.")
    if not stat.S_ISDIR(lst.st_mode):
        raise StoreError(f"Refusing the data folder {path}: it is not a folder.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise StoreError(f"Cannot open the data folder {path}: {exc.strerror}.") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise StoreError(f"Refusing the data folder {path}: it is not a folder.")
        if st.st_uid != _euid():
            raise StoreError(f"Refusing the data folder {path}: it belongs to another user.")
        if st.st_mode & 0o022:
            raise StoreError(
                f"Refusing the data folder {path}: other users can write to it.")
        if stat.S_IMODE(st.st_mode) != 0o700:
            os.fchmod(fd, 0o700)
    finally:
        os.close(fd)
    return path


def _check_db_file(path: str, label: str) -> bool:
    """Validate an existing database-related file; return False if absent."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise StoreError(f"Cannot use the {label} {path}: {exc.strerror}.") from None
    if stat.S_ISLNK(st.st_mode):
        raise StoreError(f"Refusing the {label} {path}: it is a symbolic link.")
    if not stat.S_ISREG(st.st_mode):
        raise StoreError(f"Refusing the {label} {path}: it is not a regular file.")
    if st.st_uid != _euid():
        raise StoreError(f"Refusing the {label} {path}: it belongs to another user.")
    if stat.S_IMODE(st.st_mode) != 0o600:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
            try:
                fst = os.fstat(fd)
                if not stat.S_ISREG(fst.st_mode) or fst.st_uid != _euid():
                    raise StoreError(f"Refusing the {label} {path}: it changed while being checked.")
                os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
        except FileNotFoundError:
            # Gone between lstat and open (e.g. SQLite checkpoint): nothing to fix.
            return False
        except OSError as exc:
            raise StoreError(f"Cannot use the {label} {path}: {exc.strerror}.") from None
    return True


def _prepare_db_files(data_dir: str) -> str:
    db_path = os.path.join(data_dir, DB_NAME)
    exists = _check_db_file(db_path, "database")
    for suffix in ("-wal", "-shm"):
        _check_db_file(db_path + suffix, "database file")
    if not exists:
        old = os.umask(0o077)
        try:
            fd = os.open(db_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        except OSError as exc:
            raise StoreError(f"Cannot create the database {db_path}: {exc.strerror}.") from None
        finally:
            os.umask(old)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != _euid():
                raise StoreError(f"Refusing the database {db_path}.")
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
    return db_path


# --------------------------------------------------------------------------
# /proc
# --------------------------------------------------------------------------

def _read_proc_stat(pid, proc_root: str = "/proc"):
    """(state, starttime, uid) of a process, or None. One bounded read, read-only."""
    if isinstance(pid, bool) or not isinstance(pid, int) or not 1 <= pid <= PID_MAX:
        return None
    path = os.path.join(proc_root, str(pid), "stat")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        uid = os.fstat(fd).st_uid
        data = os.read(fd, PROC_STAT_READ)
    except OSError:
        return None
    finally:
        os.close(fd)
    end = data.rfind(b")")  # comm may contain spaces and parentheses
    if end < 0:
        return None
    fields = data[end + 1:].split()
    # fields[0] is field 3 (state); field 22 (starttime) is fields[19].
    if len(fields) < 20:
        return None
    try:
        state = fields[0].decode("ascii", "replace")
        starttime = int(fields[19])
    except ValueError:
        return None
    return state, starttime, uid


def read_starttime(pid, proc_root: str = "/proc") -> int | None:
    """Start time (clock ticks since boot, /proc/<pid>/stat field 22) or None."""
    info = _read_proc_stat(pid, proc_root)
    return info[1] if info else None


# --------------------------------------------------------------------------
# Schema
# --------------------------------------------------------------------------

def _migrate_to_1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS works (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            topic TEXT,
            description TEXT,
            summary TEXT,
            highlights_json TEXT NOT NULL DEFAULT '[]',
            tags_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL,
            outcome TEXT,
            agent TEXT,
            model TEXT,
            client TEXT,
            language TEXT,
            started_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            ended_at TEXT,
            active_seconds INTEGER NOT NULL DEFAULT 0,
            paused_at TEXT,
            input_tokens INTEGER,
            output_tokens INTEGER,
            cost_usd REAL,
            owner_pid INTEGER,
            owner_starttime INTEGER
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS works_started_at ON works(started_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS works_status ON works(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS works_ended_at ON works(ended_at)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY,
            work_id TEXT NOT NULL REFERENCES works(id) ON DELETE CASCADE,
            ts TEXT NOT NULL,
            kind TEXT NOT NULL,
            text TEXT
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS notes_work ON notes(work_id, id)")
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")


def _migrate_to_2(conn: sqlite3.Connection) -> None:
    """Payment type of the agent at the time of the work (copied from config.json)."""
    have = {row[1] for row in conn.execute("PRAGMA table_info(works)")}
    if "billing" not in have:
        conn.execute("ALTER TABLE works ADD COLUMN billing TEXT")
    if "billing_plan" not in have:
        conn.execute("ALTER TABLE works ADD COLUMN billing_plan TEXT")


def _migrate_to_3(conn: sqlite3.Connection) -> None:
    """Known MCP client names (e.g. "claude-code") become readable agent names."""
    for client, label in CLIENT_LABELS.items():
        conn.execute("UPDATE works SET agent = ? WHERE lower(agent) = ?", (label, client))


def _migrate_to_4(conn: sqlite3.Connection) -> None:
    """Optional Developer mode Git/GitHub context columns (additive, nullable)."""
    have = {row[1] for row in conn.execute("PRAGMA table_info(works)")}
    for col in ("repo_name", "repo_branch", "git_base_sha", "git_head_sha", "github_url"):
        if col not in have:
            conn.execute(f"ALTER TABLE works ADD COLUMN {col} TEXT")


def _migrate_to_5(conn: sqlite3.Connection) -> None:
    """Normalized cache/reasoning token columns + opaque session_links table (additive)."""
    have = {row[1] for row in conn.execute("PRAGMA table_info(works)")}
    for col in ("cache_read_tokens", "cache_write_tokens", "reasoning_tokens"):
        if col not in have:
            conn.execute(f"ALTER TABLE works ADD COLUMN {col} INTEGER")
    if "revision" not in have:
        conn.execute("ALTER TABLE works ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS session_links (
            session_key TEXT PRIMARY KEY,
            agent TEXT NOT NULL,
            work_id TEXT NOT NULL REFERENCES works(id) ON DELETE CASCADE,
            input_tokens INTEGER,
            output_tokens INTEGER,
            cache_read_tokens INTEGER,
            cache_write_tokens INTEGER,
            reasoning_tokens INTEGER,
            cost_usd REAL,
            file_mtime_ms INTEGER,
            file_size INTEGER,
            updated_at TEXT NOT NULL
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS session_links_work ON session_links(work_id)")
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS works_bump_revision
           AFTER UPDATE OF title, summary, topic, status, outcome, updated_at ON works
           WHEN NEW.revision = OLD.revision
           BEGIN
               UPDATE works SET revision = COALESCE(OLD.revision, 0) + 1 WHERE id = NEW.id;
           END"""
    )


# Additive-only migrations: version -> function bringing the schema to it.
MIGRATIONS = {
    1: _migrate_to_1,
    2: _migrate_to_2,
    3: _migrate_to_3,
    4: _migrate_to_4,
    5: _migrate_to_5,
}


def _user_version(conn) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _migrate(conn: sqlite3.Connection, target: int = SCHEMA_VERSION) -> None:
    if _user_version(conn) >= target:
        return  # newer schemas are additive; this code keeps working on them
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = _user_version(conn)  # re-check under the write lock
        for step in range(version + 1, target + 1):
            MIGRATIONS[step](conn)
            conn.execute(f"PRAGMA user_version = {int(step)}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


# --------------------------------------------------------------------------
# Store
# --------------------------------------------------------------------------

def _guard(method):
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        if self._conn is None:
            raise StoreError("The work log is closed.")
        try:
            return method(self, *args, **kwargs)
        except sqlite3.OperationalError as exc:
            text = str(exc).lower()
            if "locked" in text or "busy" in text:
                raise StoreError("The work log is busy right now; please try again.") from None
            raise StoreError("The work log could not be read or written.") from None
        except (sqlite3.ProgrammingError, sqlite3.InterfaceError):
            raise
        except sqlite3.DatabaseError:
            raise StoreError("The work log database is damaged or not a database.") from None
    return wrapper


_MD_ESCAPE = re.compile(r"([\\`*_\[\]|<>#&])")


def md_escape(text: str) -> str:
    """Backslash-escape Markdown punctuation (also used by reports.py)."""
    return _MD_ESCAPE.sub(r"\\\1", text)


def _md(text) -> str:
    """Inline Markdown-safe text (one line, punctuation escaped)."""
    return md_escape(sanitize_text(text, 2000))


def _fmt_seconds(seconds) -> str:
    seconds = int(seconds or 0)
    if seconds < 60:
        return "under 1 min" if seconds > 0 else "0 min"
    minutes = seconds // 60
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


class Store:
    """The work log. Create with open_store(); safe to share between threads."""

    def __init__(self, conn: sqlite3.Connection, data_dir: str, db_path: str,
                 clock=None, proc_root: str = "/proc"):
        self._conn = conn
        self.data_dir = data_dir
        self.db_path = db_path
        self._clock = clock or time.time
        self._proc_root = proc_root
        self._lock = threading.RLock()
        self.last_delete_wal_truncated: bool = True

    # -- plumbing ----------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _now(self) -> int:
        return int(self._clock())

    @contextmanager
    def _tx(self):
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except TopicMuted:
                # Raised after deleting a work whose topic is switched off: keep that.
                self._conn.execute("COMMIT")
                raise
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _read(self, sql: str, params=()):
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def _fix_wal_modes(self) -> None:
        for suffix in ("-wal", "-shm"):
            try:
                _check_db_file(self.db_path + suffix, "database file")
            except OSError:
                pass  # vanished between lstat and open

    # -- helpers -----------------------------------------------------------

    def _live_seconds(self, row, now: int) -> int:
        seconds = int(row["active_seconds"] or 0)
        if row["status"] == "active":
            since = _parse_iso(row["updated_at"])
            if since is not None:
                seconds += max(0, now - since)
        return seconds

    def _work_dict(self, row, now: int, matcher: _GroupMatcher | None = None) -> dict:
        keys = set(row.keys())
        work = {key: (row[key] if key in keys else None) for key in _PUBLIC_COLUMNS}
        work["highlights"] = _load_list(row["highlights_json"])
        work["tags"] = _load_list(row["tags_json"])
        work["active_seconds"] = self._live_seconds(row, now)
        work["revision"] = int(row["revision"] or 0) if "revision" in keys else 0
        if matcher is not None:
            work["group"] = matcher.group_of(row)
        return work

    def _row(self, conn, work_id: str):
        return conn.execute("SELECT * FROM works WHERE id = ?", (work_id,)).fetchone()

    def _add_note(self, conn, work_id: str, ts: str, kind: str, text=None) -> None:
        conn.execute("INSERT INTO notes (work_id, ts, kind, text) VALUES (?, ?, ?, ?)",
                     (work_id, ts, kind, text))
        count = conn.execute("SELECT COUNT(*) FROM notes WHERE work_id = ?",
                             (work_id,)).fetchone()[0]
        excess = count - NOTES_PER_WORK
        if excess > 0:
            conn.execute(
                "DELETE FROM notes WHERE id IN (SELECT id FROM notes WHERE work_id = ? "
                "AND kind != 'start' ORDER BY id LIMIT ?)", (work_id, excess))

    def _new_id(self, now: int) -> str:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
        return f"w-{stamp}-{secrets.token_hex(3)}"

    def _insert_work(self, conn, values: dict) -> str:
        columns = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        for _attempt in range(8):
            values["id"] = self._new_id(self._now())
            try:
                conn.execute(f"INSERT INTO works (id, {columns}) VALUES (?, {marks})",
                             (values["id"], *[values[k] for k in values if k != "id"]))
                return values["id"]
            except sqlite3.IntegrityError:
                continue
        raise StoreError("Could not create a new work id; please try again.")

    @staticmethod
    def _delete_works(conn, ids) -> int:
        """Delete works (their notes cascade), overwriting the freed space."""
        if not ids:
            return 0
        conn.execute("PRAGMA secure_delete = ON")
        try:
            deleted = 0
            for work_id in ids:
                deleted += max(conn.execute("DELETE FROM works WHERE id = ?",
                                            (work_id,)).rowcount, 0)
        finally:
            conn.execute("PRAGMA secure_delete = OFF")
        return deleted

    @staticmethod
    def _choices(rows) -> str:
        parts = [f'{r["id"]} "{r["title"]}"' for r in rows[:10]]
        more = f" and {len(rows) - 10} more" if len(rows) > 10 else ""
        return "; ".join(parts) + more

    def _resolve(self, conn, work_id, owner_pid, owner_starttime=None):
        """Row of the work to change; raises StoreError naming the choices.

        With owner_pid (the MCP server: one connection = one server process) only
        that process's works count, also for an explicit work_id, and the errors
        name only its own works: an agent can neither change nor learn about the
        works of another connection.  owner_starttime, when given, must match too
        (a reused pid is another process).  Without owner_pid any work may be
        changed by id."""
        owner_pid = _owner_pid(owner_pid)
        owner_starttime = _owner_starttime(owner_starttime) if owner_pid is not None else None

        def owned(row):
            return row["owner_pid"] == owner_pid and (
                owner_starttime is None or row["owner_starttime"] == owner_starttime)

        if work_id is not None:
            if not isinstance(work_id, str) or not _WORK_ID_RE.match(work_id):
                raise StoreError("Unknown work id.")
            row = self._row(conn, work_id)
            if owner_pid is not None:
                if row is None or not owned(row):
                    # The same words for unknown and foreign ids: nothing to learn.
                    raise StoreError("That work was not started in this connection.")
                return row
            if row is None:
                raise StoreError(f"No work with id {work_id}.")
            return row
        open_rows = conn.execute(
            "SELECT * FROM works WHERE status IN ('active','paused') "
            "ORDER BY started_at DESC LIMIT 200").fetchall()
        if owner_pid is not None:
            mine = [r for r in open_rows if owned(r)]
            if len(mine) == 1:
                return mine[0]
            if len(mine) > 1:
                raise StoreError("This connection has more than one open work; pass work_id, "
                                 "one of: " + self._choices(mine) + ".")
            raise StoreError("This connection has no open work. Start one with work_start first.")
        if len(open_rows) == 1:
            return open_rows[0]
        if not open_rows:
            raise StoreError("There is no open work. Start one with work_start first.")
        raise StoreError("More than one work is open; pass work_id, one of: "
                         + self._choices(open_rows) + ".")

    @staticmethod
    def _require_open(row) -> None:
        if row["status"] == "done":
            raise StoreError(f'Work {row["id"]} "{row["title"]}" is already finished.')

    # -- public API ----------------------------------------------------------

    @_guard
    def start(self, title, *, topic=None, description=None, agent=None, model=None,
              client=None, language=None, tags=None, owner_pid=None,
              owner_starttime=None, repo_name=None, repo_branch=None,
              git_base_sha=None, git_head_sha=None, github_url=None) -> dict:
        clean_topic = sanitize_text(topic, CAPS["topic"]) or DEFAULT_TOPIC
        if topic_key(clean_topic) in muted_topics():
            raise TopicMuted()
        clean_title = sanitize_text(title, CAPS["title"])
        if not clean_title:
            raise StoreError("A title is required: say in plain words what the work is about.")
        values = {
            "title": clean_title,
            "topic": clean_topic,
            "description": sanitize_text(description, CAPS["description"], multiline=True) or None,
            "summary": None,
            "highlights_json": "[]",
            "tags_json": _dump_list(sanitize_list(tags, CAPS["tag"], MAX_TAGS,
                                                  casefold_dedupe=True)[:MAX_TAGS]),
            "status": "active",
            "outcome": None,
            "agent": agent_label(sanitize_text(agent, CAPS["agent"])) or None,
            "model": sanitize_text(model, CAPS["model"]) or None,
            "client": sanitize_text(client, CAPS["client"]) or None,
            "language": sanitize_text(language, CAPS["language"]) or None,
            "active_seconds": 0,
            "owner_pid": _owner_pid(owner_pid),
            "owner_starttime": _owner_starttime(owner_starttime),
            "repo_name": sanitize_text(repo_name, CAPS["repo_name"]) or None,
            "repo_branch": sanitize_text(repo_branch, CAPS["repo_branch"]) or None,
            "git_base_sha": clean_git_sha(git_base_sha),
            "git_head_sha": clean_git_sha(git_head_sha),
            "github_url": clean_repo_url(github_url),
        }
        values["billing"], values["billing_plan"] = billing_for(values["agent"])
        with self._tx() as conn:
            now = self._now()
            values["started_at"] = values["updated_at"] = _iso(now)
            work_id = self._insert_work(conn, values)
            self._add_note(conn, work_id, _iso(now), "start")
            row = self._row(conn, work_id)
        self._fix_wal_modes()
        return self._work_dict(row, now)

    @_guard
    def update(self, work_id=None, *, title=None, topic=None, status=None, note=None,
               add_highlights=None, add_tags=None, input_tokens=None, output_tokens=None,
               cache_read_tokens=None, cache_write_tokens=None, reasoning_tokens=None,
               cost_usd=None, owner_pid=None, owner_starttime=None) -> dict:
        if status is not None and status not in ("active", "paused"):
            raise StoreError('status must be "active" or "paused"; use work_finish to end a work.')
        in_tok = _tokens("input_tokens", input_tokens)
        out_tok = _tokens("output_tokens", output_tokens)
        cr_tok = _tokens("cache_read_tokens", cache_read_tokens)
        cw_tok = _tokens("cache_write_tokens", cache_write_tokens)
        r_tok = _tokens("reasoning_tokens", reasoning_tokens)
        cost = _cost(cost_usd)
        clean_title = sanitize_text(title, CAPS["title"]) if title is not None else ""
        clean_topic = sanitize_text(topic, CAPS["topic"]) if topic is not None else ""
        clean_note = sanitize_text(note, CAPS["note"]) if note is not None else ""
        new_highlights = sanitize_list(add_highlights, CAPS["highlight"], MAX_HIGHLIGHTS)
        new_tags = sanitize_list(add_tags, CAPS["tag"], MAX_TAGS, casefold_dedupe=True)
        muted = muted_topics()
        with self._tx() as conn:
            now = self._now()
            ts = _iso(now)
            row = self._resolve(conn, work_id, owner_pid, owner_starttime)
            self._require_open(row)
            # Switched off (also after the work started): the work and its notes go.
            if topic_key(row["topic"]) in muted or (clean_topic and topic_key(clean_topic) in muted):
                self._delete_works(conn, [row["id"]])
                raise TopicMuted()
            active_seconds = self._live_seconds(row, now)  # fold elapsed active time
            sets = {"updated_at": ts, "active_seconds": active_seconds}
            if clean_title:
                sets["title"] = clean_title
            if clean_topic:
                sets["topic"] = clean_topic
            if new_highlights:
                sets["highlights_json"] = _dump_list(_merge(
                    _load_list(row["highlights_json"]), new_highlights, MAX_HIGHLIGHTS,
                    keep="newest", casefold=False))
            if new_tags:
                sets["tags_json"] = _dump_list(_merge(
                    _load_list(row["tags_json"]), new_tags, MAX_TAGS,
                    keep="oldest", casefold=True))
            collect = token_collection_for(row["client"]) and token_collection_for(row["agent"])
            if collect and in_tok is not None:
                sets["input_tokens"] = in_tok
            if collect and out_tok is not None:
                sets["output_tokens"] = out_tok
            row_keys = set(row.keys())
            if collect and cr_tok is not None and "cache_read_tokens" in row_keys:
                sets["cache_read_tokens"] = cr_tok
            if collect and cw_tok is not None and "cache_write_tokens" in row_keys:
                sets["cache_write_tokens"] = cw_tok
            if collect and r_tok is not None and "reasoning_tokens" in row_keys:
                sets["reasoning_tokens"] = r_tok
            if collect and cost is not None:
                sets["cost_usd"] = cost
            status_note = None
            if status == "paused" and row["status"] == "active":
                sets.update(status="paused", paused_at=ts)
                status_note = "pause"
            elif status == "active" and row["status"] == "paused":
                sets.update(status="active", paused_at=None)
                status_note = "resume"
            assignments = ", ".join(f"{key} = ?" for key in sets)
            conn.execute(f"UPDATE works SET {assignments} WHERE id = ?",
                         (*sets.values(), row["id"]))
            if status_note:
                self._add_note(conn, row["id"], ts, status_note)
            if clean_note:
                self._add_note(conn, row["id"], ts, "note", clean_note)
            row = self._row(conn, row["id"])
        return self._work_dict(row, now)

    @_guard
    def finish(self, work_id=None, *, summary, highlights=None, outcome="done",
               duration_minutes=None, input_tokens=None, output_tokens=None,
               cache_read_tokens=None, cache_write_tokens=None, reasoning_tokens=None,
               cost_usd=None, owner_pid=None, owner_starttime=None, repo_name=None,
               repo_branch=None, git_base_sha=None, git_head_sha=None, github_url=None) -> dict:
        clean_summary = sanitize_text(summary, CAPS["summary"], multiline=True)
        if not clean_summary:
            raise StoreError("A summary is required: one to three plain sentences about "
                             "what was done.")
        outcome = "done" if outcome is None else outcome
        if outcome not in FINISH_OUTCOMES:
            raise StoreError('outcome must be "done", "partial" or "cancelled".')
        override = _duration_seconds(duration_minutes)
        in_tok = _tokens("input_tokens", input_tokens)
        out_tok = _tokens("output_tokens", output_tokens)
        cr_tok = _tokens("cache_read_tokens", cache_read_tokens)
        cw_tok = _tokens("cache_write_tokens", cache_write_tokens)
        r_tok = _tokens("reasoning_tokens", reasoning_tokens)
        cost = _cost(cost_usd)
        new_highlights = (sanitize_list(highlights, CAPS["highlight"], MAX_HIGHLIGHTS)
                          if highlights is not None else None)
        muted = muted_topics()
        with self._tx() as conn:
            now = self._now()
            ts = _iso(now)
            row = self._resolve(conn, work_id, owner_pid, owner_starttime)
            self._require_open(row)
            if topic_key(row["topic"]) in muted:  # switched off after the work started
                self._delete_works(conn, [row["id"]])
                raise TopicMuted()
            sets = {
                "summary": clean_summary,
                "status": "done",
                "outcome": outcome,
                "ended_at": ts,
                "updated_at": ts,
                "paused_at": None,
                "active_seconds": override if override is not None
                else self._live_seconds(row, now),
            }
            if new_highlights:
                sets["highlights_json"] = _dump_list(new_highlights[:MAX_HIGHLIGHTS])
            collect = token_collection_for(row["client"]) and token_collection_for(row["agent"])
            if collect and in_tok is not None:
                sets["input_tokens"] = in_tok
            if collect and out_tok is not None:
                sets["output_tokens"] = out_tok
            row_keys = set(row.keys())
            if collect and cr_tok is not None and "cache_read_tokens" in row_keys:
                sets["cache_read_tokens"] = cr_tok
            if collect and cw_tok is not None and "cache_write_tokens" in row_keys:
                sets["cache_write_tokens"] = cw_tok
            if collect and r_tok is not None and "reasoning_tokens" in row_keys:
                sets["reasoning_tokens"] = r_tok
            if collect and cost is not None:
                sets["cost_usd"] = cost
            if repo_name is not None:
                clean_rn = sanitize_text(repo_name, CAPS["repo_name"])
                if clean_rn:
                    sets["repo_name"] = clean_rn
            if repo_branch is not None:
                clean_rb = sanitize_text(repo_branch, CAPS["repo_branch"])
                if clean_rb:
                    sets["repo_branch"] = clean_rb
            if git_base_sha is not None:
                clean_bs = clean_git_sha(git_base_sha)
                if clean_bs:
                    sets["git_base_sha"] = clean_bs
            if git_head_sha is not None:
                clean_hs = clean_git_sha(git_head_sha)
                if clean_hs:
                    sets["git_head_sha"] = clean_hs
            if github_url is not None:
                clean_gu = clean_repo_url(github_url)
                if clean_gu:
                    sets["github_url"] = clean_gu
            assignments = ", ".join(f"{key} = ?" for key in sets)
            conn.execute(f"UPDATE works SET {assignments} WHERE id = ?",
                         (*sets.values(), row["id"]))
            self._add_note(conn, row["id"], ts, "finish", outcome)
            row = self._row(conn, row["id"])
        return self._work_dict(row, now)

    @_guard
    def log(self, title, summary, *, topic=None, highlights=None, outcome="done", agent=None,
            model=None, client=None, started_at=None, ended_at=None, duration_minutes=5, tags=None,
            input_tokens=None, output_tokens=None, cache_read_tokens=None,
            cache_write_tokens=None, reasoning_tokens=None, cost_usd=None,
            repo_name=None, repo_branch=None, git_base_sha=None,
            git_head_sha=None, github_url=None,
            owner_pid=None, owner_starttime=None) -> dict:
        clean_title = sanitize_text(title, CAPS["title"])
        if not clean_title:
            raise StoreError("A title is required: say in plain words what the work was about.")
        clean_topic = sanitize_text(topic, CAPS["topic"]) or DEFAULT_TOPIC
        if topic_key(clean_topic) in muted_topics():
            raise TopicMuted()
        clean_summary = sanitize_text(summary, CAPS["summary"], multiline=True)
        if not clean_summary:
            raise StoreError("A summary is required: one to three plain sentences about "
                             "what was done.")
        outcome = "done" if outcome is None else outcome
        if outcome not in FINISH_OUTCOMES:
            raise StoreError('outcome must be "done", "partial" or "cancelled".')
        duration = _duration_seconds(5 if duration_minutes is None else duration_minutes)
        now = self._now()
        if ended_at is not None:
            parsed_end = _parse_user_time(ended_at)
            if parsed_end > now + 60:
                raise StoreError("ended_at lies in the future.")
            end_ts = min(parsed_end, now)
            start_ts = end_ts - duration
            effective_duration = duration
        elif started_at is not None:
            start_ts = _parse_user_time(started_at)
            if start_ts > now + 60:
                raise StoreError("started_at lies in the future.")
            start_ts = min(start_ts, now)
            end_ts = min(start_ts + duration, now)
            effective_duration = duration
        else:
            end_ts = now
            start_ts = now - duration
            effective_duration = duration
        clean_agent = agent_label(sanitize_text(agent, CAPS["agent"])) or None
        clean_client = sanitize_text(client, CAPS["client"]) or None
        pid = _owner_pid(owner_pid)
        st = _owner_starttime(owner_starttime) if pid is not None else None
        collect = token_collection_for(clean_client) and token_collection_for(clean_agent)
        values = {
            "title": clean_title,
            "topic": clean_topic,
            "description": None,
            "summary": clean_summary,
            "highlights_json": _dump_list(
                sanitize_list(highlights, CAPS["highlight"], MAX_HIGHLIGHTS)[:MAX_HIGHLIGHTS]),
            "tags_json": _dump_list(
                sanitize_list(tags, CAPS["tag"], MAX_TAGS, casefold_dedupe=True)[:MAX_TAGS]),
            "status": "done",
            "outcome": outcome,
            "agent": clean_agent,
            "model": sanitize_text(model, CAPS["model"]) or None,
            "client": clean_client,
            "language": None,
            "started_at": _iso(start_ts),
            "updated_at": _iso(now),
            "ended_at": _iso(end_ts),
            "active_seconds": effective_duration,
            "paused_at": None,
            "input_tokens": _tokens("input_tokens", input_tokens) if collect else None,
            "output_tokens": _tokens("output_tokens", output_tokens) if collect else None,
            "cache_read_tokens": _tokens("cache_read_tokens", cache_read_tokens) if collect else None,
            "cache_write_tokens": _tokens("cache_write_tokens", cache_write_tokens) if collect else None,
            "reasoning_tokens": _tokens("reasoning_tokens", reasoning_tokens) if collect else None,
            "cost_usd": _cost(cost_usd) if collect else None,
            "owner_pid": pid,
            "owner_starttime": st,
            "repo_name": sanitize_text(repo_name, CAPS["repo_name"]) or None,
            "repo_branch": sanitize_text(repo_branch, CAPS["repo_branch"]) or None,
            "git_base_sha": clean_git_sha(git_base_sha),
            "git_head_sha": clean_git_sha(git_head_sha),
            "github_url": clean_repo_url(github_url),
        }
        values["billing"], values["billing_plan"] = billing_for(values["agent"])
        with self._tx() as conn:
            work_id = self._insert_work(conn, values)
            self._add_note(conn, work_id, _iso(start_ts), "start")
            self._add_note(conn, work_id, _iso(end_ts), "finish", outcome)
            row = self._row(conn, work_id)
        self._fix_wal_modes()
        return self._work_dict(row, now)

    @_guard
    def get(self, work_id) -> dict | None:
        if not isinstance(work_id, str) or not _WORK_ID_RE.match(work_id):
            return None
        _groups, matcher = _cached_topic_groups_and_matcher()
        with self._lock:
            now = self._now()
            row = self._row(self._conn, work_id)
            if row is None:
                return None
            notes = self._conn.execute(
                "SELECT ts, kind, text FROM notes WHERE work_id = ? ORDER BY id LIMIT ?",
                (work_id, NOTES_PER_WORK)).fetchall()
        work = self._work_dict(row, now, matcher)
        work["notes"] = [{"ts": n["ts"], "kind": n["kind"], "text": n["text"]} for n in notes]
        return work

    def _ensure_revision_column(self, conn) -> None:
        have = {row[1] for row in conn.execute("PRAGMA table_info(works)")}
        if "revision" not in have:
            conn.execute("ALTER TABLE works ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
        trig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='works_bump_revision'"
        ).fetchone()
        if trig is None:
            conn.execute(
                """CREATE TRIGGER IF NOT EXISTS works_bump_revision
                   AFTER UPDATE OF title, summary, topic, status, outcome, updated_at ON works
                   WHEN NEW.revision = OLD.revision
                   BEGIN
                       UPDATE works SET revision = COALESCE(OLD.revision, 0) + 1 WHERE id = NEW.id;
                   END"""
            )

    @_guard
    def edit_finished_work(self, work_id, *, title=None, summary=None,
                           expected_updated_at: str | None = None,
                           expected_revision: int | None = None) -> dict:
        """GUI-only edit of a finished work's title and/or summary (never exposed over MCP)."""
        if not isinstance(work_id, str) or not _WORK_ID_RE.match(work_id):
            raise StoreError("Unknown work id.")
        if title is None and summary is None:
            raise StoreError("Nothing to update: provide title or summary.")
        clean_title = None
        if title is not None:
            clean_title = sanitize_text(title, CAPS["title"])
            if not clean_title:
                raise StoreError("A title is required: say in plain words what the work was about.")
        clean_summary = None
        if summary is not None:
            clean_summary = sanitize_text(summary, CAPS["summary"], multiline=True)
            if not clean_summary:
                raise StoreError("A summary is required: one to three plain sentences about "
                                 "what was done.")
        with self._tx() as conn:
            self._ensure_revision_column(conn)
            row = self._row(conn, work_id)
            if row is None:
                raise StoreError(f"No work with id {work_id}.")
            if row["status"] != "done":
                raise StoreError("Only finished entries can be edited.")
            if expected_updated_at is not None and row["updated_at"] != expected_updated_at:
                raise StoreError("This entry changed in the meantime; please reopen it.")
            cur_rev = int(row["revision"] or 0) if "revision" in row.keys() else 0
            if expected_revision is not None and cur_rev != int(expected_revision):
                raise StoreError("This entry changed in the meantime; please reopen it.")
            now = self._now()
            ts = _iso(now)
            next_title = clean_title if clean_title is not None else row["title"]
            next_summary = clean_summary if clean_summary is not None else row["summary"]
            conn.execute(
                "UPDATE works SET title = ?, summary = ?, updated_at = ?, "
                "revision = COALESCE(revision, 0) + 1 WHERE id = ?",
                (next_title, next_summary, ts, work_id),
            )
            updated = self._row(conn, work_id)
        self._fix_wal_modes()
        return self._work_dict(updated, now)

    @_guard
    def delete_finished_work(self, work_id, *, confirm: bool = False,
                             expected_updated_at: str | None = None,
                             expected_revision: int | None = None) -> bool:
        """GUI-only secure delete of one finished work (never exposed over MCP)."""
        if confirm is not True:
            raise StoreError("Deleting an entry needs confirm=True.")
        if not isinstance(work_id, str) or not _WORK_ID_RE.match(work_id):
            return False
        deleted = 0
        with self._lock:
            self._conn.execute("PRAGMA secure_delete = ON")
            try:
                with self._tx() as conn:
                    self._ensure_revision_column(conn)
                    row = self._row(conn, work_id)
                    if row is None:
                        return False
                    if row["status"] != "done":
                        raise StoreError("Only finished entries can be deleted.")
                    if expected_updated_at is not None and row["updated_at"] != expected_updated_at:
                        raise StoreError("This entry changed in the meantime; please reopen it.")
                    cur_rev = int(row["revision"] or 0) if "revision" in row.keys() else 0
                    if expected_revision is not None and cur_rev != int(expected_revision):
                        raise StoreError("This entry changed in the meantime; please reopen it.")
                    deleted = conn.execute("DELETE FROM works WHERE id = ?", (work_id,)).rowcount
            finally:
                self._conn.execute("PRAGMA secure_delete = OFF")
            if deleted > 0:
                wal_truncated = False
                deadline = time.monotonic() + 0.25
                try:
                    self._conn.execute("PRAGMA busy_timeout = 50")
                except sqlite3.OperationalError:
                    pass
                try:
                    for attempt in range(3):
                        try:
                            res = self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                            if res is not None and int(res[0]) == 0:
                                wal_truncated = True
                                break
                        except sqlite3.OperationalError:
                            pass
                        if attempt < 2 and time.monotonic() < deadline:
                            time.sleep(0.02)
                        else:
                            break
                finally:
                    try:
                        self._conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
                    except sqlite3.OperationalError:
                        pass
                self.last_delete_wal_truncated = wal_truncated
            else:
                self.last_delete_wal_truncated = True
        return deleted > 0

    def _window(self, days, topic, agent, now: int, *, allow_all: bool = False, day=None):
        """WHERE parts for list()/report().  allow_all and days None: no cutoff
        (everything kept; the item and group caps still apply)."""
        params = {"now": now}
        day_bounds = _parse_local_day_bounds(day)
        if day_bounds is not None:
            _d, start_iso, end_iso = day_bounds
            cutoff = None
            where = [
                "(started_at < :day_end AND (started_at >= :day_start OR ("
                "CASE WHEN status = 'active' THEN :now_iso "
                "WHEN status = 'paused' THEN COALESCE(paused_at, updated_at, started_at) "
                "ELSE COALESCE(ended_at, updated_at, started_at) END) > :day_start))"
            ]
            params.update(day_start=start_iso, day_end=end_iso, now_iso=_iso(now))
        elif allow_all and days is None:
            cutoff = None
            where = ["1"]
        else:
            days = _clamp_int(days, 1, MAX_DAYS, 7)
            cutoff = now - days * 86400
            where = ["(status IN ('active','paused') OR COALESCE(ended_at, updated_at) >= :cutoff)"]
            params["cutoff"] = _iso(cutoff)
        clean_topic = sanitize_text(topic, CAPS["topic"]) if topic is not None else ""
        if clean_topic:
            where.append("aim_topic_loose(topic) = :topic_loose")
            params.update(topic=clean_topic, topic_loose=topic_loose(clean_topic))
        clean_agent = sanitize_text(agent, CAPS["agent"]) if agent is not None else ""
        if clean_agent:
            where.append("agent = :agent COLLATE NOCASE")
            params["agent"] = clean_agent
        return days, cutoff, where, params

    @staticmethod
    def _clean_group_filter(group) -> str | None:
        if not isinstance(group, str) or not group:
            return None
        return group

    def known_group_ids(self) -> set[str]:
        """Set of valid group ids (current topic groups plus 'uncategorised')."""
        groups_cfg, _matcher = _cached_topic_groups_and_matcher()
        return {g["id"] for g in groups_cfg} | {UNCATEGORISED_ID}

    @staticmethod
    def _apply_query_filter(where: list, params: dict, query, *, include_repo: bool = True) -> None:
        clean_query = sanitize_text(query, CAPS["query"]) if query is not None else ""
        if clean_query:
            escaped = (clean_query.replace("\\", "\\\\").replace("%", "\\%")
                       .replace("_", "\\_"))
            params["q"] = f"%{escaped}%"
            cols = [
                "COALESCE(title,'') LIKE :q ESCAPE '\\'",
                "COALESCE(topic,'') LIKE :q ESCAPE '\\'",
                "COALESCE(summary,'') LIKE :q ESCAPE '\\'",
                "aim_highlights_text(highlights_json) LIKE :q ESCAPE '\\'",
                "COALESCE(agent,'') LIKE :q ESCAPE '\\'",
            ]
            if include_repo:
                cols.append("COALESCE(repo_name,'') LIKE :q ESCAPE '\\'")
            where.append("(" + " OR ".join(cols) + ")")

    @_guard
    def list(self, *, days=7, day=None, topic=None, agent=None, group=None, status="all", query=None,
             limit=20, include_repo: bool = True, before_started_at=None, before_id=None) -> list:
        status_map = {"all": None, "active": ("active",), "paused": ("paused",),
                      "done": ("done",), "completed": ("done",), "open": ("active", "paused")}
        key = "all" if status is None else status
        if not isinstance(key, str) or key not in status_map:
            raise StoreError('status must be "active", "paused", "done" or "all".')
        if before_started_at is not None or before_id is not None:
            if (not isinstance(before_started_at, str) or not before_started_at
                    or not isinstance(before_id, str) or not _WORK_ID_RE.match(before_id)):
                raise StoreError("Invalid pagination cursor.")
        limit = _clamp_int(limit, 1, MAX_LIMIT, 20)
        clean_group = self._clean_group_filter(group)
        _groups, matcher = _cached_topic_groups_and_matcher()
        now = self._now()
        _days, _cutoff, where, params = self._window(days, topic, agent, now, day=day)
        if status_map[key]:
            marks = ", ".join(f":st{i}" for i in range(len(status_map[key])))
            where.append(f"status IN ({marks})")
            params.update({f"st{i}": s for i, s in enumerate(status_map[key])})
        if before_started_at is not None and before_id is not None:
            where.append("(started_at < :c_ts OR (started_at = :c_ts AND id < :c_id))")
            params.update(c_ts=before_started_at, c_id=before_id)
        self._apply_query_filter(where, params, query, include_repo=include_repo)
        if clean_group is None:
            params["limit"] = limit
            sql = ("SELECT * FROM works WHERE " + " AND ".join(where)
                   + " ORDER BY started_at DESC, id DESC LIMIT :limit")
            rows = self._read(sql, params)
            return [self._work_dict(r, now, matcher) for r in rows]

        sql = ("SELECT * FROM works WHERE " + " AND ".join(where)
               + " ORDER BY started_at DESC, id DESC")
        matched = []
        with self._lock:
            cursor = self._conn.execute(sql, params)
            for row in cursor:
                if matcher.group_of(row) == clean_group:
                    matched.append(self._work_dict(row, now, matcher))
                    if len(matched) >= limit:
                        break
        return matched

    @_guard
    def count_works(self, *, days=7, day=None, topic=None, agent=None, group=None,
                    status="all", query=None, include_repo: bool = True) -> int:
        """Count matching works without row limit."""
        status_map = {"all": None, "active": ("active",), "paused": ("paused",),
                      "done": ("done",), "completed": ("done",), "open": ("active", "paused")}
        key = "all" if status is None else status
        if not isinstance(key, str) or key not in status_map:
            raise StoreError('status must be "active", "paused", "done" or "all".')
        clean_group = self._clean_group_filter(group)
        _groups, matcher = _cached_topic_groups_and_matcher()
        now = self._now()
        _days, _cutoff, where, params = self._window(days, topic, agent, now, day=day)
        if status_map[key]:
            marks = ", ".join(f":st{i}" for i in range(len(status_map[key])))
            where.append(f"status IN ({marks})")
            params.update({f"st{i}": s for i, s in enumerate(status_map[key])})
        self._apply_query_filter(where, params, query, include_repo=include_repo)
        if clean_group is None:
            sql = "SELECT COUNT(*) AS c FROM works WHERE " + " AND ".join(where)
            row = self._read(sql, params)[0]
            return int(row["c"] or 0)
        sql = "SELECT topic, title, agent FROM works WHERE " + " AND ".join(where)
        count = 0
        with self._lock:
            for row in self._conn.execute(sql, params):
                if matcher.group_of(row) == clean_group:
                    count += 1
        return count

    @_guard
    def agent_activity_summary(self) -> dict[str, dict]:
        """Aggregated non-manual data-reception summary per canonical agent ID."""
        agg_rows = self._read(
            "SELECT COALESCE(agent, client, '') AS sample_name, "
            "MAX(COALESCE(updated_at, ended_at, started_at)) AS last_at, "
            "COUNT(*) AS works, "
            "MAX(CASE WHEN status IN ('active','paused') THEN 1 ELSE 0 END) AS has_open "
            "FROM works "
            "WHERE COALESCE(client, '') != ? AND TRIM(COALESCE(agent, client, '')) != '' "
            "GROUP BY LOWER(COALESCE(agent, client, ''))",
            (MANUAL_ENTRY_CLIENT,),
        )
        latest_title: dict[str, str] = {}
        last_receiving: dict[str, str] = {}
        alive_cache: dict[tuple, bool] = {}
        cutoff = _iso(self._now() - RECEIVING_WINDOW_SECONDS - 60)
        recent_rows = self._read(
            "SELECT COALESCE(agent, client, '') AS sample_name, title "
            "FROM works "
            "WHERE COALESCE(client, '') != ? AND TRIM(COALESCE(agent, client, '')) != '' "
            "ORDER BY COALESCE(updated_at, ended_at, started_at) DESC, id DESC LIMIT 60",
            (MANUAL_ENTRY_CLIENT,),
        )
        for row in recent_rows:
            sample = str(row["sample_name"] or "")
            k = agent_key(sample) or _normalize_agent_slug(sample)
            if k and k not in latest_title:
                latest_title[k] = str(row["title"] or "")
        receiving_rows = self._read(
            "SELECT COALESCE(agent, client, '') AS sample_name, "
            "COALESCE(updated_at, ended_at, started_at) AS ref_at, "
            "owner_pid, owner_starttime FROM works "
            "WHERE COALESCE(client, '') != ? AND TRIM(COALESCE(agent, client, '')) != '' "
            "AND COALESCE(updated_at, ended_at, started_at) >= ? "
            "ORDER BY COALESCE(updated_at, ended_at, started_at) DESC, id DESC LIMIT 200",
            (MANUAL_ENTRY_CLIENT, cutoff),
        )
        for row in receiving_rows:
            sample = str(row["sample_name"] or "")
            k = agent_key(sample) or _normalize_agent_slug(sample)
            if k and k not in last_receiving and self._row_owner_alive(row, alive_cache):
                ref_at = str(row["ref_at"] or "")
                if ref_at:
                    last_receiving[k] = ref_at
        merged: dict[str, dict] = {}
        for row in agg_rows:
            sample = str(row["sample_name"] or "")
            k = agent_key(sample) or _normalize_agent_slug(sample)
            if not k:
                continue
            last_at = str(row["last_at"] or "")
            last_recv = last_receiving.get(k)
            works_n = int(row["works"] or 0)
            has_open = bool(row["has_open"])
            prev = merged.get(k)
            if prev is None:
                merged[k] = {
                    "last_at": last_at,
                    "last_receiving_at": last_recv,
                    "last_title": latest_title.get(k, ""),
                    "works": works_n,
                    "has_open": has_open,
                }
            else:
                if last_at >= prev["last_at"]:
                    prev["last_at"] = last_at
                if last_recv and (not prev["last_receiving_at"] or last_recv >= prev["last_receiving_at"]):
                    prev["last_receiving_at"] = last_recv
                prev["last_title"] = latest_title.get(k, prev["last_title"])
                prev["works"] += works_n
                prev["has_open"] = prev["has_open"] or has_open
        return merged

    @_guard
    def export_works(self, *, days=30, day=None, topic=None, agent=None, group=None, query=None,
                     limit=EXPORT_LIMIT, include_repo: bool = True) -> list:
        """All works matching the filters in oldest-first order (started_at, id ASC),
        capped at EXPORT_LIMIT (50,000), for CSV export (§8.12)."""
        limit = _clamp_int(limit, 1, EXPORT_LIMIT, EXPORT_LIMIT)
        clean_group = self._clean_group_filter(group)
        _groups, matcher = _cached_topic_groups_and_matcher()
        now = self._now()
        _days, _cutoff, where, params = self._window(days, topic, agent, now, allow_all=True, day=day)
        self._apply_query_filter(where, params, query, include_repo=include_repo)
        if clean_group is None:
            params["limit"] = limit
            sql = ("SELECT * FROM works WHERE " + " AND ".join(where)
                   + " ORDER BY started_at ASC, id ASC LIMIT :limit")
            rows = self._read(sql, params)
            return [self._work_dict(r, now, matcher) for r in rows]

        sql = ("SELECT * FROM works WHERE " + " AND ".join(where)
               + " ORDER BY started_at ASC, id ASC")
        matched = []
        with self._lock:
            cursor = self._conn.execute(sql, params)
            for row in cursor:
                if matcher.group_of(row) == clean_group:
                    matched.append(self._work_dict(row, now, matcher))
                    if len(matched) >= limit:
                        break
        return matched

    @_guard
    def active(self) -> list:
        now = self._now()
        _groups, matcher = _cached_topic_groups_and_matcher()
        rows = self._read("SELECT * FROM works WHERE status IN ('active','paused') "
                          "ORDER BY started_at DESC LIMIT ?", (ACTIVE_LIMIT,))
        return [self._work_dict(r, now, matcher) for r in rows]

    @_guard
    def report(self, *, days=7, day=None, group_by="day", topic=None, agent=None, group=None) -> dict:
        """days None = no cutoff (everything kept); otherwise 1..365."""
        group_by = "day" if group_by is None else group_by
        if group_by not in GROUP_BY:
            raise StoreError('group_by must be "day", "topic", "agent" or "group".')
        clean_group = self._clean_group_filter(group)
        groups_cfg, matcher = _cached_topic_groups_and_matcher()
        group_meta = {g["id"]: group_display(g, idx) for idx, g in enumerate(groups_cfg)}
        group_meta[UNCATEGORISED_ID] = group_display({"id": UNCATEGORISED_ID})
        group_order = {g["id"]: idx for idx, g in enumerate(groups_cfg)}
        group_order[UNCATEGORISED_ID] = len(groups_cfg)

        now = self._now()
        days, cutoff, where, params = self._window(days, topic, agent, now, allow_all=True, day=day)
        live = ("(CASE WHEN status = 'active' THEN active_seconds + MAX(0, :now - "
                "COALESCE(CAST(strftime('%s', updated_at) AS INTEGER), :now)) "
                "ELSE active_seconds END)")
        cond = " AND ".join(where)
        sql = (f"SELECT *, {live} AS live_secs, "
               f"COALESCE(date(started_at, 'localtime'), '?') AS local_day, "
               f"rowid AS _rowid FROM works WHERE {cond} "
               f"ORDER BY started_at DESC, id DESC")
        rows = self._read(sql, params)

        def money(value):
            return None if value is None else round(float(value), 6)

        def empty_acc():
            return {
                "works": 0, "secs": 0, "itok": None, "otok": None,
                "crtok": None, "cwtok": None, "rtok": None, "tok_works": 0, "cost": None,
            }

        def add_acc(acc, secs, itok, otok, cost, crtok=None, cwtok=None, rtok=None):
            acc["works"] += 1
            acc["secs"] += secs
            if itok is not None:
                acc["itok"] = (acc["itok"] or 0) + int(itok)
            if otok is not None:
                acc["otok"] = (acc["otok"] or 0) + int(otok)
            if crtok is not None:
                acc["crtok"] = (acc["crtok"] or 0) + int(crtok)
            if cwtok is not None:
                acc["cwtok"] = (acc["cwtok"] or 0) + int(cwtok)
            if rtok is not None:
                acc["rtok"] = (acc["rtok"] or 0) + int(rtok)
            if any(v is not None for v in (itok, otok, crtok, cwtok, rtok)):
                acc["tok_works"] += 1
            if cost is not None:
                acc["cost"] = (acc["cost"] or 0.0) + float(cost)

        def acc_numbers(acc):
            return {
                "works": acc["works"],
                "active_seconds": acc["secs"],
                "input_tokens": acc["itok"],
                "output_tokens": acc["otok"],
                "cache_read_tokens": acc["crtok"],
                "cache_write_tokens": acc["cwtok"],
                "reasoning_tokens": acc["rtok"],
                "works_with_tokens": acc["tok_works"],
                "cost_usd": money(acc["cost"]),
            }

        totals_acc = empty_acc()
        billing_map = {}
        buckets = {}
        # Extra state for topic (latest spelling + latest work's group per §8.11) and group (top topics).
        topic_latest = {}
        group_topics = {}
        items_out = []
        matched_count = 0

        for r in rows:
            gid = matcher.group_of(r)
            if clean_group is not None and gid != clean_group:
                continue
            matched_count += 1
            rkeys = set(r.keys())
            secs = max(0, int(r["live_secs"] or 0))
            itok = r["input_tokens"]
            otok = r["output_tokens"]
            crtok = r["cache_read_tokens"] if "cache_read_tokens" in rkeys else None
            cwtok = r["cache_write_tokens"] if "cache_write_tokens" in rkeys else None
            rtok = r["reasoning_tokens"] if "reasoning_tokens" in rkeys else None
            cost = r["cost_usd"]
            add_acc(totals_acc, secs, itok, otok, cost, crtok, cwtok, rtok)

            b_key = r["billing"] if r["billing"] is not None else "unset"
            b_plan = (r["billing_plan"] or None) if b_key == "subscription" else None
            b_acc = billing_map.setdefault((b_key, b_plan), empty_acc())
            add_acc(b_acc, secs, itok, otok, cost, crtok, cwtok, rtok)

            raw_topic = r["topic"] if r["topic"] else DEFAULT_TOPIC
            tkey = topic_key(r["topic"])
            recency = (r["started_at"] or "", int(r["_rowid"] or 0))

            if group_by == "day":
                k = r["local_day"] or "?"
                add_acc(buckets.setdefault(k, empty_acc()), secs, itok, otok, cost, crtok, cwtok, rtok)
            elif group_by == "agent":
                k = r["agent"] if r["agent"] else "unknown"
                add_acc(buckets.setdefault(k, empty_acc()), secs, itok, otok, cost, crtok, cwtok, rtok)
            elif group_by == "topic":
                add_acc(buckets.setdefault(tkey, empty_acc()), secs, itok, otok, cost, crtok, cwtok, rtok)
                prev_rec = topic_latest.get(tkey)
                if prev_rec is None or recency > prev_rec[0]:
                    topic_latest[tkey] = (recency, raw_topic, gid)
            else:  # group
                add_acc(buckets.setdefault(gid, empty_acc()), secs, itok, otok, cost, crtok, cwtok, rtok)
                tmap = group_topics.setdefault(gid, {})
                tentry = tmap.get(tkey)
                if tentry is None:
                    tentry = {"recency": recency, "topic": raw_topic, "works": 0, "secs": 0, "cost": None}
                    tmap[tkey] = tentry
                elif recency > tentry["recency"]:
                    tentry["recency"] = recency
                    tentry["topic"] = raw_topic
                tentry["works"] += 1
                tentry["secs"] += secs
                if cost is not None:
                    tentry["cost"] = (tentry["cost"] or 0.0) + float(cost)

            if len(items_out) < REPORT_ITEMS:
                items_out.append({
                    "id": r["id"], "title": r["title"], "topic": r["topic"], "agent": r["agent"],
                    "model": r["model"], "group": gid,
                    "status": r["status"], "outcome": r["outcome"], "started_at": r["started_at"],
                    "ended_at": r["ended_at"], "active_seconds": secs,
                    "input_tokens": itok, "output_tokens": otok, "cost_usd": money(cost),
                    "summary": r["summary"], "highlights": _load_list(r["highlights_json"]),
                    "billing": r["billing"], "billing_plan": r["billing_plan"],
                })

        total_secs = totals_acc["secs"]
        total_works = totals_acc["works"]

        if group_by == "day":
            groups_out = [{"key": k, **acc_numbers(buckets[k])}
                          for k in sorted(buckets.keys(), reverse=True)[:REPORT_GROUPS]]
        elif group_by == "agent":
            ordered = sorted(buckets.items(), key=lambda kv: (-kv[1]["secs"], kv[0]))[:REPORT_GROUPS]
            groups_out = [{"key": k, **acc_numbers(acc)} for k, acc in ordered]
        elif group_by == "topic":
            rows_topic = []
            for tkey, acc in buckets.items():
                _rec, disp, latest_gid = topic_latest[tkey]
                ginfo = group_meta.get(latest_gid, group_meta[UNCATEGORISED_ID])
                rows_topic.append({
                    "key": disp,
                    "topic_key": tkey,
                    "group": latest_gid,
                    "color": ginfo["color"],
                    **acc_numbers(acc),
                })
            rows_topic.sort(key=lambda item: (-item["active_seconds"], item["key"]))
            groups_out = rows_topic[:REPORT_GROUPS]
        else:  # group (§8.11)
            ordered = sorted(
                buckets.items(),
                key=lambda kv: (-kv[1]["secs"], group_order.get(kv[0], 999)),
            )[:REPORT_GROUPS]
            groups_out = []
            for gid, acc in ordered:
                meta = group_meta.get(gid, group_display({"id": gid}))
                secs = acc["secs"]
                works_n = acc["works"]
                if total_secs > 0:
                    share = round(max(0.0, min(1.0, secs / total_secs)), 4)
                elif total_works > 0:
                    share = round(max(0.0, min(1.0, works_n / total_works)), 4)
                else:
                    share = 0.0
                tokens_total = (acc["itok"] or 0) + (acc["otok"] or 0)
                tmap = group_topics.get(gid) or {}
                top_topics = sorted(
                    tmap.items(),
                    key=lambda kv: (-kv[1]["secs"], kv[0]),
                )[:10]
                groups_out.append({
                    "id": gid,
                    "key": gid,
                    "name": meta["name"],
                    "color": meta["color"],
                    "icon": meta["icon"],
                    "works": works_n,
                    "seconds": secs,
                    "active_seconds": secs,
                    "tokens": tokens_total,
                    "input_tokens": acc["itok"],
                    "output_tokens": acc["otok"],
                    "cost_usd": money(acc["cost"]),
                    "share": share,
                    "topics": [
                        {
                            "topic": info["topic"],
                            "topic_key": tkey,
                            "works": info["works"],
                            "seconds": info["secs"],
                            "cost_usd": money(info["cost"]),
                        }
                        for tkey, info in top_topics
                    ],
                })

        billing_sorted = sorted(
            billing_map.items(),
            key=lambda kv: (-kv[1]["secs"], kv[0][0], "" if kv[0][1] is None else kv[0][1]),
        )[:REPORT_GROUPS]
        by_billing = [
            {
                "key": b_key,
                "plan": b_plan,
                "works": acc["works"],
                "active_seconds": acc["secs"],
                "cost_usd": money(acc["cost"]),
            }
            for (b_key, b_plan), acc in billing_sorted
        ]

        return {
            "period": {"from": _iso(cutoff) if cutoff is not None else None, "to": _iso(now),
                       "days": days},
            "group_by": group_by,
            "filters": {"topic": params.get("topic"), "agent": params.get("agent"),
                        "group": clean_group},
            "totals": acc_numbers(totals_acc),
            "groups": groups_out,
            # Per payment type ("unset" = no type was set for the agent at the time)
            # and, for subscriptions, per plan (None = no plan named).
            "by_billing": by_billing,
            "items": items_out,
            "items_truncated": matched_count > REPORT_ITEMS,
        }

    @_guard
    def stats_data(self, *, period: str = "7d", group: str | None = None) -> dict:
        """Compute all stats series (totals, by_agent, by_topic, by_group, by_billing,
        daily, group_weekly, group_agent, group_trend) in a single SQL query and one pass (§8.16)."""
        if period == "7d":
            days, daily_days, fetch_days = 7, 7, 14
        elif period == "30d":
            days, daily_days, fetch_days = 30, 30, 60
        elif period == "all":
            days, daily_days, fetch_days = None, 30, None
        else:
            raise StoreError('period must be "7d", "30d", or "all".')

        clean_group = self._clean_group_filter(group)
        groups_cfg, matcher = _cached_topic_groups_and_matcher()
        group_meta = {g["id"]: group_display(g, idx) for idx, g in enumerate(groups_cfg)}
        group_meta[UNCATEGORISED_ID] = group_display({"id": UNCATEGORISED_ID})
        group_order = {g["id"]: idx for idx, g in enumerate(groups_cfg)}
        group_order[UNCATEGORISED_ID] = len(groups_cfg)

        now = self._now()
        cutoff_iso = _iso(now - days * 86400) if days is not None else None
        trend_days = days if days is not None else 30
        trend_cutoff_iso = _iso(now - trend_days * 86400)
        trend_prev_cutoff_iso = _iso(now - trend_days * 2 * 86400)
        daily_cutoff_iso = _iso(now - daily_days * 86400)
        today_date = _dt.datetime.fromtimestamp(int(now), tz=_dt.timezone.utc).astimezone().date()
        calendar_days = [
            (today_date - _dt.timedelta(days=off)).isoformat()
            for off in range(daily_days - 1, -1, -1)
        ]
        day_set = set(calendar_days)

        _fdays, _fcutoff, where, params = self._window(fetch_days, None, None, now, allow_all=True)
        live = ("(CASE WHEN status = 'active' THEN active_seconds + MAX(0, :now - "
                "COALESCE(CAST(strftime('%s', updated_at) AS INTEGER), :now)) "
                "ELSE active_seconds END)")
        cond = " AND ".join(where)
        sql = (
            f"SELECT *, {live} AS live_secs, "
            f"COALESCE(date(started_at, 'localtime'), '?') AS local_day, "
            f"rowid AS _rowid FROM works WHERE {cond} "
            f"ORDER BY started_at DESC, id DESC"
        )
        rows = self._read(sql, params)

        def money(value):
            return None if value is None else round(float(value), 6)

        def share_of(secs: int, works_n: int, total_s: int, total_w: int) -> float:
            if total_s > 0:
                raw = secs / total_s
            elif total_w > 0:
                raw = works_n / total_w
            else:
                raw = 0.0
            return round(max(0.0, min(1.0, raw)), 4)

        def empty_acc():
            return {
                "works": 0, "secs": 0, "itok": None, "otok": None,
                "crtok": None, "cwtok": None, "rtok": None, "tok_works": 0, "cost": None,
            }

        def add_acc(acc, secs, itok, otok, cost, crtok=None, cwtok=None, rtok=None):
            acc["works"] += 1
            acc["secs"] += secs
            if itok is not None:
                acc["itok"] = (acc["itok"] or 0) + int(itok)
            if otok is not None:
                acc["otok"] = (acc["otok"] or 0) + int(otok)
            if crtok is not None:
                acc["crtok"] = (acc["crtok"] or 0) + int(crtok)
            if cwtok is not None:
                acc["cwtok"] = (acc["cwtok"] or 0) + int(cwtok)
            if rtok is not None:
                acc["rtok"] = (acc["rtok"] or 0) + int(rtok)
            if any(v is not None for v in (itok, otok, crtok, cwtok, rtok)):
                acc["tok_works"] += 1
            if cost is not None:
                acc["cost"] = (acc["cost"] or 0.0) + float(cost)

        totals_acc = empty_acc()
        agent_buckets: dict[str, dict] = {}
        topic_buckets: dict[str, dict] = {}
        topic_latest: dict[str, tuple] = {}
        group_buckets: dict[str, dict] = {}
        group_topics: dict[str, dict] = {}
        billing_map: dict[tuple, dict] = {}
        day_totals: dict[str, int] = {d: 0 for d in calendar_days}
        per_day_agent: dict[str, dict[str, int]] = {d: {} for d in calendar_days}
        per_day_group: dict[str, dict[str, int]] = {d: {} for d in calendar_days}
        day_tokens: dict[str, int] = {d: 0 for d in calendar_days}
        per_day_tokens_agent: dict[str, dict[str, int]] = {d: {} for d in calendar_days}
        per_day_tokens_group: dict[str, dict[str, int]] = {d: {} for d in calendar_days}
        day_cost: dict[str, float] = {d: 0.0 for d in calendar_days}
        per_day_cost_agent: dict[str, dict[str, float]] = {d: {} for d in calendar_days}
        per_day_cost_group: dict[str, dict[str, float]] = {d: {} for d in calendar_days}
        per_week: dict[str, dict[str, int]] = {}
        ga_cells: dict[tuple[str, str], dict] = {}
        trend_curr_secs: dict[str, int] = {}
        trend_prev_secs: dict[str, int] = {}

        for r in rows:
            gid = matcher.group_of(r)
            if clean_group is not None and gid != clean_group:
                continue
            rkeys = set(r.keys())
            secs = max(0, int(r["live_secs"] or 0))
            is_open = r["status"] in ("active", "paused")
            ref_iso = r["ended_at"] or r["updated_at"] or ""
            in_current = (cutoff_iso is None) or is_open or (ref_iso >= cutoff_iso)
            in_trend_curr = is_open or (ref_iso >= trend_cutoff_iso)
            in_trend_prev = (not is_open) and (trend_prev_cutoff_iso <= ref_iso < trend_cutoff_iso)
            in_daily = is_open or (ref_iso >= daily_cutoff_iso)

            agent_name = r["agent"] if r["agent"] else "unknown"
            local_day = r["local_day"] or "?"
            itok = r["input_tokens"]
            otok = r["output_tokens"]
            crtok = r["cache_read_tokens"] if "cache_read_tokens" in rkeys else None
            cwtok = r["cache_write_tokens"] if "cache_write_tokens" in rkeys else None
            rtok = r["reasoning_tokens"] if "reasoning_tokens" in rkeys else None
            cost = r["cost_usd"]

            if in_daily and local_day in day_set:
                day_totals[local_day] += secs
                if secs > 0:
                    da = per_day_agent[local_day]
                    da[agent_name] = da.get(agent_name, 0) + secs
                    dg = per_day_group[local_day]
                    dg[gid] = dg.get(gid, 0) + secs
                tok = (int(itok) if itok is not None else 0) + (int(otok) if otok is not None else 0)
                if tok > 0:
                    day_tokens[local_day] += tok
                    per_day_tokens_agent[local_day][agent_name] = (
                        per_day_tokens_agent[local_day].get(agent_name, 0) + tok
                    )
                    per_day_tokens_group[local_day][gid] = (
                        per_day_tokens_group[local_day].get(gid, 0) + tok
                    )
                if cost is not None and float(cost) > 0:
                    fcost = float(cost)
                    day_cost[local_day] += fcost
                    per_day_cost_agent[local_day][agent_name] = (
                        per_day_cost_agent[local_day].get(agent_name, 0.0) + fcost
                    )
                    per_day_cost_group[local_day][gid] = (
                        per_day_cost_group[local_day].get(gid, 0.0) + fcost
                    )

            if in_trend_curr:
                trend_curr_secs[gid] = trend_curr_secs.get(gid, 0) + secs
            if in_trend_prev:
                trend_prev_secs[gid] = trend_prev_secs.get(gid, 0) + secs

            if not in_current:
                continue

            add_acc(totals_acc, secs, itok, otok, cost, crtok, cwtok, rtok)
            add_acc(agent_buckets.setdefault(agent_name, empty_acc()), secs, itok, otok, cost, crtok, cwtok, rtok)

            b_key = r["billing"] if r["billing"] is not None else "unset"
            b_plan = (r["billing_plan"] or None) if b_key == "subscription" else None
            add_acc(billing_map.setdefault((b_key, b_plan), empty_acc()), secs, itok, otok, cost, crtok, cwtok, rtok)

            raw_topic = r["topic"] if r["topic"] else DEFAULT_TOPIC
            tkey = topic_key(r["topic"])
            recency = (r["started_at"] or "", int(r["_rowid"] or 0))

            add_acc(topic_buckets.setdefault(tkey, empty_acc()), secs, itok, otok, cost, crtok, cwtok, rtok)
            prev_rec = topic_latest.get(tkey)
            if prev_rec is None or recency > prev_rec[0]:
                topic_latest[tkey] = (recency, raw_topic, gid)

            add_acc(group_buckets.setdefault(gid, empty_acc()), secs, itok, otok, cost, crtok, cwtok, rtok)
            tmap = group_topics.setdefault(gid, {})
            tentry = tmap.get(tkey)
            if tentry is None:
                tentry = {"recency": recency, "topic": raw_topic, "works": 0, "secs": 0, "cost": None}
                tmap[tkey] = tentry
            elif recency > tentry["recency"]:
                tentry["recency"] = recency
                tentry["topic"] = raw_topic
            tentry["works"] += 1
            tentry["secs"] += secs
            if cost is not None:
                tentry["cost"] = (tentry["cost"] or 0.0) + float(cost)

            if len(local_day) == 10:
                try:
                    iso = _dt.date.fromisoformat(local_day).isocalendar()
                    week = f"{iso.year}-W{iso.week:02d}"
                    wb = per_week.setdefault(week, {})
                    wb[gid] = wb.get(gid, 0) + secs
                except ValueError:
                    pass

            cell = ga_cells.setdefault((gid, agent_name), {"works": 0, "seconds": 0, "cost": None})
            cell["works"] += 1
            cell["seconds"] += secs
            if cost is not None:
                cell["cost"] = round((cell["cost"] or 0.0) + float(cost), 6)

        total_secs = totals_acc["secs"]
        total_works = totals_acc["works"]
        totals = {
            "works": total_works,
            "active_seconds": total_secs,
            "input_tokens": totals_acc["itok"],
            "output_tokens": totals_acc["otok"],
            "cache_read_tokens": totals_acc["crtok"],
            "cache_write_tokens": totals_acc["cwtok"],
            "reasoning_tokens": totals_acc["rtok"],
            "works_with_tokens": totals_acc["tok_works"],
            "cost_usd": money(totals_acc["cost"]),
        }

        by_agent = [
            {
                "key": k,
                "works": acc["works"],
                "active_seconds": acc["secs"],
                "share": share_of(acc["secs"], acc["works"], total_secs, total_works),
            }
            for k, acc in sorted(agent_buckets.items(), key=lambda kv: (-kv[1]["secs"], kv[0]))[:REPORT_GROUPS]
        ]

        rows_topic = []
        for tkey, acc in topic_buckets.items():
            _rec, disp, latest_gid = topic_latest[tkey]
            ginfo = group_meta.get(latest_gid, group_meta[UNCATEGORISED_ID])
            rows_topic.append({
                "key": disp,
                "topic_key": tkey,
                "group": latest_gid,
                "color": ginfo["color"],
                "works": acc["works"],
                "active_seconds": acc["secs"],
                "input_tokens": acc["itok"],
                "output_tokens": acc["otok"],
                "share": share_of(acc["secs"], acc["works"], total_secs, total_works),
            })
        rows_topic.sort(key=lambda item: (-item["active_seconds"], item["key"]))
        by_topic = rows_topic[:REPORT_GROUPS]

        by_group = []
        for gid, acc in sorted(group_buckets.items(),
                               key=lambda kv: (-kv[1]["secs"], group_order.get(kv[0], 999)))[:REPORT_GROUPS]:
            meta = group_meta.get(gid, group_display({"id": gid}))
            secs = acc["secs"]
            works_n = acc["works"]
            tmap = group_topics.get(gid) or {}
            top_topics = sorted(tmap.items(), key=lambda kv: (-kv[1]["secs"], kv[0]))[:10]
            by_group.append({
                "id": gid,
                "key": gid,
                "name": meta["name"],
                "color": meta["color"],
                "icon": meta["icon"],
                "works": works_n,
                "seconds": secs,
                "active_seconds": secs,
                "tokens": (acc["itok"] or 0) + (acc["otok"] or 0),
                "cost_usd": money(acc["cost"]),
                "share": share_of(secs, works_n, total_secs, total_works),
                "topics": [
                    {
                        "topic": info["topic"],
                        "topic_key": tkey,
                        "works": info["works"],
                        "seconds": info["secs"],
                        "cost_usd": money(info["cost"]),
                    }
                    for tkey, info in top_topics
                ],
            })

        by_billing = [
            {
                "key": str(b_key)[:20],
                "plan": str(b_plan)[:80] if (b_key == "subscription" and b_plan) else None,
                "works": acc["works"],
                "active_seconds": acc["secs"],
                "cost_usd": money(acc["cost"]),
            }
            for (b_key, b_plan), acc in sorted(
                billing_map.items(),
                key=lambda kv: (-kv[1]["secs"], kv[0][0], "" if kv[0][1] is None else kv[0][1]),
            )[:20]
        ]

        daily = [
            {
                "day": d,
                "active_seconds": int(day_totals[d]),
                "by_agent": {
                    k: int(v)
                    for k, v in sorted(per_day_agent[d].items(), key=lambda kv: (-kv[1], kv[0]))
                    if v > 0
                },
                "by_group": {
                    k: int(v)
                    for k, v in sorted(per_day_group[d].items(), key=lambda kv: (-kv[1], kv[0]))
                    if v > 0
                },
                "tokens": int(day_tokens[d]),
                "tokens_by_agent": {
                    k: int(v)
                    for k, v in sorted(per_day_tokens_agent[d].items(), key=lambda kv: (-kv[1], kv[0]))
                    if v > 0
                },
                "tokens_by_group": {
                    k: int(v)
                    for k, v in sorted(per_day_tokens_group[d].items(), key=lambda kv: (-kv[1], kv[0]))
                    if v > 0
                },
                "cost_usd": round(day_cost[d], 6),
                "cost_by_agent": {
                    k: round(v, 6)
                    for k, v in sorted(per_day_cost_agent[d].items(), key=lambda kv: (-kv[1], kv[0]))
                    if v > 0
                },
                "cost_by_group": {
                    k: round(v, 6)
                    for k, v in sorted(per_day_cost_group[d].items(), key=lambda kv: (-kv[1], kv[0]))
                    if v > 0
                },
            }
            for d in calendar_days
        ]

        group_weekly = []
        for week in sorted(per_week.keys()):
            gmap = {
                k: int(v)
                for k, v in sorted(per_week[week].items(), key=lambda kv: (-kv[1], kv[0]))
                if v > 0
            }
            total_w = sum(gmap.values())
            if total_w > 0 or gmap:
                group_weekly.append({
                    "week": week,
                    "active_seconds": int(total_w),
                    "by_group": gmap,
                })

        group_totals = {gid: acc["secs"] for gid, acc in group_buckets.items()}
        group_agent = []
        for (gid, agent_name), cell in sorted(
            ga_cells.items(),
            key=lambda kv: (
                -group_totals.get(kv[0][0], 0),
                group_order.get(kv[0][0], 999),
                -kv[1]["seconds"],
                kv[0][1],
            ),
        ):
            meta = group_meta.get(gid, group_display({"id": gid}))
            group_agent.append({
                "group": gid,
                "group_name": meta["name"],
                "color": meta["color"],
                "agent": agent_name,
                "works": cell["works"],
                "seconds": cell["seconds"],
                "cost_usd": cell["cost"],
            })

        group_trend = []
        for gid in set(trend_curr_secs) | set(trend_prev_secs):
            curr = trend_curr_secs.get(gid, 0)
            prev = trend_prev_secs.get(gid, 0)
            if curr == 0 and prev == 0:
                continue
            meta = group_meta.get(gid, group_display({"id": gid}))
            group_trend.append({
                "id": gid,
                "name": meta["name"],
                "color": meta["color"],
                "icon": meta["icon"],
                "current_seconds": curr,
                "previous_seconds": prev,
                "delta_seconds": curr - prev,
            })
        group_trend.sort(
            key=lambda r: (-max(r["current_seconds"], r["previous_seconds"]),
                           -abs(r["delta_seconds"]), r["id"])
        )

        return {
            "period": period,
            "group": clean_group,
            "totals": totals,
            "by_agent": by_agent,
            "by_topic": by_topic,
            "by_group": by_group,
            "by_billing": by_billing,
            "daily": daily,
            "group_weekly": group_weekly,
            "group_agent": group_agent,
            "group_trend": group_trend,
        }

    def report_markdown(self, report: dict, language: str = "en") -> str:
        """Plain readable Markdown for a report() result (English in v1)."""
        report = report if isinstance(report, dict) else {}
        period = report.get("period") if isinstance(report.get("period"), dict) else {}
        totals = report.get("totals") if isinstance(report.get("totals"), dict) else {}
        group_by = report.get("group_by") if report.get("group_by") in GROUP_BY else "day"
        lines = ["# AI work report", ""]
        end = _md(str(period.get("to", ""))[:10])
        if period.get("days") is None and "days" in period:
            lines.append(f"Period: everything kept, up to {end}")
        else:
            start = _md(str(period.get("from", ""))[:10])
            lines.append(f"Period: {start} to {end} "
                         f"({_clamp_int(period.get('days'), 0, 36500, 0)} days)")
        lines.append("")
        lines.append(f"- Works: {_clamp_int(totals.get('works'), 0, 10**9, 0)}")
        lines.append(f"- Active time: {_fmt_seconds(_clamp_int(totals.get('active_seconds'), 0, 10**12, 0))}")
        itok, otok = totals.get("input_tokens"), totals.get("output_tokens")
        if itok is not None or otok is not None:
            lines.append(f"- Tokens: {_clamp_int(itok, 0, 10**15, 0):,} in, "
                         f"{_clamp_int(otok, 0, 10**15, 0):,} out")
        cost = totals.get("cost_usd")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool) and math.isfinite(cost):
            lines.append(f"- Cost: ${cost:,.2f}")
        groups = report.get("groups") if isinstance(report.get("groups"), list) else []
        if groups:
            title = {"day": "By day", "topic": "By topic", "agent": "By agent", "group": "By group"}[group_by]
            column = {"day": "Day", "topic": "Topic", "agent": "Agent", "group": "Group"}[group_by]
            lines += ["", f"## {title}", "", f"| {column} | Works | Active time |",
                      "| --- | ---: | ---: |"]
            for group in groups[:REPORT_GROUPS]:
                if not isinstance(group, dict):
                    continue
                label = group.get("name") or group.get("key")
                secs = group.get("active_seconds") if group.get("active_seconds") is not None else group.get("seconds")
                lines.append(f"| {_md(label)} | "
                             f"{_clamp_int(group.get('works'), 0, 10**9, 0)} | "
                             f"{_fmt_seconds(_clamp_int(secs, 0, 10**12, 0))} |")
        items = report.get("items") if isinstance(report.get("items"), list) else []
        lines += ["", "## Works", ""]
        if not items:
            lines.append("No work was logged in this period.")
        for item in items[:REPORT_ITEMS]:
            if not isinstance(item, dict):
                continue
            meta = [x for x in (_md(item.get("topic")), _md(item.get("agent"))) if x]
            state = item.get("outcome") or item.get("status") or ""
            head = f"- **{_md(item.get('title'))}**"
            if meta:
                head += f" ({', '.join(meta)})"
            head += f": {_fmt_seconds(_clamp_int(item.get('active_seconds'), 0, 10**12, 0))}"
            if state:
                head += f", {_md(str(state).replace('_', ' '))}"
            lines.append(head)
            if item.get("summary"):
                lines.append(f"  {_md(item.get('summary'))}")
            highlights = item.get("highlights") if isinstance(item.get("highlights"), list) else []
            for highlight in highlights[:MAX_HIGHLIGHTS]:
                lines.append(f"  - {_md(highlight)}")
        if report.get("items_truncated"):
            lines += ["", f"Only the latest {REPORT_ITEMS} works are listed."]
        return "\n".join(lines) + "\n"

    # -- closing and pruning -------------------------------------------------

    def _auto_close(self, conn, row, now: int, fold_to_now: bool, muted=()) -> None:
        if topic_key(row["topic"]) in muted:  # switched off: nothing is kept
            self._delete_works(conn, [row["id"]])
            return
        ts = _iso(now)
        # Owned (EOF): the connection ended now. Orphan: time of death unknown, so
        # active time counts only up to the last recorded activity (updated_at).
        seconds = (self._live_seconds(row, now) if fold_to_now
                   else int(row["active_seconds"] or 0))
        highlights = _load_list(row["highlights_json"])
        summary = row["title"] or ""
        if highlights:
            summary += ". Highlights: " + "; ".join(highlights)
        summary = sanitize_text(summary, CAPS["summary"], multiline=True)
        conn.execute(
            "UPDATE works SET status = 'done', outcome = 'auto_closed', summary = ?, "
            "ended_at = ?, updated_at = ?, paused_at = NULL, active_seconds = ? WHERE id = ?",
            (summary, ts, ts, seconds, row["id"]))
        self._add_note(conn, row["id"], ts, "auto_closed",
                       "Closed automatically because the agent's connection ended.")

    @_guard
    def auto_close_owned(self, owner_pid, owner_starttime) -> int:
        """Close open works opened by this server process (on stdin EOF)."""
        owner_pid = _owner_pid(owner_pid)
        owner_starttime = _owner_starttime(owner_starttime)
        if owner_pid is None:
            return 0
        muted = muted_topics()
        with self._tx() as conn:
            now = self._now()
            rows = conn.execute(
                "SELECT * FROM works WHERE status IN ('active','paused') AND owner_pid = ? "
                "AND owner_starttime IS ? LIMIT ?",
                (owner_pid, owner_starttime, AUTO_CLOSE_LIMIT)).fetchall()
            for row in rows:
                self._auto_close(conn, row, now, fold_to_now=True, muted=muted)
        return len(rows)

    def _owner_alive(self, pid, starttime) -> bool:
        info = _read_proc_stat(pid, self._proc_root)
        if info is None:
            return False
        state, proc_start, uid = info
        if uid != _euid() or state in ("Z", "X", "x"):
            return False
        return starttime is None or proc_start == starttime

    def _row_owner_alive(self, row, alive_cache: dict) -> bool:
        pid = row["owner_pid"]
        if pid is None:
            return True
        owner = (pid, row["owner_starttime"])
        if owner not in alive_cache:
            alive_cache[owner] = self._owner_alive(*owner)
        return alive_cache[owner]

    @_guard
    def auto_close_orphans(self) -> int:
        """Close open works whose owner process is gone. Reads /proc only; never signals."""
        rows = self._read(
            "SELECT id, owner_pid, owner_starttime FROM works WHERE status IN "
            "('active','paused') AND owner_pid IS NOT NULL LIMIT ?", (ORPHAN_SCAN_LIMIT,))
        alive = {}
        dead = []
        for row in rows:
            if not self._row_owner_alive(row, alive):
                dead.append(row["id"])
        closed = 0
        if not dead:
            return 0
        muted = muted_topics()
        with self._tx() as conn:
            now = self._now()
            for work_id in dead:
                row = self._row(conn, work_id)
                if row is None or row["status"] == "done":
                    continue  # finished meanwhile
                self._auto_close(conn, row, now, fold_to_now=False, muted=muted)
                closed += 1
        return closed

    def _retention_days(self):
        """Configured retention in days; None = keep forever (or the config is unusable)."""
        config = _read_config()
        if config is None:
            return None  # present but unusable: never prune on a guess
        if "retention_days" not in config:
            return DEFAULT_RETENTION_DAYS
        value = config["retention_days"]
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            return None  # invalid value: skip pruning
        return min(value, MAX_RETENTION_DAYS)

    @_guard
    def prune(self) -> int:
        """Delete finished works older than the retention. Bounded batches.

        A missing config means the default 365 days; a config that exists but is a
        symlink, foreign-owned, unreadable, too big, broken JSON or holds an invalid
        retention_days skips pruning (returns 0, last_prune unchanged)."""
        days = self._retention_days()
        if days is None:
            return 0
        now = self._now()
        cutoff = _iso(now - days * 86400)
        total = 0
        for _batch in range(PRUNE_MAX_BATCHES):
            with self._tx() as conn:
                deleted = conn.execute(
                    "DELETE FROM works WHERE id IN (SELECT id FROM works WHERE status = 'done' "
                    "AND COALESCE(ended_at, updated_at) < ? ORDER BY ended_at LIMIT ?)",
                    (cutoff, PRUNE_BATCH)).rowcount
            total += max(deleted, 0)
            if deleted < PRUNE_BATCH:
                break
        with self._tx() as conn:
            conn.execute("INSERT INTO meta (key, value) VALUES ('last_prune', ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (_iso(now),))
        return total

    @_guard
    def clear_all(self) -> int:
        """Delete every finished work and its notes ("Clear all history" in the panel).

        Works that are still open (active or paused) stay: an agent is writing to
        them right now and finishes them later.  Deleted rows are overwritten with
        zeros (secure_delete), and the write-ahead log is checkpointed afterwards
        when no other process holds it, so the old texts do not linger in the files.
        Returns the number of works deleted."""
        with self._lock:
            self._conn.execute("PRAGMA secure_delete = ON")
            try:
                with self._tx() as conn:
                    deleted = conn.execute("DELETE FROM works WHERE status = 'done'").rowcount
            finally:
                self._conn.execute("PRAGMA secure_delete = OFF")
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            except sqlite3.OperationalError:
                pass  # another process is busy with it: a later checkpoint copies it over
        return max(deleted, 0)

    # -- topics (Settings → Topics) ------------------------------------------

    def muted_topics(self) -> list:
        """The topics switched off in config.json (normalized keys)."""
        return muted_topics()

    @_guard
    def topic_counts(self) -> list:
        """Topics of the finished works kept: [{topic, key, works}] ordered by key.

        Variants of one topic (case, spaces) count together; `topic` is the
        spelling of its newest work.  At most TOPIC_LIST_LIMIT topics."""
        rows = self._read(
            "SELECT aim_topic_key(topic) AS k, topic, MAX(rowid), COUNT(*) AS n FROM works "
            "WHERE status = 'done' GROUP BY k ORDER BY k LIMIT ?", (TOPIC_LIST_LIMIT,))
        return [{"topic": sanitize_text(r["topic"], CAPS["topic"]) or DEFAULT_TOPIC,
                 "key": r["k"], "works": int(r["n"])} for r in rows]

    @_guard
    def delete_topic(self, topic, *, confirm=False) -> int:
        """Delete every finished work of a topic (case and spaces ignored) with its
        notes; works still open stay (an agent writes to them right now).  Needs
        confirm=True.  Returns the number of works deleted."""
        if confirm is not True:
            raise StoreError("Deleting a topic's works needs confirm=True.")
        if not sanitize_text(topic, CAPS["topic"]):
            raise StoreError("Which topic? The topic is empty.")
        key = topic_key(topic)
        with self._lock:
            with self._tx() as conn:
                ids = [r[0] for r in conn.execute(
                    "SELECT id FROM works WHERE status = 'done' AND aim_topic_key(topic) = ?",
                    (key,))]
                deleted = self._delete_works(conn, ids)
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            except sqlite3.OperationalError:
                pass  # another process is busy with it: a later checkpoint copies it over
        return deleted


def _read_config_bytes() -> tuple[str, bytes | None]:
    """Read config.json raw bytes safely (O_NOFOLLOW, own regular file, <= 64 KiB).

    Returns (path, b"") when absent, (path, None) when unsafe/unusable, or
    (path, raw_bytes) when readable.
    """
    path = config_path()
    try:  # the folder too: one that others can change could swap the file
        folder = os.lstat(os.path.dirname(path))
    except FileNotFoundError:
        return path, b""
    except OSError:
        return path, None
    if (not stat.S_ISDIR(folder.st_mode) or folder.st_uid != _euid()
            or folder.st_mode & 0o022):
        return path, None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return path, b""
    except OSError:
        return path, None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != _euid():
            return path, None
        if st.st_mode & 0o022:  # another account could have set retention_days
            return path, None
        if st.st_size > CONFIG_MAX_BYTES:
            return path, None
        chunks, size = [], 0
        while size <= CONFIG_MAX_BYTES:
            chunk = os.read(fd, CONFIG_MAX_BYTES + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        if size > CONFIG_MAX_BYTES:
            return path, None
        return path, b"".join(chunks)
    except OSError:
        return path, None
    finally:
        os.close(fd)


def _read_config() -> dict | None:
    """config.json: bounded read, O_NOFOLLOW, own regular file.

    {} when it does not exist; None when it exists but cannot be trusted or used
    (symlink, foreign owner, group/other-writable, not a regular file, unreadable,
    too big, broken JSON, not an object) or its folder is not a plain folder of
    ours that only we can change."""
    _path, raw = _read_config_bytes()
    if raw is None:
        return None
    if raw == b"":
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except (ValueError, RecursionError, UnicodeDecodeError):
        return None


def open_store(data_dir: str | None = None, *, clock=None, proc_root: str = "/proc") -> Store:
    """Open (and create) the work log.

    data_dir None -> $XDG_DATA_HOME/ai-monitor.  clock (returns epoch seconds) and
    proc_root are test hooks.
    """
    directory = _prepare_data_dir(data_dir if data_dir is not None else default_data_dir())
    db_path = _prepare_db_files(directory)
    old = os.umask(0o077)
    conn = None
    try:
        uri = Path(db_path).as_uri() + "?mode=rw"
        conn = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_MS / 1000,
                               isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.create_function("aim_topic_key", 1, topic_key, deterministic=True)
        conn.create_function("aim_topic_loose", 1, topic_loose, deterministic=True)
        conn.create_function("aim_highlights_text", 1, _highlights_search_text, deterministic=True)
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise StoreError("The work log database cannot use write-ahead logging.")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
        _migrate(conn)
        _normalize_agents(conn)
    except sqlite3.DatabaseError as exc:
        if conn is not None:
            conn.close()
        text = str(exc).lower()
        if "locked" in text or "busy" in text:
            raise StoreError("The work log is busy right now; please try again.") from None
        raise StoreError("The work log database is damaged or not a database.") from None
    except BaseException:
        if conn is not None:
            conn.close()
        raise
    finally:
        os.umask(old)
    store = Store(conn, directory, db_path, clock=clock, proc_root=proc_root)
    with store._lock:
        have = {row[1] for row in conn.execute("PRAGMA table_info(works)")}
        trig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='works_bump_revision'"
        ).fetchone()
        if "revision" not in have or trig is None:
            with store._tx() as tx_conn:
                store._ensure_revision_column(tx_conn)
    store._fix_wal_modes()
    return store
