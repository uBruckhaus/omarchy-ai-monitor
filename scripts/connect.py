"""AI Monitor agent connector (milestone 3).

Finds the AI agents on this computer and, only when the user asks for it,
adds or removes the ``ai-monitor`` MCP server entry in the agent's own
user-level settings file plus a short marked rule block in its rule file.
The panel map calls this through ``scripts/monitor.py``.

Reviewer notes:
- Python 3 standard library only.  No network, no subprocesses, agents are
  never started (``shutil.which`` and the file system only).
- Files of other apps are opened with O_NOFOLLOW and must be regular files of
  this account that group/others cannot write; reads are bounded.
- Writes are atomic (mkstemp in the same folder, original mode or 0600,
  fsync, os.replace) after re-checking that nobody changed the file meanwhile.
- The first change of an existing file leaves one ``<file>.ai-monitor.bak``
  (0600, never overwritten).
- JSON files are edited as text spans: only our ``ai-monitor`` member (and a
  container we created) is inserted or removed, every other byte stays.
- Broken files are reported, never repaired.

See docs/CONTRACT.md, "Milestone 3" and its "Decisions" section.
"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import stat
import tempfile
import time
import tomllib

import store

__all__ = [
    "AGENT_IDS",
    "ConnectError",
    "connect",
    "detect",
    "disconnect",
    "guide",
    "server_command",
    "undo",
]

SERVER_NAME = "ai-monitor"
LAUNCHER = "ai-monitor-mcp"
RULE_START = "<!-- ai-monitor:start -->"
RULE_END = "<!-- ai-monitor:end -->"
RULE_BODY = (
    "## AI Monitor\n"
    "Always log every task (writing, research, checks, planning, learning, coding, ...) with "
    "the `ai-monitor` MCP server \u2014 only skip trivial one-line greetings. If the `ai-monitor` "
    "MCP tools are deferred or lazy-loaded, load them first (e.g. via tool search). Call "
    "`work_start` at the start with a short, plain title and a one- or two-word topic, and "
    "call `work_finish` when done with a short plain-language summary in the user's language "
    "(or `work_log` once for a brief completed task). Never put code, file paths, secrets, "
    "passwords, private details or the user's prompts into titles, notes or summaries."
)
RULE_BLOCK = f"{RULE_START}\n{RULE_BODY}\n{RULE_END}"

# Write-only AI Monitor tools pre-allowed in Claude Code's user settings so
# Claude can log work without prompting on every task (read tools are never
# pre-allowed here).
CLAUDE_WRITE_ALLOW_TOOLS = (
    "mcp__ai-monitor__work_start",
    "mcp__ai-monitor__work_update",
    "mcp__ai-monitor__work_finish",
    "mcp__ai-monitor__work_log",
)

MAX_BYTES = 1024 * 1024
CLAUDE_MAX_BYTES = 8 * 1024 * 1024
DATA_MAX_BYTES = 256 * 1024
JOURNAL_NAME = "connect-undo.json"
STATE_NAME = "connect-state.json"
JOURNAL_LIMIT = 20
BAK_SUFFIX = ".ai-monitor.bak"


class ConnectError(Exception):
    """A user-readable reason why a change was not made."""


class _Busy(Exception):
    """The file changed between reading and replacing it."""


_DELETE = object()


def _euid() -> int:
    return os.geteuid()


def _before_replace(path: str) -> None:
    """Test hook: runs right before the busy re-check of a write."""


# --------------------------------------------------------------------------
# Agents
# --------------------------------------------------------------------------
# base "home" = the home folder, "xdg" = $XDG_CONFIG_HOME (default ~/.config).
# style: shape of our MCP entry. key: the JSON object holding the servers.

_AGENTS = (
    {"id": "claude", "label": "Claude Code", "mode": "auto",
     "bins": ("claude",), "dirs": (("home", ".claude"),),
     "config": ("home", ".claude.json"), "key": "mcpServers", "style": "claude",
     "rule": ("home", ".claude/CLAUDE.md"), "max": CLAUDE_MAX_BYTES,
     "perms_config": ("home", ".claude/settings.json"), "allow_tools": CLAUDE_WRITE_ALLOW_TOOLS},
    {"id": "agy", "label": "Antigravity", "mode": "auto",
     "bins": ("agy",), "dirs": (("home", ".gemini/antigravity-cli"),),
     "config": ("home", ".gemini/config/mcp_config.json"), "key": "mcpServers", "style": "plain",
     "rule": ("home", ".gemini/GEMINI.md"), "max": MAX_BYTES},
    # ~/.gemini is shared with Antigravity, so only the binary says Gemini CLI is there.
    {"id": "gemini", "label": "Gemini CLI", "mode": "auto",
     "bins": ("gemini",), "dirs": (),
     "config": ("home", ".gemini/settings.json"), "key": "mcpServers", "style": "plain",
     "rule": ("home", ".gemini/GEMINI.md"), "max": MAX_BYTES},
    {"id": "opencode", "label": "OpenCode", "mode": "auto",
     "bins": ("opencode",), "dirs": (("xdg", "opencode"),),
     "config": ("xdg", "opencode/opencode.json"), "key": "mcp", "style": "opencode",
     "rule": ("xdg", "opencode/AGENTS.md"), "max": MAX_BYTES},
    {"id": "copilot", "label": "Copilot CLI", "mode": "auto",
     "bins": ("copilot",), "dirs": (("home", ".copilot"),),
     "config": ("home", ".copilot/mcp-config.json"), "key": "mcpServers", "style": "copilot",
     "rule": ("home", ".copilot/copilot-instructions.md"), "max": MAX_BYTES},
    {"id": "lmstudio", "label": "LM Studio", "mode": "auto",
     "bins": ("lms",), "dirs": (("home", ".lmstudio"),),
     "config": ("home", ".lmstudio/mcp.json"), "key": "mcpServers", "style": "plain",
     "rule": None, "max": MAX_BYTES},
    {"id": "codex", "label": "Codex", "mode": "manual",
     "bins": ("codex",), "dirs": (("home", ".codex"),),
     "config": ("home", ".codex/config.toml"), "key": "mcp_servers", "style": "toml",
     "rule": ("home", ".codex/AGENTS.md"), "max": MAX_BYTES},
    {"id": "goose", "label": "Goose", "mode": "manual",
     "bins": ("goose",), "dirs": (("xdg", "goose"),),
     "config": ("xdg", "goose/config.yaml"), "key": "extensions", "style": "yaml",
     "rule": ("xdg", "goose/.goosehints"), "max": MAX_BYTES},
    {"id": "pi", "label": "Pi", "mode": "auto",
     "bins": ("pi",), "dirs": (("home", ".pi/agent"),),
     "config": ("home", ".pi/agent/mcp.json"), "key": "mcpServers", "style": "pi",
     "rule": ("home", ".pi/agent/AGENTS.md"), "max": MAX_BYTES},
)
AGENT_IDS = tuple(a["id"] for a in _AGENTS)

_ADDON_TOML_MAX_BYTES = 64 * 1024
_ADDON_MAX_PATH_LEN = 512
_ADDON_MAX_DATA_DIRS = 16
_ADDON_MAX_DISCOVERED = 64
_SAFE_AUTO_JSON_SHAPES = frozenset(
    {"", "plain", "claude", "copilot", "opencode", "gemini", "antigravity", "omp"}
)
_SAFE_AUTO_WRITE_MODES = frozenset({"", "json", "file"})
_MCP_KEY_RE = re.compile(r"\A[A-Za-z0-9_-]{1,64}(?:\.[A-Za-z0-9_-]{1,64}){0,7}\Z")
_BARE_CMD_RE = re.compile(r"\A[A-Za-z0-9._+-]{1,64}\Z")


def _parse_home_or_xdg_ref(raw, ctx, *, allow_missing_root: bool = False):
    if not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    if not trimmed or len(trimmed) > _ADDON_MAX_PATH_LEN:
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in trimmed):
        return None
    if not trimmed.startswith("~/"):
        return None
    rel = trimmed[2:]
    if ".." in rel.split("/") or "\\" in rel:
        return None
    norm = os.path.normpath(rel)
    if not norm or norm == "." or norm.startswith("..") or os.path.isabs(norm):
        return None
    if norm == ".config":
        return None
    if norm.startswith(".config/"):
        base = "xdg"
        norm = norm[len(".config/"):]
        if not norm or norm == "." or norm.startswith(".."):
            return None
    else:
        base = "home"
    resolved = ctx.path((base, norm))
    if not resolved:
        return (base, norm) if allow_missing_root else None
    if not _within(resolved, tuple(r for r in (ctx.home, ctx.xdg) if r)):
        return None
    return (base, norm)


def _open_trusted_dir_chain(
    base_dir: str,
    rel_parts: tuple[str, ...],
    *,
    readable: bool = True,
) -> int | None:
    """Walk base_dir/rel_parts with O_PATH|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC, checking uid & mode at every step."""
    if not os.path.isdir(os.path.join(base_dir, *rel_parts)):
        return None
    trav_flags = (
        getattr(os, "O_PATH", os.O_RDONLY)
        | os.O_DIRECTORY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    read_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    base_flags = (
        getattr(os, "O_PATH", os.O_RDONLY)
        | os.O_DIRECTORY
        | getattr(os, "O_CLOEXEC", 0)
    ) if (rel_parts or not readable) else (
        os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0)
    )
    allowed_uids = (_euid(), 0)
    try:
        cur_fd = os.open(base_dir, base_flags)
    except OSError:
        return None
    try:
        st = os.fstat(cur_fd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid not in allowed_uids or (st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
            os.close(cur_fd)
            return None
        last_idx = len(rel_parts) - 1
        for idx, part in enumerate(rel_parts):
            step_flags = read_flags if (readable and idx == last_idx) else trav_flags
            try:
                next_fd = os.open(part, step_flags, dir_fd=cur_fd)
            except OSError:
                os.close(cur_fd)
                return None
            os.close(cur_fd)
            cur_fd = next_fd
            st = os.fstat(cur_fd)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid not in allowed_uids or (st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
                os.close(cur_fd)
                return None
        return cur_fd
    except OSError:
        try:
            os.close(cur_fd)
        except OSError:
            pass
        return None


def _read_addon_toml_at(dir_fd: int, filename: str):
    try:
        lst = os.lstat(filename, dir_fd=dir_fd)
    except OSError:
        return None
    if not stat.S_ISREG(lst.st_mode):
        return None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(filename, flags, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if st.st_dev != lst.st_dev or st.st_ino != lst.st_ino or not stat.S_ISREG(st.st_mode):
            return None
        if st.st_uid not in (_euid(), 0):
            return None
        if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return None
        if st.st_size > _ADDON_TOML_MAX_BYTES:
            return None
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, _ADDON_TOML_MAX_BYTES - total + 1)
            if not chunk:
                break
            total += len(chunk)
            if total > _ADDON_TOML_MAX_BYTES:
                return None
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(fd)


def _parse_addon_spec(agent_id: str, text: str, ctx, *, allow_missing_root: bool = False):
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError):
        return None
    mcp = data.get("mcp")
    if not isinstance(mcp, dict):
        return None
    config_ref = _parse_home_or_xdg_ref(mcp.get("path"), ctx, allow_missing_root=allow_missing_root)
    if config_ref is None:
        return None

    dirs = []
    raw_dirs = data.get("data")
    if isinstance(raw_dirs, list):
        for item in raw_dirs[:_ADDON_MAX_DATA_DIRS]:
            ref = _parse_home_or_xdg_ref(item, ctx, allow_missing_root=allow_missing_root)
            if ref is not None:
                dirs.append(ref)

    cmd = data.get("command")
    cmd_clean = cmd.strip() if isinstance(cmd, str) else ""
    bins = (cmd_clean,) if _BARE_CMD_RE.fullmatch(cmd_clean) else ()
    raw_label = data.get("label") or data.get("name") or agent_id
    label = (
        store.sanitize_text(raw_label, 60, multiline=False)
        if isinstance(raw_label, str) and raw_label.strip()
        else agent_id
    ) or agent_id

    raw_fmt = mcp.get("format")
    if raw_fmt is None:
        fmt = "json"
    elif isinstance(raw_fmt, str):
        fmt = raw_fmt.strip().lower() or "json"
    else:
        return None
    raw_key = mcp.get("key")
    if raw_key is None or (isinstance(raw_key, str) and not raw_key.strip()):
        key = "mcp_servers" if fmt == "toml" else "mcpServers"
    elif isinstance(raw_key, str) and _MCP_KEY_RE.fullmatch(raw_key.strip()):
        key = raw_key.strip()
    else:
        return None
    raw_shape = mcp.get("shape")
    if raw_shape is None:
        shape = ""
    elif isinstance(raw_shape, str):
        shape = raw_shape.strip().lower()
    else:
        return None
    raw_write = mcp.get("write")
    if raw_write is None:
        write_mode = ""
    elif isinstance(raw_write, str):
        write_mode = raw_write.strip().lower()
    else:
        return None

    if fmt == "toml":
        mode, style = "manual", "toml"
    elif fmt in ("yaml", "yml"):
        mode, style = "manual", "yaml"
    elif fmt in ("json", "claude"):
        if (
            write_mode not in _SAFE_AUTO_WRITE_MODES
            or "." in key
            or shape not in _SAFE_AUTO_JSON_SHAPES
        ):
            mode, style = "manual", "json-manual"
        else:
            mode = "auto"
            if shape == "claude" or fmt == "claude":
                style = "claude"
            elif shape == "copilot":
                style = "copilot"
            elif shape == "opencode":
                style = "opencode"
            else:
                style = "plain"
    else:
        return None

    return {
        "id": agent_id,
        "label": label,
        "mode": mode,
        "bins": bins,
        "dirs": tuple(dirs),
        "config": config_ref,
        "key": key,
        "style": style,
        "rule": None,
        "max": MAX_BYTES,
    }


def _discover_dynamic_specs(
    ctx,
    *,
    allow_local: bool = True,
    allow_system: bool | None = None,
    trunc_out: list[bool] | None = None,
    allow_missing_root: bool = False,
) -> list:
    seen = {a["id"] for a in _AGENTS}
    found = []
    dir_flags = (
        getattr(os, "O_PATH", os.O_RDONLY)
        | os.O_DIRECTORY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    allowed_uids = (_euid(), 0)
    roots = []
    if allow_local and ctx.home:
        roots.append((ctx.home, (".local", "lib", "maprisma", "addons")))
    use_system = (not ctx.explicit_home) if allow_system is None else allow_system
    if use_system:
        roots.append(("/", ("usr", "share", "maprisma", "addons")))
    max_visits_per_root = _ADDON_MAX_DISCOVERED * 4
    for base_dir, rel_parts in roots:
        if len(found) >= _ADDON_MAX_DISCOVERED:
            if trunc_out is not None:
                trunc_out.append(True)
            break
        root_fd = _open_trusted_dir_chain(base_dir, rel_parts)
        if root_fd is None:
            continue
        visits = 0
        try:
            names = []
            try:
                with os.scandir(root_fd) as it:
                    for de in it:
                        if visits >= max_visits_per_root:
                            if trunc_out is not None:
                                trunc_out.append(True)
                            break
                        visits += 1
                        if de.name.startswith("agent-"):
                            names.append(de.name)
            except OSError:
                continue
            names.sort()
            for name in names:
                if len(found) >= _ADDON_MAX_DISCOVERED:
                    if trunc_out is not None:
                        trunc_out.append(True)
                    break
                agent_id = name[len("agent-"):]
                if not store.is_valid_agent_id(agent_id) or agent_id in seen:
                    continue
                if base_dir == "/" and allow_local:
                    local_override = _load_dynamic_spec_by_id(
                        agent_id, ctx, allow_system=False, allow_missing_root=allow_missing_root
                    )
                    if local_override is not None:
                        seen.add(agent_id)
                        found.append(local_override)
                        continue
                try:
                    entry_fd = os.open(name, dir_flags, dir_fd=root_fd)
                except OSError:
                    continue
                try:
                    st = os.fstat(entry_fd)
                    if (
                        not stat.S_ISDIR(st.st_mode)
                        or st.st_uid not in allowed_uids
                        or (st.st_mode & (stat.S_IWGRP | stat.S_IWOTH))
                    ):
                        continue
                    text = _read_addon_toml_at(entry_fd, "agent.toml")
                finally:
                    os.close(entry_fd)
                if text is None:
                    continue
                try:
                    spec = _parse_addon_spec(agent_id, text, ctx, allow_missing_root=allow_missing_root)
                except Exception:
                    continue
                if spec is not None:
                    seen.add(agent_id)
                    found.append(spec)
        finally:
            os.close(root_fd)
    return found


def _load_dynamic_spec_by_id(
    agent_id: str,
    ctx,
    *,
    allow_system: bool = True,
    allow_missing_root: bool = False,
):
    if not store.is_valid_agent_id(agent_id):
        return None
    dir_flags = (
        getattr(os, "O_PATH", os.O_RDONLY)
        | os.O_DIRECTORY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    allowed_uids = (_euid(), 0)
    roots = []
    if ctx.home:
        roots.append((ctx.home, (".local", "lib", "maprisma", "addons")))
    if allow_system and not ctx.explicit_home:
        roots.append(("/", ("usr", "share", "maprisma", "addons")))
    dirname = "agent-" + agent_id
    for base_dir, rel_parts in roots:
        root_fd = _open_trusted_dir_chain(base_dir, rel_parts, readable=False)
        if root_fd is None:
            continue
        try:
            try:
                entry_fd = os.open(dirname, dir_flags, dir_fd=root_fd)
            except OSError:
                continue
            try:
                st = os.fstat(entry_fd)
                if (
                    not stat.S_ISDIR(st.st_mode)
                    or st.st_uid not in allowed_uids
                    or (st.st_mode & (stat.S_IWGRP | stat.S_IWOTH))
                ):
                    continue
                text = _read_addon_toml_at(entry_fd, "agent.toml")
            finally:
                os.close(entry_fd)
            if text is None:
                continue
            try:
                spec = _parse_addon_spec(agent_id, text, ctx, allow_missing_root=allow_missing_root)
            except Exception:
                continue
            if spec is not None:
                return spec
        finally:
            os.close(root_fd)
    return None


def _spec(agent_id, ctx=None) -> dict:
    for spec in _AGENTS:
        if spec["id"] == agent_id:
            return spec
    if ctx is not None and isinstance(agent_id, str):
        direct = _load_dynamic_spec_by_id(agent_id, ctx)
        if direct is not None:
            return direct
    raise ConnectError(f"Unknown agent: {str(agent_id)[:40]!r}.")


class _Ctx:
    def __init__(self, home, xdg_config=None):
        self.explicit_home = home is not None
        if home is None:
            self.home = os.path.abspath(os.path.expanduser("~"))
            xdg = xdg_config if xdg_config else os.environ.get("XDG_CONFIG_HOME", "")
            self.xdg = os.path.abspath(xdg) if os.path.isabs(xdg) else os.path.join(self.home, ".config")
            self.data_dir = store.default_data_dir()
        else:
            # An explicit home pins every path below it (tests, previews).
            self.home = os.path.abspath(os.fspath(home)) if home else ""
            if xdg_config is None:
                self.xdg = os.path.join(self.home, ".config") if self.home else ""
            elif xdg_config == "":
                self.xdg = ""
            else:
                self.xdg = os.path.abspath(os.fspath(xdg_config))
            self.data_dir = os.path.join(self.home, ".local", "share", store.APP_DIR) if self.home else ""

    def path(self, ref):
        if ref is None:
            return None
        base, rel = ref
        root = self.home if base == "home" else self.xdg
        if not root:
            return None
        return os.path.join(root, rel)

    def show(self, path: str) -> str:
        if path == self.home:
            return "~"
        if path.startswith(self.home + os.sep):
            return "~" + path[len(self.home):]
        return path


def server_command() -> list:
    """Absolute argv of the MCP server launcher of this plugin."""
    return [os.path.join(os.path.dirname(os.path.abspath(__file__)), LAUNCHER)]


def _installed(spec, ctx) -> bool:
    if any(shutil.which(b) for b in spec["bins"]):
        return True
    for d in spec["dirs"]:
        p = ctx.path(d)
        if p and os.path.isdir(p):
            return True
    return False


def _entry(style: str) -> dict:
    cmd = server_command()
    if style == "claude":
        return {"type": "stdio", "command": cmd[0], "args": cmd[1:], "env": {}}
    if style == "copilot":
        return {"type": "local", "command": cmd[0], "args": cmd[1:], "tools": ["*"]}
    if style == "opencode":
        return {"type": "local", "command": cmd, "enabled": True}
    if style == "pi":
        return {"command": cmd[0], "args": cmd[1:], "exposure": "direct"}
    return {"command": cmd[0], "args": cmd[1:]}


def _entry_kind(value, style: str) -> str:
    """'current', 'older' (our launcher at another path) or 'foreign'."""
    if not isinstance(value, dict):
        return "foreign"
    cmd = server_command()
    command = value.get("command")
    if style == "opencode":
        if not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command):
            return "foreign"
        argv = command
    else:
        args = value.get("args", [])
        if not isinstance(command, str) or not isinstance(args, list):
            return "foreign"
        argv = [command] + args
    head = argv[0]
    if argv != cmd and not (len(argv) == 1 and os.path.isabs(head) and os.path.basename(head) == LAUNCHER
                            and os.path.basename(os.path.dirname(head)) == "scripts"):
        return "foreign"
    if argv != cmd or _disabled(value, style):
        # Our launcher at another path, or switched off in OpenCode: Connect rewrites it.
        return "older"
    return "current"


def _disabled(value, style: str) -> bool:
    """OpenCode keeps an entry with "enabled": false but does not start it."""
    return style == "opencode" and isinstance(value, dict) and value.get("enabled") is False


# --------------------------------------------------------------------------
# Safe file access
# --------------------------------------------------------------------------

def _within(path: str, bounds) -> bool:
    return any(path == b or path.startswith(b.rstrip(os.sep) + os.sep) for b in bounds)


def _check_dir(path: str, ctx, *, follow: bool = True) -> None:
    """The folder must be ours and not writable by others.

    A missing folder is created later inside its nearest existing ancestor, so
    that ancestor is checked instead (the walk stays inside the home and XDG
    config folders).  follow=False: the folder itself must not be a symlink."""
    bounds = (ctx.home, ctx.xdg)
    while True:
        try:
            st = os.stat(path) if follow else os.lstat(path)
            break
        except FileNotFoundError:
            parent = os.path.dirname(path)
            if path in bounds or parent == path or not _within(parent, bounds):
                return
            path = parent
        except OSError as exc:
            raise ConnectError(f"The folder {ctx.show(path)} cannot be used ({exc.strerror}).") from None
    show = ctx.show(path)
    if stat.S_ISLNK(st.st_mode):
        raise ConnectError(f"The folder {show} is a symbolic link.")
    if not stat.S_ISDIR(st.st_mode):
        raise ConnectError(f"{show} is not a folder.")
    if st.st_uid != _euid():
        raise ConnectError(f"The folder {show} belongs to another user.")
    if st.st_mode & 0o022:
        raise ConnectError(f"The folder {show} can be changed by other users.")


def _size_text(limit: int) -> str:
    if limit >= 1024 * 1024:
        return f"{limit // (1024 * 1024)} MB"
    return f"{max(1, limit // 1024)} KB"


def _read(path: str, limit: int, ctx, *, follow_dir: bool = True) -> tuple:
    """Bounded read of one of our own plain files: (text, stat) or (None, None) when absent."""
    show = ctx.show(path)
    _check_dir(os.path.dirname(path), ctx, follow=follow_dir)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ConnectError(
                f"{show} is a symbolic link. AI Monitor only changes plain files; "
                "please make the change by hand.") from None
        raise ConnectError(f"{show} cannot be read ({exc.strerror}).") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ConnectError(f"{show} is not a regular file.")
        if st.st_uid != _euid():
            raise ConnectError(f"{show} belongs to another user.")
        if st.st_mode & 0o022:
            raise ConnectError(f"{show} can be changed by other users.")
        too_big = ConnectError(f"{show} is too big (more than {_size_text(limit)}).")
        if st.st_size > limit:
            raise too_big
        chunks, size = [], 0
        while size <= limit:
            chunk = os.read(fd, limit + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        if size > limit:
            raise too_big
    except OSError as exc:
        raise ConnectError(f"{show} cannot be read ({exc.strerror}).") from None
    finally:
        os.close(fd)
    try:
        text = b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError:
        raise ConnectError(f"{show} is not UTF-8 text.") from None
    return text, st


def _same(st_now, st_old) -> bool:
    if st_old is None or st_now is None:
        return st_old is None and st_now is None
    return (st_now.st_ino, st_now.st_size, st_now.st_mtime_ns) == \
        (st_old.st_ino, st_old.st_size, st_old.st_mtime_ns)


def _recheck(path: str, st_old) -> None:
    _before_replace(path)
    try:
        st_now = os.lstat(path)
    except FileNotFoundError:
        st_now = None
    if not _same(st_now, st_old):
        raise _Busy()


def _fsync_dir(path: str) -> None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _backup_once(path: str, old_text: str, ctx) -> None:
    """<file>.ai-monitor.bak with the original content, created once, never overwritten.

    A backup that could not be written completely is removed again, so a
    truncated one never counts as "already there"."""
    bak = path + BAK_SUFFIX
    try:
        fd = os.open(bak, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except FileExistsError:
        return
    except OSError as exc:
        raise ConnectError(f"Cannot write the backup {ctx.show(bak)} ({exc.strerror}).") from None
    try:
        os.fchmod(fd, 0o600)
        data = old_text.encode("utf-8")
        while data:
            data = data[os.write(fd, data):]
        os.fsync(fd)
    except BaseException as exc:
        os.close(fd)
        fd = -1
        try:
            os.unlink(bak)
        except OSError:
            pass
        if isinstance(exc, OSError):
            raise ConnectError(f"Cannot write the backup {ctx.show(bak)} ({exc.strerror}).") from None
        raise
    finally:
        if fd >= 0:
            os.close(fd)


def _write(path: str, text: str, st_old, old_text, ctx, *, backup: bool = True, mode=None,
           follow_dir: bool = True) -> None:
    parent = os.path.dirname(path)
    if st_old is None:
        _check_dir(parent, ctx, follow=follow_dir)  # or its nearest existing ancestor
        old = os.umask(0o077)
        try:
            os.makedirs(parent, mode=0o700, exist_ok=True)
        except OSError as exc:
            raise ConnectError(f"Cannot create the folder {ctx.show(parent)} ({exc.strerror}).") from None
        finally:
            os.umask(old)
        _check_dir(parent, ctx, follow=follow_dir)
    if mode is None:
        mode = stat.S_IMODE(st_old.st_mode) if st_old is not None else 0o600
    if backup and st_old is not None:
        # Before the re-check, so re-check -> replace stays as short as possible.
        _backup_once(path, old_text, ctx)
    try:
        fd, tmp = tempfile.mkstemp(dir=parent, prefix="." + os.path.basename(path) + ".",
                                   suffix=".ai-monitor-tmp")
    except OSError as exc:
        raise ConnectError(f"Cannot write in {ctx.show(parent)} ({exc.strerror}).") from None
    try:
        with os.fdopen(fd, "wb") as fh:
            os.fchmod(fh.fileno(), mode)
            fh.write(text.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        _recheck(path, st_old)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(parent)


def _delete(path: str, st_old) -> None:
    _recheck(path, st_old)
    os.unlink(path)
    _fsync_dir(os.path.dirname(path))


def _edit(path: str, limit: int, ctx, transform) -> bool:
    """Read, transform, write back; one retry when another program wrote meanwhile."""
    for _attempt in range(2):
        text, st = _read(path, limit, ctx)
        result = transform(text)
        if result is None:
            return False
        try:
            if result is _DELETE:
                _delete(path, st)
            else:
                _write(path, result, st, text, ctx)
            return True
        except _Busy:
            continue
        except OSError as exc:
            raise ConnectError(f"Cannot change {ctx.show(path)} ({exc.strerror}).") from None
    raise ConnectError(f"{ctx.show(path)} is busy, try again in a moment.")


# --------------------------------------------------------------------------
# JSON as text spans
# --------------------------------------------------------------------------

_WS = " \t\n\r"
_DECODER = json.JSONDecoder()


class _Member:
    __slots__ = ("key", "lead_start", "key_start", "key_end", "val_start", "val_end")

    def __init__(self, *values):
        for name, value in zip(self.__slots__, values):
            setattr(self, name, value)


def _skip(text: str, i: int) -> int:
    n = len(text)
    while i < n and text[i] in _WS:
        i += 1
    return i


def _members(text: str, open_i: int) -> tuple:
    """Members of the object starting at text[open_i] == '{' and the index of its '}'."""
    members = []
    after = open_i + 1
    i = _skip(text, after)
    if text[i] == "}":
        return members, i
    while True:
        if text[i] != '"':
            raise ValueError("expected a key")
        key, key_end = json.decoder.scanstring(text, i + 1)
        j = _skip(text, key_end)
        if text[j] != ":":
            raise ValueError("expected ':'")
        val_start = _skip(text, j + 1)
        _value, val_end = _DECODER.raw_decode(text, val_start)
        members.append(_Member(key, after, i, key_end, val_start, val_end))
        i = _skip(text, val_end)
        if text[i] == ",":
            after = i + 1
            i = _skip(text, after)
            continue
        if text[i] == "}":
            return members, i
        raise ValueError("expected ',' or '}'")


def _line_indent(text: str, i: int) -> str:
    start = text.rfind("\n", 0, i) + 1
    end = start
    while end < len(text) and text[end] in " \t":
        end += 1
    return text[start:end]


def _fmt(value, unit, indent: str) -> str:
    dumped = (json.dumps(value, ensure_ascii=False) if unit is None
              else json.dumps(value, indent=unit, ensure_ascii=False).replace("\n", "\n" + indent))
    try:
        dumped.encode("utf-8")
    except UnicodeEncodeError:
        dumped = (json.dumps(value, ensure_ascii=True) if unit is None
                  else json.dumps(value, indent=unit, ensure_ascii=True).replace("\n", "\n" + indent))
    return dumped


def _insert(text: str, open_i: int, members: list, close_i: int, key: str, value, unit) -> str:
    key_text = json.dumps(key, ensure_ascii=False)
    if members:
        last = members[-1]
        lead = text[last.lead_start:last.key_start]
        colon = text[last.key_end:last.val_start]
        if "\n" in lead:
            indent = lead.rsplit("\n", 1)[1]
            val = _fmt(value, unit if unit is not None else "  ", indent)
        else:
            val = _fmt(value, None, "")
        return text[:last.val_end] + "," + lead + key_text + colon + val + text[last.val_end:]
    if unit is None:
        return text[:open_i + 1] + key_text + ": " + _fmt(value, None, "") + text[close_i:]
    outer = _line_indent(text, open_i)
    indent = outer + unit
    inner = "\n" + indent + key_text + ": " + _fmt(value, unit, indent) + "\n" + outer
    return text[:open_i + 1] + inner + text[close_i:]


def _remove(text: str, open_i: int, members: list, close_i: int, j: int) -> str:
    if len(members) == 1:
        return text[:open_i + 1] + text[close_i:]
    if j > 0:
        return text[:members[j - 1].val_end] + text[members[j].val_end:]
    return text[:members[0].key_start] + text[members[1].key_start:]


class _JsonDoc:
    """A validated JSON settings file and the spans that matter to us."""

    def __init__(self, text: str, key: str, show: str, entry_key: str = SERVER_NAME):
        try:
            root = json.loads(text)
        except (ValueError, RecursionError):
            raise ConnectError(
                f"{show} is not plain JSON (it may contain comments or a typing error). "
                "AI Monitor does not repair other apps' files.") from None
        if not isinstance(root, dict):
            raise ConnectError(f"{show} does not hold a JSON object. AI Monitor does not repair "
                               "other apps' files.")
        try:
            self.open_i = _skip(text, 0)
            self.top, self.close_i = _members(text, self.open_i)
            hits = [m for m in self.top if m.key == key]
            if len(hits) > 1:
                raise ConnectError(f'{show} has "{key}" more than once. Please fix it by hand.')
            self.container = hits[0] if hits else None
            self.inner = self.inner_close = self.ours = None
            if self.container is not None:
                if not isinstance(root[key], dict):
                    raise ConnectError(f'"{key}" in {show} is not a JSON object. AI Monitor does '
                                       "not repair other apps' files.")
                self.inner, self.inner_close = _members(text, self.container.val_start)
                ours = [m for m in self.inner if m.key == entry_key]
                if len(ours) > 1:
                    raise ConnectError(f'{show} has "{entry_key}" more than once. Please fix it by hand.')
                if ours:
                    self.ours = ours[0]
                    self.ours_value = root[key][entry_key]
        except (ValueError, IndexError, RecursionError):
            raise ConnectError(f"{show} could not be read as JSON.") from None
        self.text = text
        self.key = key
        self.root = root
        first = self.top[0] if self.top else None
        if first is None:
            self.unit = "  "
        else:
            lead = text[first.lead_start:first.key_start]
            self.unit = lead.rsplit("\n", 1)[1] if "\n" in lead else None
            if self.unit == "":
                self.unit = "  "

    def kind(self, style):
        return None if self.ours is None else _entry_kind(self.ours_value, style)


def _foreign_problem(spec, ctx, path) -> str:
    return (f'{ctx.show(path)} already has a different "{SERVER_NAME}" entry. '
            "Remove it by hand first, then connect again.")


def _config_problem(spec, ctx, path):
    """Problems that stop Connect before the JSON file is even read."""
    if spec["id"] == "opencode" and not os.path.lexists(path) and \
            os.path.lexists(os.path.join(os.path.dirname(path), "opencode.jsonc")):
        return (f"OpenCode uses {ctx.show(os.path.dirname(path))}/opencode.jsonc, which may "
                "contain comments. Please add AI Monitor by hand (see the guide).")
    return None


# --------------------------------------------------------------------------
# Our own files: undo journal and "what we created" state
# --------------------------------------------------------------------------

class _Data:
    """Undo journal + "what we created" state.

    Created before any agent file is touched: the data folder is prepared and
    validated (no symlink, a folder of ours, not writable by others) and both
    files are loaded, so a bad data folder stops a change before it starts."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.dir = self._prepare(ctx.data_dir)
        self.journal = self._load(JOURNAL_NAME, "actions")
        self.created = self._load(STATE_NAME, "files")

    @staticmethod
    def _prepare(directory):
        try:
            return store._prepare_data_dir(directory)
        except store.StoreError as exc:
            raise ConnectError(str(exc)) from None

    def _load(self, name, key):
        path = os.path.join(self.dir, name)
        text, _st = _read(path, DATA_MAX_BYTES, self.ctx, follow_dir=False)
        try:
            value = json.loads(text)[key] if text else None
        except (ValueError, TypeError, KeyError, RecursionError):
            value = None
        if key == "actions":
            return [a for a in value if isinstance(a, dict)][-JOURNAL_LIMIT:] if isinstance(value, list) else []
        return {k: v for k, v in value.items() if isinstance(v, dict)} if isinstance(value, dict) else {}

    def _save(self, name, payload):
        directory = self._prepare(self.dir)
        path = os.path.join(directory, name)
        text = json.dumps(payload, indent=1, ensure_ascii=False) + "\n"
        for _attempt in range(2):
            _old, st = _read(path, DATA_MAX_BYTES, self.ctx, follow_dir=False)
            try:
                _write(path, text, st, None, self.ctx, backup=False, mode=0o600, follow_dir=False)
                return
            except _Busy:
                continue
        raise ConnectError(f"{self.ctx.show(path)} is busy, try again in a moment.")

    def push(self, action):
        action["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.journal = (self.journal + [action])[-JOURNAL_LIMIT:]
        self._save(JOURNAL_NAME, {"version": 1, "actions": self.journal})

    def pop(self):
        self.journal = self.journal[:-1]
        self._save(JOURNAL_NAME, {"version": 1, "actions": self.journal})

    def file_state(self, path) -> dict:
        return dict(self.created.get(path, {}))

    def set_file_state(self, path, value: dict):
        value = {k: v for k, v in value.items() if v not in (None, False)}
        if value:
            self.created[path] = value
        elif path in self.created:
            del self.created[path]
        else:
            return
        self._save(STATE_NAME, {"version": 1, "files": self.created})


# --------------------------------------------------------------------------
# The four basic changes
# --------------------------------------------------------------------------

def _add_entry(spec, ctx, data) -> bool:
    path = ctx.path(spec["config"])
    problem = _config_problem(spec, ctx, path)
    if problem:
        raise ConnectError(problem)
    show, key, entry = ctx.show(path), spec["key"], _entry(spec["style"])
    flags = {}

    def transform(text):
        flags.clear()
        if text is None or not text.strip():
            flags.update(created_file=text is None, created_container=True)
            return json.dumps({key: {SERVER_NAME: entry}}, indent=2, ensure_ascii=False) + "\n"
        doc = _JsonDoc(text, key, show)
        if doc.container is None:
            flags.update(created_container=True)
            return _insert(text, doc.open_i, doc.top, doc.close_i, key, {SERVER_NAME: entry}, doc.unit)
        kind = doc.kind(spec["style"])
        if kind == "current":
            return None
        if kind == "foreign":
            raise ConnectError(_foreign_problem(spec, ctx, path))
        if kind == "older":
            flags.update(keep_state=True)
            m = doc.ours
            lead = text[m.lead_start:m.key_start]
            unit = doc.unit if "\n" in lead else None
            if unit is None and "\n" in lead:
                unit = "  "
            return text[:m.val_start] + _fmt(entry, unit, _line_indent(text, m.key_start)) + text[m.val_end:]
        return _insert(text, doc.container.val_start, doc.inner, doc.inner_close,
                       SERVER_NAME, entry, doc.unit)

    changed = _edit(path, spec["max"], ctx, transform)
    if changed and not flags.get("keep_state"):
        state = data.file_state(path)
        state["created_file"] = bool(flags.get("created_file"))
        state["created_container"] = bool(flags.get("created_container"))
        data.set_file_state(path, state)
    return changed


def _remove_entry(spec, ctx, data) -> bool:
    path = ctx.path(spec["config"])
    show, key = ctx.show(path), spec["key"]
    state = data.file_state(path)

    def transform(text):
        if text is None or not text.strip():
            return None
        doc = _JsonDoc(text, key, show)
        if doc.ours is None or doc.kind(spec["style"]) == "foreign":
            return None
        if state.get("created_container") and len(doc.inner) == 1:
            j = doc.top.index(doc.container)
            new = _remove(text, doc.open_i, doc.top, doc.close_i, j)
        else:
            j = doc.inner.index(doc.ours)
            new = _remove(text, doc.container.val_start, doc.inner, doc.inner_close, j)
        if state.get("created_file"):
            try:
                if json.loads(new) == {}:
                    return _DELETE
            except ValueError:
                pass
        return new

    changed = _edit(path, spec["max"], ctx, transform)
    if changed:
        state.pop("created_file", None)
        state.pop("created_container", None)
        data.set_file_state(path, state)
    return changed


def _find_block(text: str, show: str):
    starts, ends = text.count(RULE_START), text.count(RULE_END)
    if starts == 0 and ends == 0:
        return None
    s, e = text.find(RULE_START), text.find(RULE_END)
    if starts != 1 or ends != 1 or e < s:
        raise ConnectError(f"{show} has a damaged AI Monitor block (its start and end marks do "
                           "not match). Please fix it by hand.")
    return s, e + len(RULE_END)


def _add_rule(spec, ctx, data) -> bool:
    path = ctx.path(spec["rule"])
    show = ctx.show(path)
    flags = {}

    def transform(text):
        flags.clear()
        if text is None:
            flags.update(created_file=True, prefix="")
            return RULE_BLOCK + "\n"
        span = _find_block(text, show)
        if span is not None:
            s, e = span
            return None if text[s:e] == RULE_BLOCK else text[:s] + RULE_BLOCK + text[e:]
        if text == "" or text.endswith("\n\n"):
            prefix = ""
        elif text.endswith("\n"):
            prefix = "\n"
        else:
            prefix = "\n\n"
        flags.update(prefix=prefix)
        return text + prefix + RULE_BLOCK + "\n"

    changed = _edit(path, MAX_BYTES, ctx, transform)
    if changed and "prefix" in flags:
        state = data.file_state(path)
        state["created_file"] = bool(flags.get("created_file"))
        state["prefix"] = flags["prefix"]
        state["has_prefix"] = True
        data.set_file_state(path, state)
    return changed


def _remove_rule(spec, ctx, data) -> bool:
    path = ctx.path(spec["rule"])
    show = ctx.show(path)
    state = data.file_state(path)

    def transform(text):
        if text is None:
            return None
        span = _find_block(text, show)
        if span is None:
            return None
        s, end = span
        if text[end:end + 1] == "\n":
            end += 1
        start = s
        if state.get("has_prefix"):
            prefix = state.get("prefix", "")
            if isinstance(prefix, str) and text[:s].endswith(prefix):
                start = s - len(prefix)
        elif text[:s].endswith("\n\n"):
            start = s - 1
        new = text[:start] + text[end:]
        if new == "" and state.get("created_file"):
            return _DELETE
        return new

    changed = _edit(path, MAX_BYTES, ctx, transform)
    if changed:
        for k in ("created_file", "prefix", "has_prefix"):
            state.pop(k, None)
        data.set_file_state(path, state)
    return changed


def _add_permissions(spec, ctx, data) -> bool:
    perms_cfg = spec.get("perms_config")
    tools = list(spec.get("allow_tools") or ())
    if not perms_cfg or not tools:
        return False
    path = ctx.path(perms_cfg)
    show = ctx.show(path)
    flags = {}

    def transform(text):
        flags.clear()
        if text is None or not text.strip():
            flags.update(created_file=text is None, created_container=True,
                         created_allow=True, added_allow=list(tools), reset_state=True)
            return json.dumps({"permissions": {"allow": tools}}, indent=2, ensure_ascii=False) + "\n"
        doc = _JsonDoc(text, "permissions", show, entry_key="allow")
        if doc.container is None:
            flags.update(created_file=False, created_container=True,
                         created_allow=True, added_allow=list(tools), reset_state=True)
            return _insert(text, doc.open_i, doc.top, doc.close_i,
                           "permissions", {"allow": tools}, doc.unit)
        if doc.ours is None:
            flags.update(created_file=False, created_container=False,
                         created_allow=True, added_allow=list(tools), reset_state=True)
            return _insert(text, doc.container.val_start, doc.inner, doc.inner_close,
                           "allow", tools, doc.unit)
        if not isinstance(doc.ours_value, list):
            raise ConnectError(f'"permissions.allow" in {show} is not a JSON list. '
                               "AI Monitor does not repair other apps' files.")
        existing_strs = {x for x in doc.ours_value if isinstance(x, str)}
        missing = [t for t in tools if t not in existing_strs]
        if not missing:
            return None
        flags["added_allow"] = missing
        flags["existing_strs"] = existing_strs
        next_allow = list(doc.ours_value) + missing
        m = doc.ours
        lead = text[m.lead_start:m.key_start]
        unit = doc.unit if "\n" in lead else None
        if unit is None and "\n" in lead:
            unit = "  "
        return text[:m.val_start] + _fmt(next_allow, unit, _line_indent(text, m.key_start)) + text[m.val_end:]

    changed = _edit(path, MAX_BYTES, ctx, transform)
    if changed:
        state = data.file_state(path)
        if flags.get("reset_state"):
            state["created_file"] = bool(flags.get("created_file"))
            state["created_container"] = bool(flags.get("created_container"))
            state["created_allow"] = bool(flags.get("created_allow"))
            state["added_allow"] = list(flags.get("added_allow", []))
        else:
            raw_prev = state.get("added_allow")
            existing_strs = flags.get("existing_strs") or set()
            prev = ([x for x in raw_prev if isinstance(x, str) and x in existing_strs]
                    if isinstance(raw_prev, list) else [])
            if not prev:
                state["created_file"] = False
                state["created_container"] = False
                state["created_allow"] = False
            merged = list(prev)
            for item in flags.get("added_allow", []):
                if item not in merged:
                    merged.append(item)
            state["added_allow"] = merged if merged else None
        data.set_file_state(path, state)
    return changed


def _remove_permissions(spec, ctx, data) -> bool:
    perms_cfg = spec.get("perms_config")
    tools = list(spec.get("allow_tools") or ())
    if not perms_cfg or not tools:
        return False
    path = ctx.path(perms_cfg)
    show = ctx.show(path)
    state = data.file_state(path)
    tracked = state.get("added_allow")
    if not isinstance(tracked, list):
        return False
    to_remove = {x for x in tracked if isinstance(x, str)} & set(tools)
    if not to_remove:
        return False

    def transform(text):
        if text is None or not text.strip():
            return None
        doc = _JsonDoc(text, "permissions", show, entry_key="allow")
        if doc.ours is None:
            return None
        if not isinstance(doc.ours_value, list):
            raise ConnectError(f'"permissions.allow" in {show} is not a JSON list. '
                               "AI Monitor does not repair other apps' files.")
        remaining = [item for item in doc.ours_value
                     if not (isinstance(item, str) and item in to_remove)]
        if len(remaining) == len(doc.ours_value):
            return None
        if not remaining and state.get("created_allow"):
            if state.get("created_container") and len(doc.inner) == 1:
                j = doc.top.index(doc.container)
                new = _remove(text, doc.open_i, doc.top, doc.close_i, j)
            else:
                j = doc.inner.index(doc.ours)
                new = _remove(text, doc.container.val_start, doc.inner, doc.inner_close, j)
        else:
            m = doc.ours
            lead = text[m.lead_start:m.key_start]
            unit = doc.unit if "\n" in lead else None
            if unit is None and "\n" in lead:
                unit = "  "
            new = text[:m.val_start] + _fmt(remaining, unit, _line_indent(text, m.key_start)) + text[m.val_end:]
        if state.get("created_file"):
            try:
                if json.loads(new) == {}:
                    return _DELETE
            except ValueError:
                pass
        return new

    changed = _edit(path, MAX_BYTES, ctx, transform)
    for k in ("created_file", "created_container", "created_allow", "added_allow"):
        state.pop(k, None)
    data.set_file_state(path, state)
    return changed


# --------------------------------------------------------------------------
# Inspection
# --------------------------------------------------------------------------

def _json_state(spec, ctx):
    """(connected, problem) for an auto agent's MCP config."""
    path = ctx.path(spec["config"])
    problem = _config_problem(spec, ctx, path)
    if problem:
        return False, problem
    try:
        text, _st = _read(path, spec["max"], ctx)
        if text is None or not text.strip():
            return False, None
        doc = _JsonDoc(text, spec["key"], ctx.show(path))
    except ConnectError as exc:
        return False, str(exc)
    kind = doc.kind(spec["style"])
    if kind == "foreign":
        return False, _foreign_problem(spec, ctx, path)
    return kind is not None and not _disabled(doc.ours_value, spec["style"]), None


def _manual_state(spec, ctx):
    path = ctx.path(spec["config"])
    try:
        text, _st = _read(path, spec["max"], ctx)
    except ConnectError as exc:
        return False, str(exc)
    if not text:
        return False, None
    if spec["style"] == "json-manual":
        try:
            cursor = json.loads(text)
        except (ValueError, RecursionError):
            return False, None
        for seg in spec["key"].split("."):
            if not seg:
                continue
            if not isinstance(cursor, dict):
                return False, None
            cursor = cursor.get(seg)
        return isinstance(cursor, dict) and SERVER_NAME in cursor, None
    if spec["style"] == "toml":
        try:
            cursor = tomllib.loads(text)
        except (tomllib.TOMLDecodeError, RecursionError):
            return False, f"{ctx.show(path)} is not valid TOML."
        for seg in spec["key"].split("."):
            if not seg:
                continue
            if not isinstance(cursor, dict):
                return False, None
            cursor = cursor.get(seg)
        return isinstance(cursor, dict) and SERVER_NAME in cursor, None
    # YAML without a parser: an "ai-monitor:" key indented below a top-level "extensions:".
    inside = False
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].rstrip()
        if not stripped:
            continue
        if not line[0].isspace():
            inside = stripped == spec["key"] + ":"
            continue
        if inside and stripped.strip() in (SERVER_NAME + ":", f'"{SERVER_NAME}":', f"'{SERVER_NAME}':"):
            return True, None
    return False, None


