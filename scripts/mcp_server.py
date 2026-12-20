#!/usr/bin/env python3
"""AI Monitor MCP server: newline-delimited JSON-RPC 2.0 over stdin/stdout.

Agents (Claude Code, Codex, Gemini, local-LLM clients, ...) connect to this
server as an MCP tool and log the work they do as plain-language entries.
All data goes through the store.py API (docs/CONTRACT.md); this module only
speaks the protocol, validates arguments and formats readable results.

stdout carries protocol messages only. Diagnostics go to stderr, one line each.
"""

import datetime
import json
import math
import os
import re
import signal
import sys

SERVER_NAME = "ai-monitor"
SERVER_TITLE = "AI Monitor"
SERVER_VERSION = "0.2.0"

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_PROTOCOL = PROTOCOL_VERSIONS[0]

MAX_LINE_BYTES = 512 * 1024
MAX_BATCH = 32
READ_CHUNK = 64 * 1024
MAX_TEXT_CHARS = 64 * 1024
MAX_STRUCTURED_BYTES = 256 * 1024
MAX_LOG_TEXT = 200
RECENT_LIMIT = 20

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
RESOURCE_NOT_FOUND = -32002

INSTRUCTIONS = (
    "AI Monitor logs the user's AI work: writing, research, checks, planning, learning, "
    "office, home, coding. Always call work_start at the start of every task (only skip "
    "trivial one-line greetings; if tools are deferred or lazy-loaded, load ai-monitor "
    "first) with a short plain title and a 1-2 word topic (e.g. 'Newsletter', 'Holiday "
    "trip', 'Website'). Use work_update for notable steps or to pause. When done, call "
    "work_finish with a 1-3 sentence plain summary in the user's language: what was done "
    "and why it helps. Never include code, file paths, secrets, prompts or private "
    "details. For a brief completed task, call work_log once instead."
)

# Settings → Assistants may read the history (config.json agents_read_history, off by
# default). Without it a connection is write-only: the read tools, resources and the
# digest prompt are not listed, and calling them anyway gets this refusal (no data).
READ_REFUSAL = ("Reading the history is switched off in AI Monitor "
                "(Settings → Assistants may read the history).")
READ_TOOLS = ("work_list", "work_report")
READ_PROMPTS = ("work_digest",)

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
_DIGITS_1_3 = re.compile(r"[0-9]{1,3}")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


# --------------------------------------------------------------------------- helpers

