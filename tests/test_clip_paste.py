"""Unit tests for scripts/clip_paste.py (byte cap, deadline, missing executable)."""

from __future__ import annotations

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import clip_paste  # noqa: E402


class TestClipPaste(unittest.TestCase):
    def test_byte_cap_truncates_and_stops_streaming_producer(self):
        t0 = time.monotonic()
        out = clip_paste.read_bounded(
            [sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('A' * 4096); sys.stdout.flush()"],
            max_bytes=16,
            timeout_s=2.0,
        )
        elapsed = time.monotonic() - t0
        self.assertEqual(len(out), 16)
        self.assertEqual(out, "A" * 16)
        self.assertLess(elapsed, 1.5)

    def test_deadline_kills_stalled_producer(self):
        t0 = time.monotonic()
        out = clip_paste.read_bounded(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            max_bytes=64,
            timeout_s=0.15,
        )
        elapsed = time.monotonic() - t0
        self.assertEqual(out, "")
        self.assertLess(elapsed, 1.5)

    def test_missing_executable_returns_empty(self):
        out = clip_paste.read_bounded(["nonexistent-clip-tool-xyz-999"], max_bytes=32, timeout_s=0.5)
        self.assertEqual(out, "")

    def test_clamp_max_bytes_bounds(self):
        self.assertEqual(clip_paste.clamp_max_bytes("0"), 1)
        self.assertEqual(clip_paste.clamp_max_bytes("-5"), 1)
        self.assertEqual(clip_paste.clamp_max_bytes("999999"), clip_paste.MAX_ALLOWED_BYTES)
        self.assertEqual(clip_paste.clamp_max_bytes("bad"), clip_paste.MAX_ALLOWED_BYTES)
        self.assertEqual(clip_paste.clamp_max_bytes("128"), 128)


if __name__ == "__main__":
    unittest.main()