def _rule_state(spec, ctx):
    if spec["rule"] is None:
        return False, None
    path = ctx.path(spec["rule"])
    try:
        text, _st = _read(path, MAX_BYTES, ctx)
        return (text is not None and _find_block(text, ctx.show(path)) is not None), None
    except ConnectError as exc:
        return False, str(exc)


def _detect_one(spec, ctx) -> dict:
    if spec["mode"] == "auto":
        connected, problem = _json_state(spec, ctx)
    else:
        connected, problem = _manual_state(spec, ctx)
    rule, rule_problem = _rule_state(spec, ctx)
    return {
        "id": spec["id"],
        "label": spec["label"],
        "mode": spec["mode"],
        "installed": _installed(spec, ctx),
        "connected": connected,
        "rule": rule,
        "config_path": ctx.path(spec["config"]),
        "rule_path": ctx.path(spec["rule"]),
        "problem": problem or rule_problem,
    }


def _rule_shared_in_use(spec, ctx) -> bool:
    """True when another connected agent reads the same rule file (or that is unknown)."""
    for other in _AGENTS:
        if other["id"] == spec["id"] or other["rule"] != spec["rule"] or other["mode"] != "auto":
            continue
        connected, problem = _json_state(other, ctx)
        if connected or problem:
            return True
    return False


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def detect(*, home=None) -> list:
    """Built-in agents plus any installed/connected dynamic Maprisma add-on agents. Reads only."""
    ctx = _Ctx(home)
    out = [_detect_one(spec, ctx) for spec in _AGENTS]
    for spec in _discover_dynamic_specs(ctx):
        det = _detect_one(spec, ctx)
        if det["installed"] or det["connected"]:
            out.append(det)
    return out


