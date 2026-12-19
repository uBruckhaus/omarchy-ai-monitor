#!/usr/bin/env python3
"""Bounded, timeout-guarded Wayland clipboard reader (argv only, zero shell).

Reads at most ``max_bytes`` (clamped to 1..65536) within 2.0 seconds from
``wl-paste --type text --no-newline`` so a streaming or stalled clipboard owner
cannot stall the shell or exhaust memory.
"""

from __future__ import annotations

import os
import selectors
import subprocess
import sys
import time

MAX_ALLOWED_BYTES = 65536
DEFAULT_TIMEOUT_S = 2.0


def clamp_max_bytes(raw) -> int:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return MAX_ALLOWED_BYTES
    return max(1, min(MAX_ALLOWED_BYTES, n))


def read_bounded(cmd: list[str], *, max_bytes: int = MAX_ALLOWED_BYTES,
                 timeout_s: float = DEFAULT_TIMEOUT_S) -> str:
    limit = clamp_max_bytes(max_bytes)
    deadline = time.monotonic() + max(0.05, float(timeout_s))
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
        )
    except (FileNotFoundError, OSError):
        return ""

    buf = bytearray()
    sel = selectors.DefaultSelector()
    try:
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        os.set_blocking(fd, False)
        sel.register(fd, selectors.EVENT_READ)
        while len(buf) < limit:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            events = sel.select(timeout=remaining)
            if not events:
                break
            try:
                chunk = os.read(fd, limit - len(buf))
            except BlockingIOError:
                continue
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
    finally:
        sel.close()
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=0.5)
        except (subprocess.TimeoutExpired, OSError):
            pass

    return bytes(buf[:limit]).decode("utf-8", errors="ignore")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    limit = clamp_max_bytes(args[0]) if args else MAX_ALLOWED_BYTES
    text = read_bounded(
        ["wl-paste", "--type", "text", "--no-newline"],
        max_bytes=limit,
        timeout_s=DEFAULT_TIMEOUT_S,
    )
    if text:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