def log_error(message):
    """Write one diagnostic line to stderr; user text is cut to MAX_LOG_TEXT chars."""
    text = _CONTROL_RE.sub(" ", str(message))[:MAX_LOG_TEXT]
    try:
        sys.stderr.write("ai-monitor-mcp: " + text + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def _clean(text, limit):
    return _CONTROL_RE.sub(" ", str(text)).strip()[:limit]


def own_starttime(stat_path="/proc/self/stat"):
    """Return this process's start time (field 22 of /proc/self/stat) or None."""
    try:
        with open(stat_path, "rb") as handle:
            data = handle.read(4096)
        tail = data[data.rindex(b")") + 2:].split()
        # tail[0] is field 3 (state); starttime is field 22.
        return int(tail[19])
    except (OSError, ValueError, IndexError):
        return None


def _format_duration(seconds):
    try:
        seconds = int(seconds or 0)
    except (TypeError, ValueError):
        seconds = 0
    minutes = seconds // 60
    if minutes < 1:
        return "under 1 min"
    if minutes < 60:
        return "%d min" % minutes
    return "%d h %02d min" % (minutes // 60, minutes % 60)


def _cap_text(text):
    if len(text) <= MAX_TEXT_CHARS:
        return text
    return text[:MAX_TEXT_CHARS] + "\n... (output shortened; narrow the filters)"


def _json_size(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _cap_structured(value):
    """Shrink the largest list in a result until the JSON fits MAX_STRUCTURED_BYTES."""
    if _json_size(value) <= MAX_STRUCTURED_BYTES:
        return value
    value = dict(value)
    for key in ("items", "works", "groups"):
        items = value.get(key)
        if not isinstance(items, list):
            continue
        while items and _json_size(value) > MAX_STRUCTURED_BYTES:
            items = items[: len(items) // 2]
            value[key] = items
            value["truncated"] = True
        if _json_size(value) <= MAX_STRUCTURED_BYTES:
            return value
    return {"truncated": True, "note": "Result too large; narrow the filters."}


# --------------------------------------------------------------------------- tool fields
# One table drives both the published JSON Schema and the argument checks,
# so they can't drift apart.

def _s(max_len, desc):
    return {"kind": "str", "max": max_len, "desc": desc}


def _i(lo, hi, desc):
    return {"kind": "int", "min": lo, "max": hi, "desc": desc}


def _n(lo, hi, desc):
    return {"kind": "num", "min": lo, "max": hi, "desc": desc}


def _e(values, desc):
    return {"kind": "enum", "values": values, "desc": desc}


def _l(max_items, item_max, desc):
    return {"kind": "strlist", "max_items": max_items, "item_max": item_max, "desc": desc}


_TOKENS = 10 ** 12
_WORK_ID = _s(64, "Id returned by work_start. Optional when exactly one work of yours is open.")
_IN_TOK = _i(0, _TOKENS, "Uncached input tokens used so far (disjoint from cache_read_tokens and cache_write_tokens), if known.")
_OUT_TOK = _i(0, _TOKENS, "Output tokens used so far, if known.")
_CACHE_READ_TOK = _i(0, _TOKENS, "Cache-read input tokens (disjoint from input_tokens), if known.")
_CACHE_WRITE_TOK = _i(0, _TOKENS, "Cache-write input tokens (disjoint from input_tokens), if known.")
_REASONING_TOK = _i(0, _TOKENS, "Reasoning or thinking tokens, if known.")
_COST = _n(0, 1_000_000, "Estimated cost in US dollars, if known.")
_OUTCOME = _e(["done", "partial", "cancelled"], "How it ended (default done).")
_TOPIC = _s(60, "Short project or category name, e.g. 'Website' or 'Taxes 2026'.")
_AGENT = _s(80, "Agent name; defaults to the connected client's name.")
_MODEL = _s(80, "Model name, if known.")
_TAGS = _l(12, 40, "Short keywords.")
_HIGHLIGHTS = _l(12, 200, "1-5 short plain-language bullets of what was achieved.")
_DAYS = _i(1, 365, "How many days back (default 7).")
_REPO_NAME = _s(120, "Optional repository or project name (Developer mode), e.g. 'omarchy-ai-monitor'.")
_REPO_BRANCH = _s(120, "Optional git branch name (Developer mode), e.g. 'main'.")
_GIT_SHA = _s(40, "Optional git commit SHA (7-40 hex chars, Developer mode).")
_GITHUB_URL = _s(300, "Optional https:// GitHub, GitLab, or Codeberg URL (Developer mode).")

TOOLS = [
    {
        "name": "work_start",
        "title": "Start a work entry",
        "description": "Start logging a real task of any kind (writing, research, planning, "
                       "coding, ...). Give a short plain title anyone understands. Returns the work id.",
        "fields": {
            "title": _s(160, "What you are going to do, in plain words."),
            "topic": _TOPIC,
            "description": _s(500, "A bit more context in plain words (optional)."),
            "agent": _AGENT,
            "model": _MODEL,
            "language": _s(16, "Language of the texts, e.g. 'en' or 'de'."),
            "tags": _TAGS,
            "repo_name": _REPO_NAME,
            "repo_branch": _REPO_BRANCH,
            "git_base_sha": _GIT_SHA,
            "git_head_sha": _GIT_SHA,
            "github_url": _GITHUB_URL,
        },
        "required": ["title"],
        "read_only": False,
    },
    {
        "name": "work_update",
        "title": "Update a work entry",
        "description": "Add a milestone note or highlights, pause or resume, rename, "
                       "or report token usage for an open work.",
        "fields": {
            "work_id": _WORK_ID,
            "title": _s(160, "New title."),
            "topic": _TOPIC,
            "status": _e(["active", "paused"], "Pause or resume the work."),
            "note": _s(240, "A short milestone note in plain words."),
            "add_highlights": _HIGHLIGHTS,
            "add_tags": _TAGS,
            "input_tokens": _IN_TOK,
            "output_tokens": _OUT_TOK,
            "cache_read_tokens": _CACHE_READ_TOK,
            "cache_write_tokens": _CACHE_WRITE_TOK,
            "reasoning_tokens": _REASONING_TOK,
            "cost_usd": _COST,
        },
        "required": [],
        "read_only": False,
    },
    {
        "name": "work_finish",
        "title": "Finish a work entry",
        "description": "Close an open work with a 1-3 sentence summary anyone "
                       "understands. No code, no secrets, no prompts.",
        "fields": {
            "work_id": _WORK_ID,
            "summary": _s(2000, "What was accomplished, in 1-3 plain sentences."),
            "highlights": _HIGHLIGHTS,
            "outcome": _OUTCOME,
            "duration_minutes": _i(0, 10080, "Override the measured duration (minutes)."),
            "input_tokens": _IN_TOK,
            "output_tokens": _OUT_TOK,
            "cache_read_tokens": _CACHE_READ_TOK,
            "cache_write_tokens": _CACHE_WRITE_TOK,
            "reasoning_tokens": _REASONING_TOK,
            "cost_usd": _COST,
            "repo_name": _REPO_NAME,
            "repo_branch": _REPO_BRANCH,
            "git_base_sha": _GIT_SHA,
            "git_head_sha": _GIT_SHA,
            "github_url": _GITHUB_URL,
        },
        "required": ["summary"],
        "read_only": False,
    },
    {
        "name": "work_log",
        "title": "Log a finished task",
        "description": "Log a small task that is already done, in one call "
                       "(title + plain-language summary).",
        "fields": {
            "title": _s(160, "What was done, in plain words."),
            "summary": _s(2000, "What was accomplished, in 1-3 plain sentences."),
            "topic": _TOPIC,
            "highlights": _HIGHLIGHTS,
            "outcome": _OUTCOME,
            "agent": _AGENT,
            "model": _MODEL,
            "started_at": _s(40, "When it started, ISO-8601 (default: now minus the duration)."),
            "duration_minutes": _i(0, 10080, "How long it took in minutes (default 5)."),
            "tags": _TAGS,
            "input_tokens": _IN_TOK,
            "output_tokens": _OUT_TOK,
            "cache_read_tokens": _CACHE_READ_TOK,
            "cache_write_tokens": _CACHE_WRITE_TOK,
            "reasoning_tokens": _REASONING_TOK,
            "cost_usd": _COST,
            "repo_name": _REPO_NAME,
            "repo_branch": _REPO_BRANCH,
            "git_base_sha": _GIT_SHA,
            "git_head_sha": _GIT_SHA,
            "github_url": _GITHUB_URL,
        },
        "required": ["title", "summary"],
        "read_only": False,
    },
    {
        "name": "work_list",
        "title": "List logged work",
        "description": "Browse or search the work log. Returns a readable list plus the "
                       "data as structured content.",
        "fields": {
            "days": _DAYS,
            "topic": _TOPIC,
            "agent": _s(80, "Only work by this agent."),
            "group": _s(32, "Only work in this topic group id (e.g. 'coding' or 'uncategorised')."),
            "status": _e(["active", "paused", "done", "all"], "Filter by status (default all)."),
            "query": _s(120, "Search words in titles and summaries."),
            "limit": _i(1, 100, "Maximum entries (default 20)."),
        },
        "required": [],
        "read_only": True,
    },
    {
        "name": "work_report",
        "title": "Work report",
        "description": "A readable summary of the work log with time per day, topic, "
                       "agent or group. Returns Markdown text plus the data as structured content.",
        "fields": {
            "days": _DAYS,
            "group_by": _e(["day", "topic", "agent", "group"], "How to group (default day)."),
            "topic": _TOPIC,
            "agent": _s(80, "Only work by this agent."),
            "group": _s(32, "Only work in this topic group id (e.g. 'coding' or 'uncategorised')."),
            "format": _e(["markdown", "json"], "Text format of the reply (default markdown)."),
        },
        "required": [],
        "read_only": True,
    },
]
TOOLS_BY_NAME = {tool["name"]: tool for tool in TOOLS}


def _field_schema(spec):
    kind = spec["kind"]
    if kind == "str":
        out = {"type": "string", "maxLength": spec["max"]}
    elif kind == "int":
        out = {"type": "integer", "minimum": spec["min"], "maximum": spec["max"]}
    elif kind == "num":
        out = {"type": "number", "minimum": spec["min"], "maximum": spec["max"]}
    elif kind == "enum":
        out = {"type": "string", "enum": list(spec["values"])}
    else:
        out = {"type": "array", "maxItems": spec["max_items"],
               "items": {"type": "string", "maxLength": spec["item_max"]}}
    out["description"] = spec["desc"]
    return out


def tool_definitions(read_history=False):
    """The tools to list; the read tools only with the user's opt-in."""
    defs = []
    for tool in TOOLS:
        if tool["name"] in READ_TOOLS and not read_history:
            continue
        schema = {
            "type": "object",
            "properties": {name: _field_schema(spec) for name, spec in tool["fields"].items()},
            "additionalProperties": False,
        }
        if tool["required"]:
            schema["required"] = list(tool["required"])
        defs.append({
            "name": tool["name"],
            "title": tool["title"],
            "description": tool["description"],
            "inputSchema": schema,
            "annotations": {
                "title": tool["title"],
                "readOnlyHint": tool["read_only"],
                "destructiveHint": False,
                "idempotentHint": tool["read_only"],
                "openWorldHint": False,
            },
        })
    return defs


class ArgumentError(Exception):
    """Bad tool arguments; the message is shown to the agent."""


def validate_arguments(tool, args):
    fields = tool["fields"]
    unknown = sorted(key for key in args if key not in fields)
    if unknown:
        shown = ", ".join(_clean(key, 40) for key in unknown[:5])
        raise ArgumentError("Unknown argument(s): %s. Allowed: %s."
                            % (shown, ", ".join(fields)))
    out = {}
    for name, spec in fields.items():
        if name not in args or args[name] is None:
            if name in tool["required"]:
                raise ArgumentError("'%s' is required." % name)
            continue
        out[name] = _check_value(name, spec, args[name])
        if name in tool["required"] and spec["kind"] == "str" and not out[name].strip():
            raise ArgumentError("'%s' must not be empty." % name)
    return out


def _check_value(name, spec, value):
    kind = spec["kind"]
    if kind in ("str", "enum"):
        if not isinstance(value, str):
            raise ArgumentError("'%s' must be a string." % name)
        if kind == "enum":
            if value not in spec["values"]:
                raise ArgumentError("'%s' must be one of: %s." % (name, ", ".join(spec["values"])))
        elif len(value) > spec["max"]:
            raise ArgumentError("'%s' is longer than %d characters; please shorten it."
                                % (name, spec["max"]))
        return value
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ArgumentError("'%s' must be a whole number." % name)
        if isinstance(value, float):
            if not math.isfinite(value) or not value.is_integer():
                raise ArgumentError("'%s' must be a whole number." % name)
            value = int(value)
        if not spec["min"] <= value <= spec["max"]:
            raise ArgumentError("'%s' must be between %d and %d." % (name, spec["min"], spec["max"]))
        return value
    if kind == "num":
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value):
            raise ArgumentError("'%s' must be a number." % name)
        if not spec["min"] <= value <= spec["max"]:
            raise ArgumentError("'%s' must be between %s and %s." % (name, spec["min"], spec["max"]))
        return float(value)
    # strlist
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ArgumentError("'%s' must be a list of strings." % name)
    if len(value) > spec["max_items"]:
        raise ArgumentError("'%s' has more than %d entries." % (name, spec["max_items"]))
    for item in value:
        if len(item) > spec["item_max"]:
            raise ArgumentError("Each entry of '%s' must be at most %d characters."
                                % (name, spec["item_max"]))
    return list(value)


# --------------------------------------------------------------------------- resources, prompts

RESOURCES = [
    {
        "uri": "aimonitor://active",
        "name": "active",
        "title": "Open work",
        "description": "Work entries that are open (active or paused), with the time so far.",
        "mimeType": "application/json",
    },
    {
        "uri": "aimonitor://recent",
        "name": "recent",
        "title": "Recently finished work",
        "description": "The last %d finished work entries with their summaries." % RECENT_LIMIT,
        "mimeType": "application/json",
    },
]

PROMPTS = [
    {
        "name": "finish_and_summarize",
        "title": "Finish and summarize",
        "description": "Write a friendly plain-language summary of the current work and "
                       "close it with work_finish.",
        "arguments": [
            {"name": "work_id", "description": "Work to close (optional if only one is open).",
             "required": False},
        ],
    },
    {
        "name": "work_digest",
        "title": "Work digest",
        "description": "Turn the work report of the last days into an easy-to-read recap.",
        "arguments": [
            {"name": "days", "description": "How many days back (default 7).", "required": False},
        ],
    },
]


# --------------------------------------------------------------------------- server

class _ProtocolError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _is_valid_id(value):
    if isinstance(value, str):
        return len(value) <= 256
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and abs(value) < 10 ** 18


def _reject_constant(name):
    raise ValueError("invalid JSON constant")


_DEFAULT_GROUP_IDS = frozenset((
    "coding", "mail", "media", "system", "writing", "research", "home", "personal",
    "uncategorised",
))


class MCPServer:
    """One MCP connection. `open_store` is the store.py factory (or a fake in tests)."""

    def __init__(self, open_store, store_error=Exception, owner_pid=None, owner_starttime=None,
                 data_dir=None, history_allowed=None, topic_groups_fn=None):
        self._open_store = open_store
        self._store_error = store_error
        # Callable -> bool: the user's opt-in (store.agents_read_history), asked on
        # every request so a change in Settings counts at once. None means off.
        self._history_allowed = history_allowed
        self._topic_groups_fn = topic_groups_fn
        self._data_dir = data_dir
        self.owner_pid = os.getpid() if owner_pid is None else owner_pid
        self.owner_starttime = own_starttime() if owner_starttime is None else owner_starttime
        self.store = None
        self.store_problem = None
        self.client_name = None
        self.client_version = None
        self.protocol_version = None

    def read_history_allowed(self):
        """True only when the opt-in reader says exactly True; any failure means off."""
        if self._history_allowed is None:
            return False
        try:
            return self._history_allowed() is True
        except Exception as exc:  # noqa: BLE001 - unreadable settings: stay write-only
            log_error("reading the history setting failed: %s" % type(exc).__name__)
            return False

    # ---- lifecycle

    def startup(self):
        try:
            self.store = self._open_store(self._data_dir)
        except Exception as exc:  # noqa: BLE001 - keep serving, tools report the problem
            self.store_problem = self._error_text(exc)
            log_error("storage unavailable: %s" % self.store_problem)
            return
        for step in ("auto_close_orphans", "prune"):
            try:
                getattr(self.store, step)()
            except Exception as exc:  # noqa: BLE001
                log_error("%s failed: %s: %s" % (step, type(exc).__name__, exc))

    def shutdown(self):
        if self.store is None:
            return
        try:
            self.store.auto_close_owned(self.owner_pid, self.owner_starttime)
        except Exception as exc:  # noqa: BLE001
            log_error("auto_close_owned failed: %s: %s" % (type(exc).__name__, exc))
        try:
            self.store.close()
        except Exception as exc:  # noqa: BLE001
            log_error("close failed: %s: %s" % (type(exc).__name__, exc))
        self.store = None

    def serve(self, instream, outstream):
        """Read newline-delimited JSON-RPC from a binary stream until EOF; return exit code."""
        self.startup()
        try:
            self._loop(instream, outstream)
        except BrokenPipeError:
            pass
        finally:
            self.shutdown()
        return 0

    def _loop(self, instream, outstream):
        read = getattr(instream, "read1", None) or instream.read
        buf = bytearray()
        discarding = False
        while True:
            chunk = read(READ_CHUNK)
            if not chunk:
                break
            start = 0
            while True:
                newline = chunk.find(b"\n", start)
                part = chunk[start:] if newline < 0 else chunk[start:newline]
                if not discarding:
                    if len(buf) + len(part) > MAX_LINE_BYTES:
                        discarding = True
                        buf = bytearray()
                    else:
                        buf += part
                if newline < 0:
                    break
                if discarding:
                    self._write(outstream, self._too_long())
                    discarding = False
                else:
                    self._handle_line(bytes(buf), outstream)
                buf = bytearray()
                start = newline + 1
        if discarding:
            self._write(outstream, self._too_long())
        elif buf:
            self._handle_line(bytes(buf), outstream)

    @staticmethod
    def _too_long():
        return _error(None, PARSE_ERROR,
                      "Parse error: message longer than %d bytes" % MAX_LINE_BYTES)

    def _handle_line(self, raw, outstream):
        line = raw.strip()
        if not line:
            return
        try:
            decoded = json.loads(line.decode("utf-8"), parse_constant=_reject_constant)
        except (UnicodeDecodeError, ValueError, RecursionError):
            self._write(outstream, _error(None, PARSE_ERROR, "Parse error: invalid JSON"))
            return
        try:
            response = self.handle_payload(decoded)
        except Exception as exc:  # noqa: BLE001 - never kill the loop
            log_error("internal error: %s: %s" % (type(exc).__name__, exc))
            msg_id = decoded.get("id") if isinstance(decoded, dict) else None
            response = _error(msg_id if _is_valid_id(msg_id) else None,
                              INTERNAL_ERROR, "Internal error")
        if response is not None:
            self._write(outstream, response)

    def _write(self, outstream, payload):
        try:
            data = json.dumps(payload, ensure_ascii=False, allow_nan=False,
                              separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            log_error("could not encode response: %s" % type(exc).__name__)
            msg_id = payload.get("id") if isinstance(payload, dict) else None
            data = json.dumps(_error(msg_id, INTERNAL_ERROR, "Internal error"))
        outstream.write(data.encode("utf-8") + b"\n")
        outstream.flush()

    # ---- dispatch

    def handle_payload(self, decoded):
        """Handle one decoded message or batch; return the response (or None)."""
        if isinstance(decoded, list):
            if not decoded:
                return _error(None, INVALID_REQUEST, "Invalid Request: empty batch")
            if len(decoded) > MAX_BATCH:
                return _error(None, INVALID_REQUEST,
                              "Invalid Request: batch larger than %d entries" % MAX_BATCH)
            responses = []
            for item in decoded:
                response = self._safe_message(item)
                if response is not None:
                    responses.append(response)
            return responses or None
        return self._safe_message(decoded)

    def _safe_message(self, msg):
        try:
            return self.handle_message(msg)
        except Exception as exc:  # noqa: BLE001
            log_error("internal error: %s: %s" % (type(exc).__name__, exc))
            msg_id = msg.get("id") if isinstance(msg, dict) else None
            if isinstance(msg, dict) and "id" in msg and _is_valid_id(msg_id):
                return _error(msg_id, INTERNAL_ERROR, "Internal error")
            return None

    def handle_message(self, msg):
        if not isinstance(msg, dict):
            return _error(None, INVALID_REQUEST, "Invalid Request: expected an object")
        has_id = "id" in msg
        msg_id = msg.get("id")
        method = msg.get("method")
        if method is None and has_id and ("result" in msg or "error" in msg):
            return None  # a client's answer to a server request; we never send any
        reply_id = msg_id if has_id and _is_valid_id(msg_id) else None
        if msg.get("jsonrpc") != "2.0":
            return _error(reply_id, INVALID_REQUEST, "Invalid Request: jsonrpc must be \"2.0\"")
        if has_id and not _is_valid_id(msg_id):
            return _error(None, INVALID_REQUEST,
                          "Invalid Request: id must be a string or a number")
        if not isinstance(method, str) or not method:
            return _error(reply_id, INVALID_REQUEST, "Invalid Request: missing method")
        params = msg.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            if not has_id:
                return None
            return _error(msg_id, INVALID_PARAMS, "Invalid params: params must be an object")

        if not has_id:
            # Notifications (notifications/initialized, notifications/cancelled, ...)
            # are never answered and change no state here.
            return None

        try:
            result = self._dispatch(method, params)
        except _ProtocolError as err:
            return _error(msg_id, err.code, err.message)
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def _dispatch(self, method, params):
        if method == "initialize":
            return self._initialize(params)
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": tool_definitions(self.read_history_allowed())}
        if method == "tools/call":
            return self._tools_call(params)
        if method == "resources/list":
            # Both resources show works of every agent: only with the opt-in.
            if not self.read_history_allowed():
                return {"resources": []}
            return {"resources": [dict(r) for r in RESOURCES]}
        if method == "resources/read":
            return self._resources_read(params)
        if method == "prompts/list":
            allowed = self.read_history_allowed()
            return {"prompts": [dict(p) for p in PROMPTS
                                if allowed or p["name"] not in READ_PROMPTS]}
        if method == "prompts/get":
            return self._prompts_get(params)
        raise _ProtocolError(METHOD_NOT_FOUND, "Method not found: %s" % _clean(method, 64))

    # ---- methods

    def _initialize(self, params):
        requested = params.get("protocolVersion")
        version = requested if requested in PROTOCOL_VERSIONS else LATEST_PROTOCOL
        self.protocol_version = version
        info = params.get("clientInfo")
        if isinstance(info, dict):
            name = info.get("name")
            ver = info.get("version")
            self.client_name = _clean(name, 60) or None if isinstance(name, str) else None
            self.client_version = _clean(ver, 40) or None if isinstance(ver, str) else None
        return {
            "protocolVersion": version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
                "prompts": {"listChanged": False},
            },
            "serverInfo": {"name": SERVER_NAME, "title": SERVER_TITLE, "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        }

    @property
    def client_label(self):
        if not self.client_name:
            return None
        if self.client_version:
            return "%s/%s" % (self.client_name, self.client_version)
        return self.client_name

    def _tools_call(self, params):
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise _ProtocolError(INVALID_PARAMS, "Invalid params: missing tool name")
        tool = TOOLS_BY_NAME.get(name)
        if tool is None:
            raise _ProtocolError(INVALID_PARAMS, "Unknown tool: %s" % _clean(name, 64))
        if name in READ_TOOLS and not self.read_history_allowed():
            # Before the arguments and the store are looked at: the refusal is the
            # same fixed text whatever was asked.
            return {"content": [{"type": "text", "text": READ_REFUSAL}], "isError": True}
        args = params.get("arguments")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return _tool_error("Arguments must be an object.")
        try:
            clean = validate_arguments(tool, args)
        except ArgumentError as exc:
            return _tool_error(str(exc))
        if self.store is None:
            return _tool_error("AI Monitor storage is unavailable: %s"
                               % (self.store_problem or "not opened"))
        try:
            return getattr(self, "_tool_" + name)(clean)
        except ArgumentError as exc:
            return _tool_error(str(exc))
        except self._store_error as exc:
            if getattr(exc, "topic_muted", False) is True:
                # store.TopicMuted: the user switched this topic off. Not a failure
                # for the agent, and the muted topics are never named.
                return {"content": [{"type": "text", "text": NOT_RECORDED_TEXT}],
                        "isError": False}
            return _tool_error(self._error_text(exc))
        except Exception as exc:  # noqa: BLE001 - a tool must never kill the loop
            log_error("%s failed: %s: %s" % (name, type(exc).__name__, exc))
            return _tool_error("Internal error while running %s." % name)

    @staticmethod
    def _error_text(exc):
        return _clean(exc, 500) or type(exc).__name__

    def _resources_read(self, params):
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri:
            raise _ProtocolError(INVALID_PARAMS, "Invalid params: missing uri")
        if uri not in ("aimonitor://active", "aimonitor://recent"):
            raise _ProtocolError(RESOURCE_NOT_FOUND, "Resource not found: %s" % _clean(uri, 100))
        if not self.read_history_allowed():
            raise _ProtocolError(RESOURCE_NOT_FOUND, READ_REFUSAL)
        if self.store is None:
            raise _ProtocolError(INTERNAL_ERROR, "AI Monitor storage is unavailable")
        try:
            if uri == "aimonitor://active":
                payload = {"works": [_public_read_work(w) for w in self.store.active()]}
            else:
                payload = {"works": [_public_read_work(w) for w in self.store.list(days=365, status="done", limit=RECENT_LIMIT)]}
        except Exception as exc:  # noqa: BLE001
            log_error("resources/read failed: %s: %s" % (type(exc).__name__, exc))
            raise _ProtocolError(INTERNAL_ERROR, "Could not read the work log") from None
        payload = _cap_structured(payload)
        return {"contents": [{
            "uri": uri,
            "mimeType": "application/json",
            "text": json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2),
        }]}

    def _prompts_get(self, params):
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            raise _ProtocolError(INVALID_PARAMS, "Invalid params: arguments must be an object")
        if name == "finish_and_summarize":
            work_id = args.get("work_id")
            if work_id in (None, ""):
                target = "the work you started in this conversation"
                call = "work_finish"
            elif isinstance(work_id, str) and _SAFE_ID_RE.match(work_id):
                target = "work %s" % work_id
                call = "work_finish with work_id \"%s\"" % work_id
            else:
                raise _ProtocolError(INVALID_PARAMS, "Invalid params: bad work_id")
            text = (
                "Please close %s in AI Monitor. Write a friendly summary of 1-2 sentences "
                "that anyone understands, in the user's language: what was done and "
                "why it helps. Add 1-5 short highlights as plain bullets. Do not include code, "
                "diffs, file paths, secrets or the user's prompts. Then call %s with the "
                "summary, the highlights and the outcome (done, partial or cancelled)."
                % (target, call))
            return {"description": "Finish the current work with a plain-language summary.",
                    "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}
        if name == "work_digest":
            if not self.read_history_allowed():
                raise _ProtocolError(INVALID_PARAMS, READ_REFUSAL)
            days = args.get("days", "7")
            if isinstance(days, int) and not isinstance(days, bool):
                days = str(days)
            # At most 3 ASCII digits before int(): a long digit string would hit
            # Python's int() limit and end as an internal error.
            if (not isinstance(days, str) or not _DIGITS_1_3.fullmatch(days)
                    or not 1 <= int(days) <= 365):
                raise _ProtocolError(INVALID_PARAMS, "Invalid params: days must be 1-365")
            days = int(days)
            text = (
                "Call the AI Monitor tool work_report with days=%d. Turn the result into a "
                "short, friendly recap for a normal reader: what got done, which topics took "
                "the most time, and anything left open. Use plain words and short bullets, "
                "no technical jargon." % days)
            return {"description": "A readable recap of the last %d days." % days,
                    "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}
        raise _ProtocolError(INVALID_PARAMS, "Unknown prompt: %s" % _clean(name, 64))

    # ---- tools

    @staticmethod
    def _git_kwargs(a):
        out = {}
        for k in ("repo_name", "repo_branch", "git_base_sha", "git_head_sha", "github_url"):
            if a.get(k) is not None:
                out[k] = a.get(k)
        return out

    def _tool_work_start(self, a):
        work = self.store.start(
            a["title"], topic=a.get("topic"), description=a.get("description"),
            agent=a.get("agent") or self.client_name, model=a.get("model"),
            client=self.client_label, language=a.get("language"), tags=a.get("tags"),
            owner_pid=self.owner_pid, owner_starttime=self.owner_starttime,
            **self._git_kwargs(a))
        text = ("Started work %s: %s\nCall work_finish with work_id \"%s\" and a plain-language "
                "summary when the task is done." % (work.get("id"), work.get("title"), work.get("id")))
        return _tool_ok(text, _own_work(work))

    def _tool_work_update(self, a):
        work = self.store.update(
            a.get("work_id"), title=a.get("title"), topic=a.get("topic"),
            status=a.get("status"), note=a.get("note"),
            add_highlights=a.get("add_highlights"), add_tags=a.get("add_tags"),
            input_tokens=a.get("input_tokens"), output_tokens=a.get("output_tokens"),
            cache_read_tokens=a.get("cache_read_tokens"),
            cache_write_tokens=a.get("cache_write_tokens"),
            reasoning_tokens=a.get("reasoning_tokens"),
            cost_usd=a.get("cost_usd"), owner_pid=self.owner_pid,
            owner_starttime=self.owner_starttime)
        text = "Updated work %s: %s (%s)." % (work.get("id"), work.get("title"), work.get("status"))
        return _tool_ok(text, _own_work(work))

    def _tool_work_finish(self, a):
        work = self.store.finish(
            a.get("work_id"), summary=a["summary"], highlights=a.get("highlights"),
            outcome=a.get("outcome", "done"), duration_minutes=a.get("duration_minutes"),
            input_tokens=a.get("input_tokens"), output_tokens=a.get("output_tokens"),
            cache_read_tokens=a.get("cache_read_tokens"),
            cache_write_tokens=a.get("cache_write_tokens"),
            reasoning_tokens=a.get("reasoning_tokens"),
            cost_usd=a.get("cost_usd"), owner_pid=self.owner_pid,
            owner_starttime=self.owner_starttime,
            **self._git_kwargs(a))
        text = "Finished work %s: %s (%s, %s)." % (
            work.get("id"), work.get("title"), work.get("outcome"),
            _format_duration(work.get("active_seconds")))
        return _tool_ok(text, _own_work(work))

    def _tool_work_log(self, a):
        started_at = a.get("started_at")
        if started_at is not None:
            try:
                datetime.datetime.fromisoformat(started_at)
            except ValueError:
                return _tool_error("'started_at' must be an ISO-8601 date and time, "
                                   "e.g. 2026-12-05T14:30:00Z.")
        work = self.store.log(
            a["title"], a["summary"], topic=a.get("topic"), highlights=a.get("highlights"),
            outcome=a.get("outcome", "done"), agent=a.get("agent") or self.client_name,
            model=a.get("model"), client=self.client_label, started_at=started_at,
            duration_minutes=a.get("duration_minutes", 5), tags=a.get("tags"),
            input_tokens=a.get("input_tokens"), output_tokens=a.get("output_tokens"),
            cache_read_tokens=a.get("cache_read_tokens"),
            cache_write_tokens=a.get("cache_write_tokens"),
            reasoning_tokens=a.get("reasoning_tokens"),
            cost_usd=a.get("cost_usd"),
            owner_pid=self.owner_pid,
            owner_starttime=self.owner_starttime,
            **self._git_kwargs(a))
        text = "Logged work %s: %s." % (work.get("id"), work.get("title"))
        return _tool_ok(text, _own_work(work))

    def _known_group_ids(self):
        if self._topic_groups_fn is not None:
            groups = self._topic_groups_fn()
            return {g["id"] for g in groups if isinstance(g, dict) and isinstance(g.get("id"), str)} | {"uncategorised"}
        if self.store is not None and hasattr(self.store, "known_group_ids"):
            return set(self.store.known_group_ids())
        return set(_DEFAULT_GROUP_IDS)

    def _resolve_group_arg(self, raw_group):
        """MCP group filter (§8.13): empty = no filter; not case-changed; unknown id = error."""
        if raw_group is None or raw_group == "":
            return None
        known = self._known_group_ids()
        if raw_group not in known:
            raise ArgumentError("Unknown topic group '%s'. Known groups: %s."
                                % (_clean(raw_group, 32), ", ".join(sorted(known))))
        return raw_group

    def _tool_work_list(self, a):
        days = a.get("days", 7)
        group = self._resolve_group_arg(a.get("group"))
        try:
            raw_works = self.store.list(
                days=days, topic=a.get("topic"), agent=a.get("agent"), group=group,
                status=a.get("status", "all"), query=a.get("query"), limit=a.get("limit", 20),
                include_repo=False)
        except TypeError:
            raw_works = self.store.list(
                days=days, topic=a.get("topic"), agent=a.get("agent"), group=group,
                status=a.get("status", "all"), query=a.get("query"), limit=a.get("limit", 20))
        works = [_public_read_work(w) for w in raw_works]
        structured = _cap_structured({"works": works})
        return _tool_ok(_format_list(structured.get("works", []), days), structured)

    def _tool_work_report(self, a):
        group = self._resolve_group_arg(a.get("group"))
        report = self.store.report(
            days=a.get("days", 7), group_by=a.get("group_by", "day"),
            topic=a.get("topic"), agent=a.get("agent"), group=group)
        if a.get("format") == "json":
            text = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)
        else:
            text = self.store.report_markdown(report)
        return _tool_ok(text, _cap_structured(report))


# --------------------------------------------------------------------------- result shapes

def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


NOT_RECORDED_TEXT = ("Not recorded: the user switched this topic off. Carry on with the task; "
                     "no need to log it.")


# Copied from the user's settings into each work; not echoed back to the agent.
_PRIVATE_WORK_KEYS = ("billing", "billing_plan", "group")
# Optional Git/GitHub fields: never disclosed in cross-assistant history reads.
_GIT_WORK_KEYS = ("repo_name", "repo_branch", "git_base_sha", "git_head_sha", "github_url")


def _public_read_work(work):
    if not isinstance(work, dict):
        return work
    return {k: v for k, v in work.items() if k not in _GIT_WORK_KEYS}


def _own_work(work):
    """A write tool's result: the caller's own work without the user's settings."""
    if not isinstance(work, dict):
        return work
    return {k: v for k, v in work.items() if k not in _PRIVATE_WORK_KEYS}


def _tool_ok(text, structured):
    result = {"content": [{"type": "text", "text": _cap_text(str(text))}], "isError": False}
    if isinstance(structured, dict):
        result["structuredContent"] = _cap_structured(structured)
    return result


def _tool_error(message):
    return {"content": [{"type": "text", "text": "Error: " + message}], "isError": True}


def _format_list(works, days):
    if not works:
        return "No work logged in the last %d days." % days
    lines = ["%d work entr%s (last %d days):" % (len(works), "y" if len(works) == 1 else "ies", days)]
    for work in works:
        status = work.get("status") or "?"
        if status == "done" and work.get("outcome") not in (None, "done"):
            status = work.get("outcome")
        bits = [b for b in (work.get("topic"), work.get("agent")) if b]
        bits.append(_format_duration(work.get("active_seconds")))
        started = str(work.get("started_at") or "")[:16].replace("T", " ")
        lines.append("- [%s] %s (%s; %s; %s)" % (status, work.get("title"), " · ".join(bits),
                                                 started, work.get("id")))
        summary = work.get("summary")
        if summary:
            first = str(summary).strip().splitlines()[0] if str(summary).strip() else ""
            if first:
                lines.append("  " + first[:300])
    return "\n".join(lines)


# --------------------------------------------------------------------------- entry point

def main(argv=None):
    os.umask(0o077)
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import store as store_module
    except Exception as exc:  # noqa: BLE001
        log_error("cannot load store module: %s" % type(exc).__name__)

        def open_store(_data_dir=None):
            raise RuntimeError("the store module could not be loaded")
        store_error = RuntimeError
        history_allowed = None
        topic_groups_fn = None
    else:
        open_store = store_module.open_store
        store_error = store_module.StoreError
        history_allowed = store_module.agents_read_history
        topic_groups_fn = store_module.topic_groups

    def _terminate(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _terminate)
    server = MCPServer(open_store, store_error, history_allowed=history_allowed,
                       topic_groups_fn=topic_groups_fn)
    try:
        return server.serve(sys.stdin.buffer, sys.stdout.buffer)
    except (KeyboardInterrupt, SystemExit):
        return 0


if __name__ == "__main__":
    sys.exit(main())