def list_analyzable_agents(
    *,
    home=None,
    xdg_config=None,
    allow_local_addons: bool = True,
    allow_system_addons: bool | None = None,
    trunc_out: list[bool] | None = None,
) -> list:
    """Built-in and dynamic add-on agents with install status and config/rule/data paths (read-only)."""
    ctx = _Ctx(home, xdg_config=xdg_config)
    builtin_ids = {spec["id"] for spec in _AGENTS}
    specs = list(_AGENTS) + list(
        _discover_dynamic_specs(
            ctx,
            allow_local=allow_local_addons,
            allow_system=allow_system_addons,
            trunc_out=trunc_out,
            allow_missing_root=True,
        )
    )
    out = []
    for spec in specs:
        out.append({
            "id": spec["id"],
            "label": spec["label"],
            "installed": _installed(spec, ctx),
            "is_addon": spec["id"] not in builtin_ids,
            "config_path": ctx.path(spec["config"]) if spec.get("config") else "",
            "config_key": spec.get("key") or "mcpServers",
            "config_style": spec.get("style") or "plain",
            "rule_path": ctx.path(spec["rule"]) if spec.get("rule") else None,
            "dirs": [p for p in (ctx.path(d) for d in spec.get("dirs", ())) if p],
        })
    return out


def is_known_agent_id(agent_id, *, home=None) -> bool:
    """Whether [agent_id] is a built-in agent or a trusted dynamic add-on (direct lookup)."""
    if not isinstance(agent_id, str) or not agent_id:
        return False
    if agent_id in AGENT_IDS:
        return True
    return _load_dynamic_spec_by_id(agent_id, _Ctx(home)) is not None


