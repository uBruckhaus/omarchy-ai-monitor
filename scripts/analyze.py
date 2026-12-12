"""AI Journal read-only setup analyzer (Rules, Skills, MCP servers).

Statically inspects the user's own AI assistant rules, skills (SKILL.md), and
MCP server configurations to explain what each assistant loads on startup, what
is inside each skill/rule/MCP, and its estimated token overhead.

Security & privacy guarantees:
- Python 3 standard library only. Zero network, zero subprocesses.
- Never spawns third-party MCP servers or executes skill scripts.
- Strictly bounded file sizes and entry counts.
- Never reads or returns MCP env values, HTTP headers, or URL credentials/queries;
  only env key names and remote hostnames are reported.
- Every user-visible text snippet passes through store.redact_secrets() and
  plain-text sanitization.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tomllib
from urllib.parse import urlsplit

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import connect as connect_module  # noqa: E402
import store as store_module  # noqa: E402

__all__ = ["analyze_setup", "estimate_tokens"]

MAX_RULE_BYTES = 256 * 1024
MAX_SKILL_BYTES = 256 * 1024
MAX_CONFIG_BYTES = 1024 * 1024
MAX_CLAUDE_JSON_BYTES = 8 * 1024 * 1024

MAX_RULES = 20
MAX_SKILLS = 120
MAX_SKILL_VISITS_PER_ROOT = MAX_SKILLS * 2
MAX_SYMLINK_HOPS = 16
MAX_MCPS = 60
MAX_HEADINGS = 10
MAX_TIPS = 12
MAX_ENV_KEYS = 12
MCP_EST_TOKENS_PER_SERVER = 1500

_FM_KV_RE = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,59}$")
_YAML_LINE_SPLIT_RE = re.compile(r"\r\n|\n|\r")


def estimate_tokens(text: str | None) -> int:
    """Rough ~4 chars/token estimate for plain-language context weight."""
    if not isinstance(text, str) or not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _euid() -> int:
    return os.geteuid()


def _home_dir(home: str | None = None) -> str:
    return os.path.realpath(home or os.path.expanduser("~"))


def _xdg_config(home: str) -> str:
    raw = os.environ.get("XDG_CONFIG_HOME")
    if raw and os.path.isabs(raw):
        return raw
    return os.path.join(home, ".config")


def _clean_plain(text, cap: int = 240) -> str:
    return store_module.sanitize_text(text, cap, multiline=False)


_DISALLOWED_SYSTEM_ROOTS = (
    "/proc",
    "/sys",
    "/dev",
    "/etc",
    "/usr",
    "/var",
    "/boot",
    "/run",
    "/root",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
)


def _is_disallowed_system_path(real_path: str) -> bool:
    for root in _DISALLOWED_SYSTEM_ROOTS:
        if real_path == root or real_path.startswith(root + os.sep):
            return True
    return False


def _is_within(path: str, allowed_roots: tuple[str, ...]) -> bool:
    rp = os.path.realpath(path)
    for root in allowed_roots:
        rr = os.path.realpath(root)
        if rp == rr or rp.startswith(rr + os.sep):
            return True
    return False


def _is_trusted_dir_stat(st: os.stat_result, uid: int) -> bool:
    if not stat.S_ISDIR(st.st_mode):
        return False
    if st.st_uid not in (uid, 0):
        return False
    if (st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)) and not (st.st_mode & stat.S_ISVTX):
        return False
    return True


def _is_within_canonical(canonical: str, allowed_roots: tuple[str, ...]) -> bool:
    for root in allowed_roots:
        if not root:
            continue
        rr = root.rstrip(os.sep) or os.sep
        if canonical == rr or canonical.startswith(rr + os.sep):
            return True
    return False


def _read_fd_bounded(fd: int, max_bytes: int) -> str | None:
    try:
        st = os.fstat(fd)
        if st.st_size > max_bytes:
            return None
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, max_bytes - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
    except OSError:
        return None
    return b"".join(chunks).decode("utf-8", errors="replace")


def _resolve_trusted_anchor(path: str) -> str | None:
    """Resolve an anchor directory (`home` or `xdg_config`) through the trusted hop-by-hop walker."""
    if not path or not os.path.isabs(path) or "\x00" in path:
        return None
    uid = _euid()
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0) | os.O_CLOEXEC
    pending = [p for p in path.split(os.sep) if p and p != "."]
    resolved_parts: list[str] = []
    hops = 0
    try:
        fd_stack = [os.open(os.sep, dir_flags)]
    except OSError:
        return None

    def close_stack():
        while fd_stack:
            os.close(fd_stack.pop())

    try:
        while pending:
            part = pending.pop(0)
            if part == "..":
                if len(fd_stack) > 1:
                    os.close(fd_stack.pop())
                    resolved_parts.pop()
                continue
            parent_fd = fd_stack[-1]
            try:
                lst = os.lstat(part, dir_fd=parent_fd)
            except OSError:
                close_stack()
                return None
            if stat.S_ISLNK(lst.st_mode):
                if lst.st_uid not in (uid, 0):
                    close_stack()
                    return None
                hops += 1
                if hops > MAX_SYMLINK_HOPS:
                    close_stack()
                    return None
                try:
                    link_target = os.readlink(part, dir_fd=parent_fd)
                except OSError:
                    close_stack()
                    return None
                if not link_target or "\x00" in link_target:
                    close_stack()
                    return None
                link_parts = [p for p in link_target.split(os.sep) if p and p != "."]
                if os.path.isabs(link_target):
                    while len(fd_stack) > 1:
                        os.close(fd_stack.pop())
                    resolved_parts.clear()
                pending = link_parts + pending
                continue
            if not stat.S_ISDIR(lst.st_mode):
                close_stack()
                return None
            next_canonical = os.sep + os.sep.join(resolved_parts + [part])
            if _is_disallowed_system_path(next_canonical):
                close_stack()
                return None
            try:
                nxt_fd = os.open(part, dir_flags, dir_fd=parent_fd)
            except OSError:
                close_stack()
                return None
            try:
                st = os.fstat(nxt_fd)
            except OSError:
                os.close(nxt_fd)
                close_stack()
                return None
            if st.st_dev != lst.st_dev or st.st_ino != lst.st_ino or not _is_trusted_dir_stat(st, uid):
                os.close(nxt_fd)
                close_stack()
                return None
            fd_stack.append(nxt_fd)
            resolved_parts.append(part)
        canonical = os.sep + os.sep.join(resolved_parts) if resolved_parts else os.sep
        close_stack()
        if canonical == os.sep or _is_disallowed_system_path(canonical):
            return None
        return canonical
    except Exception:
        close_stack()
        raise


def _open_trusted_path(
    path: str,
    *,
    expect_dir: bool,
    allowed_roots: tuple[str, ...],
    start_fd: int | None = None,
    start_canonical: str | None = None,
) -> tuple[int, str] | None:
    """Walk [path] from `/` (or pinned [start_fd]) validating every directory and symlink hop.

    Returns `(opened_fd, canonical_path)` on success, or `None` if any ancestor is
    writable by another account, any symlink is owned by an untrusted UID, or the
    resolved target fails system-path / ownership / regular-file policy.
    """
    if not path or "\x00" in path or not allowed_roots:
        return None
    if start_fd is None and not os.path.isabs(path):
        return None
    uid = _euid()
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0) | os.O_CLOEXEC
    file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK | os.O_CLOEXEC

    pending = [p for p in path.split(os.sep) if p and p != "."]
    hops = 0

    if start_fd is not None and start_canonical and not os.path.isabs(path):
        try:
            cur_fd = os.dup(start_fd)
        except OSError:
            return None
        resolved_parts = [p for p in start_canonical.split(os.sep) if p and p != "."]
        # Build stack with only the pinned anchor; `..` from relative path cannot escape anchor.
        fd_stack: list[int] = [cur_fd]
        anchor_depth = len(resolved_parts)
    else:
        try:
            cur_fd = os.open(os.sep, dir_flags)
        except OSError:
            return None
        resolved_parts = []
        fd_stack = [cur_fd]
        anchor_depth = 0

    def close_stack():
        while fd_stack:
            os.close(fd_stack.pop())

    def reset_to_root() -> bool:
        nonlocal anchor_depth
        close_stack()
        resolved_parts.clear()
        anchor_depth = 0
        try:
            fd_stack.append(os.open(os.sep, dir_flags))
            return True
        except OSError:
            return False

    try:
        while pending:
            part = pending.pop(0)
            if part == "..":
                if len(fd_stack) > 1:
                    os.close(fd_stack.pop())
                    resolved_parts.pop()
                elif anchor_depth > 0:
                    # Never drop the pinned descriptor anchor via relative `..`.
                    close_stack()
                    return None
                continue

            is_last = not pending
            parent_fd = fd_stack[-1]

            try:
                lst = os.lstat(part, dir_fd=parent_fd)
            except OSError:
                close_stack()
                return None

            if stat.S_ISLNK(lst.st_mode):
                if lst.st_uid not in (uid, 0):
                    close_stack()
                    return None
                hops += 1
                if hops > MAX_SYMLINK_HOPS:
                    close_stack()
                    return None
                try:
                    link_target = os.readlink(part, dir_fd=parent_fd)
                except OSError:
                    close_stack()
                    return None
                if not link_target or "\x00" in link_target:
                    close_stack()
                    return None
                link_parts = [p for p in link_target.split(os.sep) if p and p != "."]
                if os.path.isabs(link_target):
                    if not reset_to_root():
                        return None
                pending = link_parts + pending
                continue

            if not is_last or expect_dir:
                if not stat.S_ISDIR(lst.st_mode):
                    close_stack()
                    return None
                next_canonical = os.sep + os.sep.join(resolved_parts + [part])
                if _is_disallowed_system_path(next_canonical):
                    close_stack()
                    return None
                try:
                    nxt_fd = os.open(part, dir_flags, dir_fd=parent_fd)
                except OSError:
                    close_stack()
                    return None
                try:
                    st = os.fstat(nxt_fd)
                except OSError:
                    os.close(nxt_fd)
                    close_stack()
                    return None
                if st.st_dev != lst.st_dev or st.st_ino != lst.st_ino or not _is_trusted_dir_stat(st, uid):
                    os.close(nxt_fd)
                    close_stack()
                    return None
                fd_stack.append(nxt_fd)
                resolved_parts.append(part)
                if is_last:
                    canonical = next_canonical
                    within_home = _is_within_canonical(canonical, allowed_roots)
                    if not within_home and (uid <= 0 or st.st_uid != uid):
                        close_stack()
                        return None
                    res_fd = fd_stack.pop()
                    close_stack()
                    return res_fd, canonical
            else:
                # Reject non-regular files (devices, FIFOs, sockets) and system paths BEFORE calling open().
                if not stat.S_ISREG(lst.st_mode):
                    close_stack()
                    return None
                canonical = os.sep + os.sep.join(resolved_parts + [part])
                if _is_disallowed_system_path(canonical):
                    close_stack()
                    return None
                try:
                    file_fd = os.open(part, file_flags, dir_fd=parent_fd)
                except OSError:
                    close_stack()
                    return None
                try:
                    st = os.fstat(file_fd)
                except OSError:
                    os.close(file_fd)
                    close_stack()
                    return None
                within_home = _is_within_canonical(canonical, allowed_roots)
                ok = (
                    st.st_dev == lst.st_dev
                    and st.st_ino == lst.st_ino
                    and stat.S_ISREG(st.st_mode)
                    and not (st.st_mode & (stat.S_IWGRP | stat.S_IWOTH))
                    and (
                        (within_home and st.st_uid in (uid, 0))
                        or (not within_home and uid > 0 and st.st_uid == uid)
                    )
                )
                close_stack()
                if not ok:
                    os.close(file_fd)
                    return None
                return file_fd, canonical

        # If path ended in '..' and we expect a directory, validate the descriptor left on the stack.
        if expect_dir and fd_stack and resolved_parts:
            canonical = os.sep + os.sep.join(resolved_parts)
            if not _is_disallowed_system_path(canonical):
                top_fd = fd_stack[-1]
                try:
                    st = os.fstat(top_fd)
                except OSError:
                    close_stack()
                    return None
                within_home = _is_within_canonical(canonical, allowed_roots)
                if _is_trusted_dir_stat(st, uid) and (within_home or (uid > 0 and st.st_uid == uid)):
                    res_fd = fd_stack.pop()
                    close_stack()
                    return res_fd, canonical
        close_stack()
        return None
    except Exception:
        close_stack()
        raise


def _read_safe_text_with_path(
    path: str,
    max_bytes: int,
    *,
    allowed_roots: tuple[str, ...],
    start_fd: int | None = None,
    start_canonical: str | None = None,
) -> tuple[str, str] | None:
    """Read a regular UTF-8 file safely, returning `(text, canonical_path)`."""
    opened = _open_trusted_path(
        path,
        expect_dir=False,
        allowed_roots=allowed_roots,
        start_fd=start_fd,
        start_canonical=start_canonical,
    )
    if opened is None:
        return None
    fd, canonical = opened
    try:
        text = _read_fd_bounded(fd, max_bytes)
    finally:
        os.close(fd)
    if text is None:
        return None
    return text, canonical


def _read_safe_text(path: str, max_bytes: int, *, allowed_roots: tuple[str, ...]) -> str | None:
    """Read a regular UTF-8 file safely with hop-by-hop trusted path validation."""
    res = _read_safe_text_with_path(path, max_bytes, allowed_roots=allowed_roots)
    return res[0] if res is not None else None


def _parse_markdown_heading(line: str) -> str | None:
    """Linear O(n) ATX heading parser (1-3 '#' with up to 3 leading spaces, no regex backtracking)."""
    n = len(line)
    i = 0
    while i < n and i < 3 and line[i] == " ":
        i += 1
    hashes = 0
    while i < n and line[i] == "#" and hashes < 4:
        hashes += 1
        i += 1
    if hashes < 1 or hashes > 3 or i >= n or line[i] not in (" ", "\t"):
        return None
    text = line[i:].strip(" \t")
    if not text:
        return None
    # Strip optional ATX closing sequence of '#' preceded by space/tab (or all '#').
    end = len(text)
    while end > 0 and text[end - 1] == "#":
        end -= 1
    if end == 0:
        return None
    if end < len(text) and text[end - 1] in (" ", "\t"):
        text = text[:end].rstrip(" \t")
    return text or None


def _extract_headings(body: str) -> list[str]:
    out: list[str] = []
    in_fence = False
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        heading = _parse_markdown_heading(line)
        if heading:
            cleaned = _clean_plain(heading, 90)
            if cleaned:
                out.append(cleaned)
                if len(out) >= MAX_HEADINGS:
                    break
    return out


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Minimal linear-time YAML-like frontmatter parser (no regex backtracking or external deps)."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip(" \t\r\n") != "---":
        return {}, text
    end_idx = -1
    for i in range(1, len(lines)):
        if lines[i].rstrip(" \t\r\n") == "---":
            end_idx = i
            break
    if end_idx < 0:
        return {}, text
    fm_lines = lines[1:end_idx]
    body = "".join(lines[end_idx + 1 :])
    meta: dict[str, str] = {}
    current_key: str | None = None
    buf: list[str] = []

    def flush():
        if current_key is not None:
            meta[current_key] = " ".join(x.strip() for x in buf if x.strip()).strip()

    for raw_line in fm_lines:
        line = raw_line.rstrip("\r\n")
        if current_key is not None and (line.startswith("  ") or line.startswith("\t")):
            buf.append(line.strip())
            continue
        kv = _FM_KV_RE.match(line)
        if kv:
            flush()
            current_key = kv.group(1).lower()
            val = kv.group(2).strip()
            if val in ("|", ">", "|-", ">-"):
                buf = []
            else:
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                buf = [val]
        else:
            flush()
            current_key = None
            buf = []
    flush()
    return meta, body


def _display_path(path: str, home: str) -> str:
    if path == home:
        return "~"
    if path.startswith(home + os.sep):
        return "~/" + path[len(home) + 1:]
    return path


def _scan_rules(
    home: str,
    xdg: str,
    discovered_agents: list[dict],
    *,
    allowed_roots: tuple[str, ...],
) -> list[dict]:
    candidates = []
    if home:
        candidates.extend([
            ("Claude Code", ["Claude Code"], os.path.join(home, ".claude", "CLAUDE.md")),
            ("Antigravity & Gemini", ["Antigravity", "Gemini CLI"], os.path.join(home, ".gemini", "GEMINI.md")),
            ("Copilot CLI", ["Copilot CLI"], os.path.join(home, ".copilot", "copilot-instructions.md")),
            ("Codex", ["Codex"], os.path.join(home, ".codex", "AGENTS.md")),
            ("Pi", ["Pi"], os.path.join(home, ".pi", "agent", "AGENTS.md")),
        ])
    if xdg:
        candidates.extend([
            ("OpenCode", ["OpenCode"], os.path.join(xdg, "opencode", "AGENTS.md")),
            ("Goose", ["Goose"], os.path.join(xdg, "goose", ".goosehints")),
        ])
    for a in discovered_agents:
        if not a.get("is_addon"):
            continue
        label = a["label"]
        if a.get("rule_path"):
            candidates.append((label, [label], a["rule_path"]))
        for d in a.get("dirs", ()):
            candidates.append((label, [label], os.path.join(d, "AGENTS.md")))
    by_real: dict[str, dict] = {}
    for label, agents, path in candidates:
        read_res = _read_safe_text_with_path(path, MAX_RULE_BYTES, allowed_roots=allowed_roots)
        if read_res is None:
            continue
        text, rp = read_res
        if rp in by_real:
            existing = by_real[rp]
            for a in agents:
                if a not in existing["agents"]:
                    existing["agents"].append(a)
            continue
        if len(by_real) >= MAX_RULES:
            continue
        lines = text.count("\n") + (1 if text else 0)
        tokens = estimate_tokens(text)
        headings = _extract_headings(text)
        level = "heavy" if lines > 200 or tokens > 3000 else ("moderate" if lines > 80 or tokens > 1000 else "light")
        opaque_id = hashlib.sha256(os.fsencode(rp)).hexdigest()[:16]
        by_real[rp] = {
            "id": opaque_id,
            "name": _clean_plain(os.path.basename(path), 60),
            "label": _clean_plain(label, 60),
            "agents": list(agents),
            "path": _clean_plain(_display_path(path, home), 200),
            "lines": lines,
            "always_tokens": tokens,
            "level": level,
            "headings": headings,
        }
    rules = list(by_real.values())
    rules.sort(key=lambda r: (-r["always_tokens"], r["label"]))
    return rules


def _scan_skills(
    home: str,
    xdg: str,
    discovered_agents: list[dict],
    *,
    allowed_roots: tuple[str, ...],
) -> list[dict]:
    roots = []
    if home:
        roots.extend([
            ("Shared", os.path.join(home, ".agents", "skills")),
            ("Claude Code", os.path.join(home, ".claude", "skills")),
            ("Antigravity", os.path.join(home, ".gemini", "config", "skills")),
            ("Antigravity", os.path.join(home, ".gemini", "antigravity-cli", "skills")),
            ("Gemini CLI", os.path.join(home, ".gemini", "skills")),
            ("Copilot CLI", os.path.join(home, ".copilot", "skills")),
            ("Codex", os.path.join(home, ".codex", "skills")),
            ("Pi", os.path.join(home, ".pi", "agent", "skills")),
            ("Cursor", os.path.join(home, ".cursor", "skills")),
            ("Windsurf", os.path.join(home, ".codeium", "windsurf", "skills")),
        ])
    if xdg:
        roots.extend([
            ("OpenCode", os.path.join(xdg, "opencode", "skills")),
            ("Goose", os.path.join(xdg, "goose", "skills")),
        ])
    for a in discovered_agents:
        if not a.get("is_addon"):
            continue
        for d in a.get("dirs", ()):
            roots.append((a["label"], os.path.join(d, "skills")))
    by_real: dict[str, dict] = {}
    name_to_reals: dict[str, set[str]] = {}

    for agent_label, root in roots:
        opened_root = _open_trusted_path(root, expect_dir=True, allowed_roots=allowed_roots)
        if opened_root is None:
            continue
        root_fd, canonical_root = opened_root
        entries: list[str] = []
        visits = 0
        try:
            try:
                with os.scandir(root_fd) as it:
                    for de in it:
                        if visits >= MAX_SKILL_VISITS_PER_ROOT:
                            break
                        visits += 1
                        if not de.name.startswith("."):
                            entries.append(de.name)
            except OSError:
                continue
            entries.sort()
            for entry in entries[: MAX_SKILLS * 2]:
                try:
                    entry_lst = os.lstat(entry, dir_fd=root_fd)
                except OSError:
                    continue
                if stat.S_ISLNK(entry_lst.st_mode):
                    if entry_lst.st_uid not in (_euid(), 0):
                        continue
                    try:
                        link_target = os.readlink(entry, dir_fd=root_fd)
                    except OSError:
                        continue
                    if not link_target or "\x00" in link_target:
                        continue
                    resolved_target = (
                        link_target
                        if os.path.isabs(link_target)
                        else os.path.join(canonical_root, link_target)
                    )
                    opened_skill = _open_trusted_path(
                        resolved_target,
                        expect_dir=True,
                        allowed_roots=allowed_roots,
                    )
                else:
                    opened_skill = _open_trusted_path(
                        entry,
                        expect_dir=True,
                        allowed_roots=allowed_roots,
                        start_fd=root_fd,
                        start_canonical=canonical_root,
                    )
                if opened_skill is None:
                    continue
                skill_fd, real_dir = opened_skill
                try:
                    if real_dir in by_real:
                        if agent_label not in by_real[real_dir]["agents"]:
                            by_real[real_dir]["agents"].append(agent_label)
                        continue
                    if len(by_real) >= MAX_SKILLS:
                        continue
                    read_res = _read_safe_text_with_path(
                        "SKILL.md",
                        MAX_SKILL_BYTES,
                        allowed_roots=allowed_roots,
                        start_fd=skill_fd,
                        start_canonical=real_dir,
                    )
                    if read_res is None:
                        continue
                    text, _ = read_res
                    meta, body = _parse_frontmatter(text)
                    raw_name = meta.get("name") or entry
                    raw_desc = meta.get("description") or ""
                    # Estimate always-on tokens BEFORE display truncation so oversized descriptions are caught.
                    always_tokens = estimate_tokens(raw_name + "\n" + raw_desc) + 12
                    ondemand_tokens = estimate_tokens(body)
                    name = _clean_plain(raw_name, 60) or _clean_plain(entry, 60)
                    desc = _clean_plain(raw_desc, 300)
                    extras: list[str] = []
                    for sub in ("scripts", "references", "assets"):
                        try:
                            if stat.S_ISDIR(os.lstat(sub, dir_fd=skill_fd).st_mode):
                                extras.append(sub)
                        except OSError:
                            pass
                    headings = _extract_headings(body)
                    level = "heavy" if always_tokens > 140 else ("moderate" if always_tokens > 85 else "light")
                    item = {
                        "id": _clean_plain(name.lower() + ":" + os.path.basename(real_dir), 80),
                        "name": name,
                        "description": desc,
                        "agents": [agent_label],
                        "path": _clean_plain(_display_path(real_dir, home), 200),
                        "always_tokens": always_tokens,
                        "ondemand_tokens": ondemand_tokens,
                        "level": level,
                        "extras": extras,
                        "headings": headings,
                        "shadowed": False,
                    }
                    by_real[real_dir] = item
                    name_to_reals.setdefault(name.lower(), set()).add(real_dir)
                finally:
                    os.close(skill_fd)
        finally:
            os.close(root_fd)

    for reals in name_to_reals.values():
        if len(reals) > 1:
            for rd in reals:
                by_real[rd]["shadowed"] = True

    skills = list(by_real.values())
    skills.sort(key=lambda s: (-s["always_tokens"], s["name"].lower()))
    return skills


def _remote_host(url: str) -> str:
    try:
        parsed = urlsplit(url.strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return ""
        port = parsed.port
    except ValueError:
        return ""
    host = parsed.hostname
    if port:
        return f"{parsed.scheme}://{host}:{port}"
    return f"{parsed.scheme}://{host}"


def _command_exists(cmd: str) -> bool | None:
    if not cmd:
        return None
    if os.path.isabs(cmd) or os.sep in cmd:
        expanded = os.path.expanduser(cmd)
        return os.path.isfile(expanded) and os.access(expanded, os.X_OK)
    return shutil.which(cmd) is not None


def _parse_mcp_entry(name: str, cfg: dict, agent_label: str, home: str) -> dict | None:
    if not isinstance(name, str) or not name.strip() or not isinstance(cfg, dict):
        return None
    if cfg.get("enabled") is False or cfg.get("disabled") is True:
        return None
    clean_name = _clean_plain(name, 60)
    if not clean_name:
        return None
    url = cfg.get("url") or cfg.get("serverUrl") or cfg.get("httpUrl")
    cmd_raw = cfg.get("command")
    if isinstance(cmd_raw, list) and cmd_raw and isinstance(cmd_raw[0], str):
        cmd_str = cmd_raw[0].strip()
    elif isinstance(cmd_raw, str):
        cmd_str = cmd_raw.strip()
    else:
        cmd_str = ""

    if isinstance(url, str) and url.strip():
        transport = "remote"
        host = _clean_plain(_remote_host(url), 120)
        cmd_display = ""
        cmd_found = None
    else:
        transport = "local"
        host = ""
        cmd_found = _command_exists(cmd_str) if cmd_str else None
        cmd_display = _clean_plain(_display_path(cmd_str, home), 120) if cmd_str else ""

    env_obj = cfg.get("env")
    env_keys: list[str] = []
    if isinstance(env_obj, dict):
        str_keys = sorted(k.strip() for k in env_obj.keys() if isinstance(k, str))
        for ks in str_keys:
            if len(env_keys) >= MAX_ENV_KEYS:
                break
            if _ENV_KEY_RE.match(ks) and store_module.redact_secrets(ks) == ks:
                env_keys.append(ks)
    elif isinstance(env_obj, (list, tuple, set)):
        valid_keys: set[str] = set()
        for item in env_obj:
            if not isinstance(item, str):
                continue
            ks = item.split("=", 1)[0].strip()
            if _ENV_KEY_RE.match(ks) and store_module.redact_secrets(ks) == ks:
                valid_keys.add(ks)
        env_keys = sorted(valid_keys)[:MAX_ENV_KEYS]

    return {
        "name": clean_name,
        "agents": [agent_label],
        "transport": transport,
        "command": cmd_display,
        "command_found": cmd_found,
        "remote_host": host,
        "env_keys": env_keys,
        "est_tokens": MCP_EST_TOKENS_PER_SERVER,
    }


def _parse_yaml_mcps(raw: str, *, section_key: str = "extensions") -> dict[str, dict]:
    """Minimal safe parser for YAML MCP sections (e.g. Goose extensions in config.yaml)."""
    servers: dict[str, dict] = {}
    in_section = False
    section_indent = -1
    current_server: str | None = None
    server_indent = -1
    field_indent = -1
    in_envs = False
    skip_envs = False
    envs_indent = -1
    env_key_indent = -1

    def unquote(s: str) -> str | None:
        t = s.strip()
        if not t:
            return ""
        if t[0] == '"':
            if len(t) < 2 or not t.endswith('"'):
                return None
            inner = t[1:-1]
            # Reject undecoded YAML backslash escapes (e.g. \x3F) so credentials/queries cannot slip through.
            if "\\" in inner:
                return None
            return inner
        if t[0] == "'":
            if len(t) < 2 or not t.endswith("'"):
                return None
            return t[1:-1].replace("''", "'")
        return t

    def scan_yaml_line(line: str, open_quote: str | None) -> tuple[str, str | None]:
        """Strip inline comments outside quotes and track unclosed multiline quotes across lines."""
        in_single = open_quote == "'"
        in_double = open_quote == '"'
        escaped = False
        at_scalar_start = open_quote is None
        in_node_prop = False
        for i, ch in enumerate(line):
            if escaped:
                escaped = False
                continue
            if in_double:
                if ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_double = False
                continue
            if in_single:
                if ch == "'":
                    if i + 1 < len(line) and line[i + 1] == "'":
                        escaped = True
                    else:
                        in_single = False
                continue
            if in_node_prop:
                if ch in (" ", "\t"):
                    in_node_prop = False
                    at_scalar_start = True
                continue
            if ch == "#" and (i == 0 or line[i - 1] in (" ", "\t")):
                return line[:i], None
            if at_scalar_start and ch in ("&", "!"):
                in_node_prop = True
                at_scalar_start = False
            elif at_scalar_start and ch == '"':
                in_double = True
                at_scalar_start = False
            elif at_scalar_start and ch == "'":
                in_single = True
                at_scalar_start = False
            elif ch == ":" and (i + 1 == len(line) or line[i + 1] in (" ", "\t")):
                at_scalar_start = True
            elif ch not in (" ", "\t"):
                at_scalar_start = False
        still_open = "'" if in_single else ('"' if in_double else None)
        return line, still_open

    def find_yaml_colon(s: str) -> int:
        """Find the first YAML mapping separator ':' outside quotes (followed by space/tab or EOL)."""
        in_single = False
        in_double = False
        escaped = False
        for i, ch in enumerate(s):
            if escaped:
                escaped = False
                continue
            if in_double:
                if ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_double = False
                continue
            if in_single:
                if ch == "'":
                    if i + 1 < len(s) and s[i + 1] == "'":
                        escaped = True
                    else:
                        in_single = False
                continue
            if i == 0 and ch == '"':
                in_double = True
            elif i == 0 and ch == "'":
                in_single = True
            elif ch == ":" and (i + 1 == len(s) or s[i + 1] in (" ", "\t")):
                return i
        return -1

    _block_scalar_re = re.compile(r"^(?:(?:&\S+|!\S+)\s+)*[|>][0-9]*[+-]?$")
    open_quote: str | None = None
    block_scalar_indent: int | None = None
    for raw_line in _YAML_LINE_SPLIT_RE.split(raw):
        raw_indent = len(raw_line) - len(raw_line.lstrip(" "))
        if block_scalar_indent is not None:
            if not raw_line.strip(" \t"):
                continue
            if raw_indent > block_scalar_indent:
                # Skip literal/folded block-scalar body lines BEFORE quote scanning.
                continue
            block_scalar_indent = None
        was_quoted = open_quote is not None
        cleaned_line, open_quote = scan_yaml_line(raw_line, open_quote)
        if was_quoted:
            # Skip continuation lines of a multiline quoted scalar completely.
            continue
        trimmed = cleaned_line.strip(" \t")
        if not trimmed:
            continue
        # YAML 1.2 indentation counts ASCII spaces only (never NBSP or other Unicode whitespace).
        indent = len(cleaned_line) - len(cleaned_line.lstrip(" "))
        # Detect block scalar header (`|` or `>`) anywhere in the document so its body is skipped.
        _hdr_colon = find_yaml_colon(trimmed)
        if _hdr_colon > 0:
            _hdr_val = trimmed[_hdr_colon + 1 :].strip(" \t")
            if _block_scalar_re.match(_hdr_val):
                block_scalar_indent = indent
        if not in_section:
            if indent == 0 and trimmed == f"{section_key}:":
                in_section = True
                section_indent = indent
            continue
        if indent <= section_indent:
            break
        if in_envs and indent <= envs_indent:
            in_envs = False
            skip_envs = False
            env_key_indent = -1
        if server_indent < 0 or indent <= server_indent:
            colon = find_yaml_colon(trimmed)
            if server_indent < 0:
                # Require an unambiguous block-mapping entry (`key: ...`) on the first line;
                # skip multiline scalars, flow maps, sequences, anchors, tags, or aliases.
                if (
                    trimmed[0] in ("{", "[", "&", "!", "*")
                    or trimmed == "-"
                    or trimmed.startswith(("- ", "-\t"))
                    or colon <= 0
                ):
                    break
                server_indent = indent
            if colon > 0 and colon == len(trimmed) - 1:
                candidate = unquote(trimmed[:colon])
                field_indent = -1
                in_envs = False
                skip_envs = False
                env_key_indent = -1
                current_server = candidate or None
            else:
                current_server = None
                field_indent = -1
                in_envs = False
                skip_envs = False
                env_key_indent = -1
            continue
        if current_server is None:
            continue
        if field_indent < 0:
            colon = find_yaml_colon(trimmed)
            if (
                trimmed[0] in ("{", "[", "&", "!", "*")
                or trimmed == "-"
                or trimmed.startswith(("- ", "-\t"))
                or colon <= 0
            ):
                # Flow-style, scalar, anchored, tagged, or sequence server value: skip entire server node.
                current_server = None
                continue
            field_indent = indent
            target = servers.setdefault(current_server, {})
        elif in_envs:
            target = servers.setdefault(current_server, {})
            if skip_envs:
                continue
            if env_key_indent < 0:
                # Allowlist unambiguous block-map env entries only; skip anchors, tags, flow maps, lists, scalars.
                colon = find_yaml_colon(trimmed)
                first_key = unquote(trimmed[:colon]) if colon > 0 else None
                if not first_key or not _ENV_KEY_RE.match(first_key):
                    skip_envs = True
                    continue
                env_key_indent = indent
                env_set = target.setdefault("env", set())
                if len(env_set) < MAX_ENV_KEYS:
                    env_set.add(first_key)
                continue
            elif indent > env_key_indent:
                # Skip multiline scalar continuation or nested structures inside an env value.
                continue
            elif indent < env_key_indent:
                in_envs = False
                skip_envs = False
                env_key_indent = -1
                continue
            if trimmed.startswith("-"):
                continue
            colon = find_yaml_colon(trimmed)
            if colon > 0:
                k = unquote(trimmed[:colon])
                if k and _ENV_KEY_RE.match(k):
                    env_set = target.setdefault("env", set())
                    if len(env_set) < MAX_ENV_KEYS:
                        env_set.add(k)
            continue
        elif indent != field_indent:
            # Skip nested mappings, lists, or multiline scalar bodies under another field.
            continue
        else:
            target = servers.setdefault(current_server, {})
            if trimmed == "-" or trimmed.startswith(("- ", "-\t")):
                continue
            colon = find_yaml_colon(trimmed)
            if colon <= 0:
                continue
        key = unquote(trimmed[:colon])
        val = trimmed[colon + 1:].strip()
        if key in ("envs", "env"):
            if not val:
                in_envs = True
                skip_envs = False
                envs_indent = indent
                env_key_indent = -1
        elif key in ("cmd", "command"):
            if val not in ("|", ">", "|-", ">-") and not val.startswith("[") and not val.startswith("{"):
                cleaned = unquote(val)
                if cleaned:
                    target["command"] = cleaned
        elif key in ("uri", "url", "serverUrl", "httpUrl"):
            if val not in ("|", ">", "|-", ">-"):
                cleaned = unquote(val)
                if cleaned:
                    target["url"] = cleaned
        elif key == "enabled" and val.lower() == "false":
            target["enabled"] = False
        elif key == "disabled" and val.lower() == "true":
            target["disabled"] = True
        elif key == "type" and val.lower() == "builtin":
            target["enabled"] = False
    return servers


def _lookup_nested_key(data: dict, dotted_key: str):
    cur = data
    for seg in dotted_key.split("."):
        if not seg:
            continue
        if not isinstance(cur, dict):
            return None
        cur = cur.get(seg)
    return cur


def _scan_mcps(
    home: str,
    xdg: str,
    discovered_agents: list[dict],
    *,
    allowed_roots: tuple[str, ...],
) -> list[dict]:
    json_sources = []
    if home:
        json_sources.extend([
            ("Claude Code", os.path.join(home, ".claude.json"), "mcpServers", MAX_CLAUDE_JSON_BYTES),
            ("Antigravity", os.path.join(home, ".gemini", "config", "mcp_config.json"), "mcpServers", MAX_CONFIG_BYTES),
            ("Gemini CLI", os.path.join(home, ".gemini", "settings.json"), "mcpServers", MAX_CONFIG_BYTES),
            ("Copilot CLI", os.path.join(home, ".copilot", "mcp-config.json"), "mcpServers", MAX_CONFIG_BYTES),
            ("LM Studio", os.path.join(home, ".lmstudio", "mcp.json"), "mcpServers", MAX_CONFIG_BYTES),
            ("Pi", os.path.join(home, ".pi", "agent", "mcp.json"), "mcpServers", MAX_CONFIG_BYTES),
            ("Cursor", os.path.join(home, ".cursor", "mcp.json"), "mcpServers", MAX_CONFIG_BYTES),
            ("Windsurf", os.path.join(home, ".codeium", "windsurf", "mcp_config.json"), "mcpServers", MAX_CONFIG_BYTES),
        ])
    if xdg:
        json_sources.append(
            ("OpenCode", os.path.join(xdg, "opencode", "opencode.json"), "mcp", MAX_CONFIG_BYTES),
        )
    toml_sources = []
    if home:
        toml_sources.append(("Codex", os.path.join(home, ".codex", "config.toml"), "mcp_servers"))
    yaml_sources = []
    if xdg:
        yaml_sources.append(("Goose", os.path.join(xdg, "goose", "config.yaml"), "extensions"))
    for a in discovered_agents:
        if not a.get("is_addon") or not a.get("config_path"):
            continue
        style = a.get("config_style") or "plain"
        if style == "toml":
            toml_sources.append((a["label"], a["config_path"], a.get("config_key") or "mcp_servers"))
        elif style == "yaml":
            yaml_sources.append((a["label"], a["config_path"], a.get("config_key") or "extensions"))
        else:
            json_sources.append((a["label"], a["config_path"], a.get("config_key") or "mcpServers", MAX_CONFIG_BYTES))
    merged: dict[tuple[str, str, str, str], dict] = {}

    def record(entry: dict | None):
        if entry is None:
            return
        # Merge only equivalent configurations (same name, transport, command/host).
        key = (entry["name"].lower(), entry["transport"], entry["command"], entry["remote_host"])
        if key in merged:
            existing = merged[key]
            for a in entry["agents"]:
                if a not in existing["agents"]:
                    existing["agents"].append(a)
            for k in entry["env_keys"]:
                if k not in existing["env_keys"] and len(existing["env_keys"]) < MAX_ENV_KEYS:
                    existing["env_keys"].append(k)
            if existing["command_found"] is None and entry["command_found"] is not None:
                existing["command_found"] = entry["command_found"]
        elif len(merged) < MAX_MCPS:
            merged[key] = entry

    for agent_label, path, section_key, cap in json_sources:
        raw = _read_safe_text(path, cap, allowed_roots=allowed_roots)
        if raw is None:
            continue
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        section = (
            (_lookup_nested_key(data, section_key) if "." in section_key else data.get(section_key))
            if isinstance(data, dict)
            else None
        )
        if not isinstance(section, dict):
            continue
        for name, cfg in section.items():
            record(_parse_mcp_entry(name, cfg, agent_label, home))

    # TOML sources (Codex + any TOML add-on agents)
    for agent_label, path, section_key in toml_sources:
        toml_raw = _read_safe_text(path, MAX_CONFIG_BYTES, allowed_roots=allowed_roots)
        if toml_raw is not None:
            try:
                toml_data = tomllib.loads(toml_raw)
            except (ValueError, RecursionError):
                toml_data = {}
            servers = (
                (_lookup_nested_key(toml_data, section_key) if "." in section_key else toml_data.get(section_key))
                if isinstance(toml_data, dict)
                else None
            )
            if isinstance(servers, dict):
                for name, cfg in servers.items():
                    record(_parse_mcp_entry(name, cfg, agent_label, home))

    # YAML sources (Goose + any YAML add-on agents)
    for agent_label, path, section_key in yaml_sources:
        yaml_raw = _read_safe_text(path, MAX_CONFIG_BYTES, allowed_roots=allowed_roots)
        if yaml_raw is not None:
            servers = _parse_yaml_mcps(yaml_raw, section_key=section_key)
            for name, cfg in servers.items():
                record(_parse_mcp_entry(name, cfg, agent_label, home))

    mcps = list(merged.values())
    mcps.sort(key=lambda m: (m["command_found"] is not False, -len(m["agents"]), m["name"].lower()))
    return mcps


def _build_assistants_summary(
    rules: list[dict],
    skills: list[dict],
    mcps: list[dict],
    *,
    installed_agents: list[str] | tuple[str, ...] = (),
) -> list[dict]:
    names: set[str] = set(installed_agents)
    for r in rules:
        names.update(r["agents"])
    for m in mcps:
        names.update(m["agents"])
    for s in skills:
        for a in s["agents"]:
            if a != "Shared":
                names.add(a)
    if not names and skills:
        names.add("Shared")

    shared_skills = [s for s in skills if "Shared" in s["agents"]]
    out: list[dict] = []
    for name in sorted(names):
        r_tok = sum(r["always_tokens"] for r in rules if name in r["agents"])
        s_seen = {s["id"]: s for s in shared_skills}
        for s in skills:
            if name in s["agents"]:
                s_seen[s["id"]] = s
        s_tok = sum(s["always_tokens"] for s in s_seen.values())
        m_list = [m for m in mcps if name in m["agents"]]
        m_tok = sum(m["est_tokens"] for m in m_list)
        total = r_tok + s_tok + m_tok
        level = "heavy" if total >= 12000 else ("moderate" if total >= 4000 else "light")
        out.append({
            "name": name,
            "rules_tokens": r_tok,
            "skills_count": len(s_seen),
            "skills_always_tokens": s_tok,
            "mcp_count": len(m_list),
            "mcp_est_tokens": m_tok,
            "total_always_tokens": total,
            "level": level,
        })
    out.sort(key=lambda a: (-a["total_always_tokens"], a["name"].lower()))
    return out


def _build_tips(rules: list[dict], skills: list[dict], mcps: list[dict], assistants: list[dict]) -> list[dict]:
    tips: list[dict] = []

    missing_mcps = [m["name"] for m in mcps if m["command_found"] is False]
    if missing_mcps:
        tips.append({
            "kind": "warn",
            "code": "missing_mcp",
            "count": len(missing_mcps),
            "items": missing_mcps[:5],
        })

    big_rules = [r for r in rules if r["lines"] > 200]
    if big_rules:
        tips.append({
            "kind": "tip",
            "code": "large_rules",
            "count": len(big_rules),
            "items": [f'{r["label"]} ({r["lines"]} lines)' for r in big_rules[:3]],
        })

    long_skills = [s for s in skills if s["always_tokens"] > 140]
    if long_skills:
        tips.append({
            "kind": "tip",
            "code": "long_skill_desc",
            "count": len(long_skills),
            "items": [s["name"] for s in long_skills[:4]],
        })

    shadowed = sorted({s["name"] for s in skills if s.get("shadowed")})
    if shadowed:
        tips.append({
            "kind": "warn",
            "code": "duplicate_skills",
            "count": len(shadowed),
            "items": shadowed[:4],
        })

    heavy_assistants = [a for a in assistants if a["level"] == "heavy"]
    if heavy_assistants:
        tips.append({
            "kind": "warn",
            "code": "heavy_startup",
            "count": len(heavy_assistants),
            "items": [f'{a["name"]} (~{a["total_always_tokens"]} tok)' for a in heavy_assistants[:3]],
        })

    return tips[:MAX_TIPS]


def _has_dotdot_segment(path: str | None) -> bool:
    return bool(path) and ".." in path.split(os.sep)


def analyze_setup(*, home: str | None = None, xdg_config: str | None = None) -> dict:
    """Inspect rules, skills, and MCP servers read-only and return a clean summary."""
    raw_home_in = home if home is not None else os.path.expanduser("~")
    raw_xdg_in = xdg_config if xdg_config is not None else os.environ.get("XDG_CONFIG_HOME", "")

    if _has_dotdot_segment(raw_home_in):
        raw_home = ""
    else:
        raw_home = os.path.abspath(raw_home_in) if raw_home_in else ""

    if raw_xdg_in and os.path.isabs(raw_xdg_in) and not _has_dotdot_segment(raw_xdg_in):
        raw_xdg = os.path.abspath(raw_xdg_in)
    elif raw_xdg_in and _has_dotdot_segment(raw_xdg_in):
        raw_xdg = ""
    else:
        raw_xdg = os.path.join(raw_home, ".config") if raw_home else ""

    # Validate anchor directories through the trusted hop-by-hop walker so untrusted
    # XDG/HOME symlinks can never grant the in-home ownership exception or local add-on discovery.
    trusted_home = _resolve_trusted_anchor(raw_home) if raw_home else None
    trusted_xdg = _resolve_trusted_anchor(raw_xdg) if raw_xdg else None
    trusted_anchors = tuple(a for a in (trusted_home, trusted_xdg) if a)
    if not trusted_anchors:
        return {
            "rules": [],
            "skills": [],
            "mcps": [],
            "assistants": [],
            "tips": [],
            "totals": {
                "rules": 0,
                "rules_tokens": 0,
                "skills": 0,
                "skills_always_tokens": 0,
                "mcps": 0,
                "mcps_missing": 0,
            },
        }
    allowed_roots = trusted_anchors
    scan_home = trusted_home or ""
    scan_xdg = trusted_xdg or ""

    try:
        raw_agents = connect_module.list_analyzable_agents(
            home=trusted_home or "",
            xdg_config=trusted_xdg or "",
            allow_local_addons=trusted_home is not None,
            allow_system_addons=home is None,
        )
    except Exception:
        raw_agents = []
    discovered_agents: list[dict] = []
    for a in raw_agents:
        clean_label = _clean_plain(a.get("label") or a.get("id") or "", 60)
        if not clean_label:
            continue
        discovered_agents.append({**a, "label": clean_label})

    installed_labels = [a["label"] for a in discovered_agents if a.get("installed")]
    if scan_home and os.path.isdir(os.path.join(scan_home, ".cursor")):
        installed_labels.append("Cursor")
    if scan_home and os.path.isdir(os.path.join(scan_home, ".codeium", "windsurf")):
        installed_labels.append("Windsurf")

    rules = _scan_rules(scan_home, scan_xdg, discovered_agents, allowed_roots=allowed_roots)
    skills = _scan_skills(scan_home, scan_xdg, discovered_agents, allowed_roots=allowed_roots)
    mcps = _scan_mcps(scan_home, scan_xdg, discovered_agents, allowed_roots=allowed_roots)
    assistants = _build_assistants_summary(
        rules,
        skills,
        mcps,
        installed_agents=installed_labels,
    )
    tips = _build_tips(rules, skills, mcps, assistants)

    return {
        "rules": rules,
        "skills": skills,
        "mcps": mcps,
        "assistants": assistants,
        "tips": tips,
        "totals": {
            "rules": len(rules),
            "rules_tokens": sum(r["always_tokens"] for r in rules),
            "skills": len(skills),
            "skills_always_tokens": sum(s["always_tokens"] for s in skills),
            "mcps": len(mcps),
            "mcps_missing": sum(1 for m in mcps if m["command_found"] is False),
        },
    }