def known_agent_ids(*, home=None) -> tuple:
    """Built-in agent IDs plus any dynamically discovered Maprisma add-on IDs."""
    ctx = _Ctx(home)
    return AGENT_IDS + tuple(spec["id"] for spec in _discover_dynamic_specs(ctx))


def _do(spec, ctx, data, *, add_entry=False, add_rule=False, add_perms=False,
        remove_entry=False, remove_rule=False, remove_perms=False):
    """Apply the requested changes; returns (entry_changed, rule_changed, perms_changed, error, warning).

    error: the rule could not be added after the entry was changed.
    warning: our rule block or tool permissions could not be changed; the entry change
    happened anyway, so Disconnect always works even with a broken or symlinked file."""
    if spec["mode"] != "auto":
        raise ConnectError(f"{spec['label']} is connected by hand; AI Monitor does not change its files.")
    has_rule = spec["rule"] is not None
    has_perms = bool(spec.get("perms_config") and spec.get("allow_tools"))
    if add_rule and has_rule:
        # Check the rule file first so a broken rule file stops Connect before any change.
        rule_path = ctx.path(spec["rule"])
        text, _st = _read(rule_path, MAX_BYTES, ctx)
        if text is not None:
            _find_block(text, ctx.show(rule_path))
    entry_changed = rule_changed = perms_changed = False
    error = None
    warnings = []
    if add_entry:
        entry_changed = _add_entry(spec, ctx, data)
    elif remove_entry:
        entry_changed = _remove_entry(spec, ctx, data)
    if add_rule and has_rule:
        try:
            rule_changed = _add_rule(spec, ctx, data)
        except ConnectError as exc:
            if not entry_changed:
                raise
            error = exc
    elif remove_rule and has_rule and not _rule_shared_in_use(spec, ctx):
        try:
            rule_changed = _remove_rule(spec, ctx, data)
        except ConnectError as exc:
            warnings.append(
                f"The AI Monitor rule block was not removed: {exc} You can delete it by hand "
                "(the lines from the AI Monitor start mark to its end mark).")
    if add_perms and has_perms:
        try:
            perms_changed = _add_permissions(spec, ctx, data)
        except ConnectError as exc:
            warnings.append(
                f"Tool permissions were not added automatically: {exc} "
                f"{spec['label']} may ask for permission before logging a task.")
    elif remove_perms and has_perms:
        try:
            perms_changed = _remove_permissions(spec, ctx, data)
        except ConnectError as exc:
            warnings.append(f"The AI Monitor tool permissions were not removed: {exc}")
    warning = " ".join(warnings) if warnings else None
    return entry_changed, rule_changed, perms_changed, error, warning


def _finish(spec, ctx, data, action, entry_changed, rule_changed, perms_changed, error, warning):
    if entry_changed or rule_changed or perms_changed:
        try:
            rec = {"action": action, "agent": spec["id"],
                   "entry": entry_changed, "rule": rule_changed}
            if perms_changed:
                rec["perms"] = True
            data.push(rec)
        except ConnectError:
            pass  # the change itself is done; only Undo will not know about it
    if error is not None:
        part = "the rule could not be added" if action == "connect" else "the rule could not be removed"
        raise ConnectError(f"{spec['label']}: the server entry was changed, but {part}: {error}")
    result = _detect_one(spec, ctx)
    if warning:
        result["warning"] = warning
    return result


def connect(agent_id, *, with_rule=True, home=None) -> dict:
    """Add our MCP entry (and the rule block) for an auto agent; returns its detect() entry."""
    ctx = _Ctx(home)
    spec = _spec(agent_id, ctx)
    if spec["mode"] != "auto":
        raise ConnectError(f"{spec['label']} is connected by hand in this version. "
                           "Open the guide and follow the steps.")
    if not _installed(spec, ctx):
        raise ConnectError(f"{spec['label']} is not installed on this computer.")
    data = _Data(ctx)
    result = _do(spec, ctx, data, add_entry=True, add_rule=bool(with_rule), add_perms=True)
    return _finish(spec, ctx, data, "connect", *result)


def disconnect(agent_id, *, home=None) -> dict:
    """Remove our MCP entry and our rule block only; returns the agent's detect() entry.

    When the rule block cannot be removed safely, the entry is still removed and
    the result carries a readable "warning"."""
    ctx = _Ctx(home)
    spec = _spec(agent_id, ctx)
    if spec["mode"] != "auto":
        raise ConnectError(f"{spec['label']} was connected by hand. To disconnect it, delete the "
                           "AI Monitor lines from its files again (see the guide).")
    data = _Data(ctx)
    result = _do(spec, ctx, data, remove_entry=True, remove_rule=True, remove_perms=True)
    return _finish(spec, ctx, data, "disconnect", *result)


def undo(*, home=None):
    """Reverse the last connect/disconnect (the inverse change); None when there is nothing."""
    ctx = _Ctx(home)
    data = _Data(ctx)
    while data.journal:
        last = data.journal[-1]
        try:
            spec = _spec(last.get("agent"), ctx)
        except ConnectError:
            data.pop()
            continue
        if spec["mode"] != "auto":
            data.pop()  # never written by us: a damaged or hand-edited journal
            continue
        if last.get("action") == "connect":
            changed = _do(spec, ctx, data, remove_entry=bool(last.get("entry")),
                          remove_rule=bool(last.get("rule")),
                          remove_perms=bool(last.get("perms")))
        elif last.get("action") == "disconnect":
            changed = _do(spec, ctx, data, add_entry=bool(last.get("entry")),
                          add_rule=bool(last.get("rule")),
                          add_perms=bool(last.get("perms")))
        else:
            data.pop()
            continue
        _entry_changed, _rule_changed, _perms_changed, error, warning = changed
        if error is not None:
            raise ConnectError(f"Undo for {spec['label']} was only partly done: {error}")
        data.pop()
        result = _detect_one(spec, ctx)
        result["undone"] = last["action"]
        if warning:
            result["warning"] = warning
        return result
    return None


def guide(agent_id, *, home=None) -> dict:
    """Plain-language help: manual steps for Codex/Goose/manual add-ons, 'what Connect changes' for auto."""
    ctx = _Ctx(home)
    spec = _spec(agent_id, ctx)
    config = ctx.path(spec["config"])
    rule = ctx.path(spec["rule"])
    cmd = server_command()[0]
    label = spec["label"]
    if spec["style"] == "toml":
        snippet = (f"[{spec['key']}.{SERVER_NAME}]\n"
                   f"command = {json.dumps(cmd, ensure_ascii=False)}\n"
                   "args = []\n")
        steps = [
            f"Open the file {config} in a text editor. If it does not exist yet, create it. "
            "The folder name starts with a dot, so your file manager may hide it.",
            "Copy the settings below, paste them at the end of the file and save it.",
        ]
        if rule is not None:
            steps.append(
                f"Open the file {rule} (create it if it does not exist yet), paste the rule text "
                "at the end and save it."
            )
        steps.append(
            f"Close {label} and start it again. From now on it writes a short note to AI Monitor "
            "for each task."
        )
        steps.append(
            "To disconnect later, delete the pasted lines from both files again."
            if rule is not None
            else "To disconnect later, delete the pasted lines from the file again."
        )
        return {"title": f"Connect {label} to AI Monitor", "steps": steps,
                "config_snippet": snippet, "rule_text": RULE_BLOCK if rule is not None else ""}
    if spec["style"] == "yaml":
        if spec["key"] == "extensions":
            snippet = ("extensions:\n"
                       f"  {SERVER_NAME}:\n"
                       "    enabled: true\n"
                       "    type: stdio\n"
                       f"    name: {SERVER_NAME}\n"
                       f"    cmd: {json.dumps(cmd, ensure_ascii=False)}\n"
                       "    args: []\n"
                       "    envs: {}\n"
                       "    timeout: 300\n")
        else:
            snippet = (f"{spec['key']}:\n"
                       f"  {SERVER_NAME}:\n"
                       f"    command: {json.dumps(cmd, ensure_ascii=False)}\n"
                       "    args: []\n")
        steps = [
            f"Open the file {config} in a text editor. If it does not exist yet, create it. "
            "The folder name starts with a dot, so your file manager may hide it.",
            f"If the file already has a line that says {spec['key']}:, paste the settings below "
            "without their first line, directly under that line. Otherwise paste all of them "
            "at the end of the file.",
            "Keep the spaces at the start of each line exactly as they are, then save the file.",
        ]
        if rule is not None:
            steps.append(
                f"Open the file {rule} (create it if it does not exist yet), paste the rule text "
                "at the end and save it."
            )
        steps.append(
            f"Close {label} and start it again. From now on it writes a short note to AI Monitor "
            "for each task."
        )
        steps.append(
            "To disconnect later, delete the pasted lines from both files again."
            if rule is not None
            else "To disconnect later, delete the pasted lines from the file again."
        )
        return {"title": f"Connect {label} to AI Monitor", "steps": steps,
                "config_snippet": snippet, "rule_text": RULE_BLOCK if rule is not None else ""}
    if spec["style"] == "json-manual":
        nested = {SERVER_NAME: _entry("plain")}
        for seg in reversed(spec["key"].split(".")):
            if seg:
                nested = {seg: nested}
        snippet = json.dumps(nested, indent=2, ensure_ascii=False) + "\n"
        return {
            "title": f"Connect {label} to AI Monitor",
            "steps": [
                f'Open the file {config} in a text editor and add the "{SERVER_NAME}" entry under "{spec["key"]}".',
                f"Close {label} and start it again. From now on it writes a short note to AI Monitor for each task.",
                f'To disconnect later, remove the "{SERVER_NAME}" entry again.',
            ],
            "config_snippet": snippet,
            "rule_text": "",
        }
    snippet = json.dumps({spec["key"]: {SERVER_NAME: _entry(spec["style"])}},
                         indent=2, ensure_ascii=False) + "\n"
    where = f'Connect adds an entry named "{SERVER_NAME}" to the "{spec["key"]}" section of {config}'
    if rule is None:
        # LM Studio: no rule file; the server's own start-up instructions tell it what to do.
        sentence = (where + ", and Disconnect removes it again; no rule file is needed because "
                    f"AI Monitor tells {label} what to do when it starts.")
        rule_text = ""
    else:
        shared = [a["label"] for a in _AGENTS if a["rule"] == spec["rule"] and a["id"] != spec["id"]]
        also = f" (a file that {shared[0]} reads too)" if shared else ""
        perms_path = ctx.path(spec.get("perms_config")) if spec.get("perms_config") else None
        if perms_path and spec.get("allow_tools"):
            sentence = (where + f", allows the four write-only AI Monitor tools in {perms_path} so "
                        f"{label} can log work without prompting each time, and adds a short AI Monitor "
                        f"rule block to {rule}{also}. Disconnect removes all three again without touching "
                        "anything else in these files.")
        else:
            sentence = (where + f" and a short AI Monitor rule block to {rule}{also}, and Disconnect "
                        "removes both again without touching anything else in these files.")
        rule_text = RULE_BLOCK
    return {"title": f"What Connect changes for {label}", "steps": [sentence],
            "config_snippet": snippet, "rule_text": rule_text}
