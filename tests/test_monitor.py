"""Tests for scripts/monitor.py (milestone 4).

Drives monitor.py in-process with OS pipes (exercising the real selectors loop
and DB polling) plus one full subprocess round trip.
Run: python3 -m unittest tests.test_reports tests.test_monitor -v
"""

from __future__ import annotations

import datetime as _dt
import io
import json
import os
import queue
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import monitor  # noqa: E402
import store as store_module  # noqa: E402

T0 = 1_796_479_200  # 2026-12-05 14:00:00 UTC


def _iso(ts: int) -> str:
    return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class PipeHarness:
    """Drive monitor.Monitor.serve() in a background thread over real OS pipes."""

    def __init__(self, mon: monitor.Monitor):
        self.mon = mon
        self.in_r, self.in_w = os.pipe()
        self.out_r, self.out_w = os.pipe()
        self.in_file = os.fdopen(self.in_r, "rb", buffering=0)
        self.out_file = os.fdopen(self.out_w, "wb", buffering=0)
        self.writer = os.fdopen(self.in_w, "wb", buffering=0)
        self.reader = os.fdopen(self.out_r, "rb")
        self.lines: queue.Queue[dict | None] = queue.Queue()
        self.rc: int | None = None
        self.exc: BaseException | None = None
        self._closed_writer = False

        self._serve_thread = threading.Thread(target=self._run_server, daemon=True)
        self._read_thread = threading.Thread(target=self._run_reader, daemon=True)
        self._serve_thread.start()
        self._read_thread.start()

    def _run_server(self):
        try:
            self.rc = self.mon.serve(self.in_file, self.out_file)
        except BaseException as exc:  # noqa: BLE001
            self.exc = exc
        finally:
            try:
                self.in_file.close()
            except OSError:
                pass
            try:
                self.out_file.close()
            except OSError:
                pass

    def _run_reader(self):
        try:
            for raw in self.reader:
                self.lines.put(json.loads(raw.decode("utf-8")))
        finally:
            self.lines.put(None)
            try:
                self.reader.close()
            except OSError:
                pass

    def send_raw(self, data: bytes) -> None:
        self.writer.write(data)
        self.writer.flush()

    def send(self, obj: dict) -> None:
        self.send_raw((json.dumps(obj) + "\n").encode("utf-8"))

    def next_msg(self, timeout: float = 3.0) -> dict:
        item = self.lines.get(timeout=timeout)
        if item is None:
            raise EOFError("monitor stdout closed")
        return item

    def close_stdin(self) -> None:
        if not self._closed_writer:
            self._closed_writer = True
            self.writer.close()

    def wait_exit(self, timeout: float = 3.0) -> int | None:
        self._serve_thread.join(timeout=timeout)
        self._read_thread.join(timeout=timeout)
        if self.exc is not None:
            raise self.exc
        return self.rc

    def stop(self) -> None:
        self.close_stdin()
        self.wait_exit(timeout=3.0)


class FakeConnectError(Exception):
    pass


class FakeConnectModule:
    ConnectError = FakeConnectError

    def __init__(self):
        self.connected = False
        self.fail_on = None
        self.history = []

    def _entry(self):
        return {
            "id": "claude",
            "label": "Claude <b>Code</b> & Co",
            "mode": "auto",
            "installed": True,
            "connected": self.connected,
            "rule": self.connected,
            "config_path": "/tmp/fake/.claude.json",
            "rule_path": "/tmp/fake/CLAUDE.md",
            "problem": None,
        }

    def detect(self, *, home=None):
        return [self._entry()]

    def connect(self, agent_id, *, with_rule=True, home=None):
        if self.fail_on == "connect":
            raise FakeConnectError("Refusing <bad> config & file.")
        if agent_id != "claude":
            raise FakeConnectError(f"Unknown agent {agent_id}.")
        self.connected = True
        self.history.append(("connect", agent_id))
        return self._entry()

    def disconnect(self, agent_id, *, home=None):
        if agent_id != "claude":
            raise FakeConnectError(f"Unknown agent {agent_id}.")
        self.connected = False
        self.history.append(("disconnect", agent_id))
        return self._entry()

    def undo(self, *, home=None):
        if not self.history:
            return None
        action, _agent = self.history.pop()
        self.connected = (action == "disconnect")
        return self._entry()

    def guide(self, agent_id, *, home=None):
        return {
            "title": f"Setup <{agent_id}> & rules",
            "steps": ["Step 1: copy <b>snippet</b>", "Step 2: restart\x07 agent"],
            "config_snippet": "[mcp_servers.ai-monitor]\ncommand = \"/bin/ai-monitor-mcp\"",
            "rule_text": "Use work_start & work_finish <plain>.",
        }


class MonitorTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.home = os.path.join(self.root, "home")
        self.data_home = os.path.join(self.root, "data")
        self.config_home = os.path.join(self.root, "config")
        os.makedirs(self.home, mode=0o700)
        os.makedirs(self.data_home, mode=0o700)
        os.makedirs(self.config_home, mode=0o700)
        self.data_dir = os.path.join(self.data_home, "ai-monitor")
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "HOME": self.home,
                "XDG_DATA_HOME": self.data_home,
                "XDG_CONFIG_HOME": self.config_home,
            },
        )
        self.env_patch.start()
        self.err_buf = io.StringIO()

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()


class TestMonitorCommandsAndErrors(MonitorTestBase):
    def _without_connect_module(self):
        """Make the lazy `import connect` in Monitor._load_connect fail."""
        missing = object()
        saved = sys.modules.get("connect", missing)
        sys.modules["connect"] = None  # import raises ImportError

        def restore():
            if saved is missing:
                sys.modules.pop("connect", None)
            else:
                sys.modules["connect"] = saved

        self.addCleanup(restore)

    def test_empty_db_all_commands_without_connect_and_eof_exit(self):
        self._without_connect_module()
        mon = monitor.Monitor(
            data_dir=self.data_dir,
            poll_interval=0.5,
            err_stream=self.err_buf,
            clock=lambda: T0,
        )
        harness = PipeHarness(mon)
        try:
            # 1. Startup snapshot
            snap = harness.next_msg()
            self.assertEqual(snap["v"], 1)
            self.assertEqual(snap["type"], "snapshot")
            self.assertIsNone(snap["error"])
            self.assertEqual(snap["today"]["live"], [])
            self.assertEqual(snap["today"]["done"], [])
            self.assertEqual(snap["stats7"]["totals"]["works"], 0)
            self.assertIsNone(snap["stats7"]["totals"]["input_tokens"])
            self.assertEqual(snap["agents"], [])

            # 2. Seed a work using a separate Store handle so commands return data.
            with store_module.open_store(self.data_dir, clock=lambda: T0) as writer_store:
                w = writer_store.log(
                    "Fix <img src=x> & header\x07",
                    "Updated layout <script>alert(1)</script> & spacing.",
                    topic="Web & UI",
                    agent="Claude <Code>",
                    highlights=["Clean <b>nav</b> & icons"],
                    started_at=_iso(T0 - 900),
                    duration_minutes=15,
                )

            # 3. refresh
            harness.send({"cmd": "refresh", "id": "r1"})
            res = harness.next_msg()
            self.assertEqual(res["type"], "result")
            self.assertEqual(res["id"], "r1")
            self.assertTrue(res["ok"])
            snap2 = harness.next_msg()
            self.assertEqual(snap2["type"], "snapshot")
            self.assertEqual(len(snap2["today"]["done"]), 1)
            done_item = snap2["today"]["done"][0]
            # Markup and control chars stripped from every text sent to QML!
            for text in (
                done_item["title"],
                done_item["summary"],
                done_item["topic"],
                done_item["agent"],
                done_item["highlights"][0],
            ):
                self.assertNotIn("<", text)
                self.assertNotIn(">", text)
                self.assertNotIn("&", text)
                self.assertNotIn("\x07", text)

            # 4. history
            harness.send({"cmd": "history", "id": "r2", "days": 7, "topic": "Web & UI"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["days"]), 1)
            self.assertEqual(len(res["days"][0]["works"]), 1)
            _ = harness.next_msg()  # trailing snapshot

            # 5. work ("id" is the request id, "work_id" the work)
            harness.send({"cmd": "work", "id": "r-work", "work_id": w["id"]})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertEqual(res["work"]["id"], w["id"])
            self.assertIn("notes", res["work"])
            _ = harness.next_msg()

            harness.send({"cmd": "work", "id": "r-miss", "work_id": "w-missing"})
            res = harness.next_msg()
            self.assertFalse(res["ok"])
            self.assertEqual(res["id"], "r-miss")
            _ = harness.next_msg()

            # 6. stats
            harness.send({"cmd": "stats", "id": "r3", "period": "30d"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertEqual(res["stats"]["period"], "30d")
            self.assertEqual(res["stats"]["totals"]["works"], 1)
            self.assertIsNone(res["stats"]["totals"]["cost_usd"])
            _ = harness.next_msg()

            # 7. connect / disconnect / undo / guide without connect.py
            for cmd_obj in (
                {"cmd": "connect", "id": "c1", "agent": "claude"},
                {"cmd": "disconnect", "id": "c2", "agent": "claude"},
                {"cmd": "undo", "id": "c3"},
                {"cmd": "guide", "id": "c4", "agent": "codex"},
            ):
                harness.send(cmd_obj)
                res = harness.next_msg()
                self.assertFalse(res["ok"])
                self.assertEqual(res["id"], cmd_obj["id"])
                self.assertEqual(res["message"], "Agent connection is not available yet.")
                _ = harness.next_msg()

            # 8. export (markdown + json into temp HOME/Documents/AI Monitor)
            harness.send({"cmd": "export", "id": "e1", "days": 30, "fmt": "markdown"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertTrue(os.path.isfile(res["path"]))
            self.assertEqual(stat.S_IMODE(os.lstat(res["path"]).st_mode), 0o600)
            _ = harness.next_msg()

            harness.send({"cmd": "export", "id": "e2", "days": 7, "fmt": "json"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertTrue(res["path"].endswith(".json"))
            _ = harness.next_msg()

            # 9. Bad commands (never crash, error results returned)
            harness.send_raw(b"{not valid json\n")
            res = harness.next_msg()
            self.assertEqual(res["type"], "result")
            self.assertFalse(res["ok"])

            harness.send_raw(b"\xff\xfe\n")
            res = harness.next_msg()
            self.assertFalse(res["ok"])

            harness.send_raw(b"[1, 2, 3]\n")
            res = harness.next_msg()
            self.assertFalse(res["ok"])

            harness.send({"id": "u1", "cmd": "does_not_exist"})
            res = harness.next_msg()
            self.assertFalse(res["ok"])
            self.assertEqual(res["id"], "u1")

            # 10. Oversized stdin line (> 64 KiB) -> ONE error result, skip to newline,
            #     and subsequent command still works!
            huge = b'{"cmd":"refresh","pad":"' + (b"x" * (90 * 1024)) + b'"}\n'
            harness.send_raw(huge)
            res = harness.next_msg()
            self.assertEqual(res["type"], "result")
            self.assertFalse(res["ok"])
            self.assertIn("too long", res["message"].lower())

            # Next command after oversized line succeeds cleanly.
            harness.send({"cmd": "refresh", "id": "after-big"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertEqual(res["id"], "after-big")
            _ = harness.next_msg()

            # 11. EOF exit
            harness.close_stdin()
            rc = harness.wait_exit(timeout=3.0)
            self.assertEqual(rc, 0)
        finally:
            harness.stop()

    def test_connector_integration_and_sanitization(self):
        fake_conn = FakeConnectModule()
        mon = monitor.Monitor(
            data_dir=self.data_dir,
            poll_interval=1.0,
            connect_module=fake_conn,
            err_stream=self.err_buf,
            clock=lambda: T0,
        )
        harness = PipeHarness(mon)
        try:
            snap = harness.next_msg()
            self.assertEqual(len(snap["agents"]), 1)
            self.assertNotIn("<", snap["agents"][0]["label"])
            self.assertNotIn("&", snap["agents"][0]["label"])
            self.assertFalse(snap["agents"][0]["connected"])

            # connect
            harness.send({"cmd": "connect", "id": "1", "agent": "claude"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertTrue(res["agent"]["connected"])
            snap2 = harness.next_msg()
            self.assertTrue(snap2["agents"][0]["connected"])

            # disconnect
            harness.send({"cmd": "disconnect", "id": "2", "agent": "claude"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertFalse(res["agent"]["connected"])
            _ = harness.next_msg()

            # undo (restores connected=True)
            harness.send({"cmd": "undo", "id": "3"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertTrue(res["agent"]["connected"])
            _ = harness.next_msg()

            # guide (sanitized)
            harness.send({"cmd": "guide", "id": "4", "agent": "codex"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertNotIn("<", res["guide"]["title"])
            # rule_text/config_snippet are copied verbatim (shown as Text.PlainText).
            self.assertEqual(res["guide"]["rule_text"], "Use work_start & work_finish <plain>.")
            self.assertNotIn("\x07", res["guide"]["steps"][1])
            _ = harness.next_msg()

            # connect error handled cleanly
            fake_conn.fail_on = "connect"
            harness.send({"cmd": "connect", "id": "5", "agent": "claude"})
            res = harness.next_msg()
            self.assertFalse(res["ok"])
            self.assertNotIn("<", res["message"])
            self.assertNotIn("&", res["message"])
            _ = harness.next_msg()

            # quit command
            harness.send({"cmd": "quit", "id": "q1"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertEqual(res["id"], "q1")
            self.assertEqual(harness.wait_exit(timeout=3.0), 0)
        finally:
            harness.stop()


class TestMonitorAgents(MonitorTestBase):
    """Merge follow-ups: real connect.detect() and the agents cache."""

    def test_agents_come_from_connect_detect_under_temp_home(self):
        import connect  # noqa: PLC0415  (the real module, as the panel uses it)

        bin_dir = os.path.join(self.root, "bin")
        os.makedirs(bin_dir, mode=0o700)
        os.makedirs(os.path.join(self.home, ".claude"), mode=0o700)
        with mock.patch.dict(os.environ, {"PATH": bin_dir}):
            mon = monitor.Monitor(data_dir=self.data_dir, err_stream=self.err_buf,
                                  clock=lambda: T0)
            try:
                snap = mon.build_snapshot()
                expected, _trunc = monitor._sanitize_agents(connect.detect())
            finally:
                mon.close()
        self.assertEqual(snap["agents"], expected)
        self.assertEqual([a["id"] for a in snap["agents"]], list(connect.AGENT_IDS))
        claude = snap["agents"][0]
        self.assertEqual((claude["id"], claude["installed"], claude["connected"]),
                         ("claude", True, False))
        for a in snap["agents"]:
            self.assertTrue(a["config_path"].startswith(self.home + os.sep)
                            or a["config_path"].startswith(self.config_home + os.sep))

    def test_agents_are_cached_and_refreshed_after_commands_or_60_s(self):
        fake = FakeConnectModule()
        calls = [0]
        real_detect = fake.detect

        def counting_detect(*, home=None):
            calls[0] += 1
            return real_detect(home=home)

        fake.detect = counting_detect
        now = [T0]
        mon = monitor.Monitor(data_dir=self.data_dir, connect_module=fake,
                              err_stream=self.err_buf, clock=lambda: now[0])
        try:
            mon.build_snapshot()  # start
            self.assertEqual(calls[0], 1)
            mon.build_snapshot()  # e.g. a database change
            now[0] += 59
            mon.build_snapshot()
            self.assertEqual(calls[0], 1)
            now[0] += 2  # 61 s since the last detect
            mon.build_snapshot()
            self.assertEqual(calls[0], 2)

            expected = 2
            for cmd in ({"cmd": "connect", "agent": "claude"},
                        {"cmd": "disconnect", "agent": "claude"},
                        {"cmd": "undo"},
                        {"cmd": "refresh"}):
                with self.subTest(cmd=cmd["cmd"]):
                    _res, emit, _quit = mon.handle_command(dict(cmd, id="x"))
                    self.assertTrue(emit)
                    snap = mon.build_snapshot()
                    expected += 1
                    self.assertEqual(calls[0], expected)
                    self.assertEqual(snap["agents"][0]["connected"], fake.connected)
            for cmd in ({"cmd": "guide", "agent": "codex"}, {"cmd": "stats"},
                        {"cmd": "history"}):
                mon.handle_command(dict(cmd, id="y"))
                mon.build_snapshot()
            self.assertEqual(calls[0], expected)
            now[0] -= 3600  # clock went back: not trusted as fresh
            mon.build_snapshot()
            self.assertEqual(calls[0], expected + 1)
        finally:
            mon.close()

    def test_disconnect_warning_is_passed_on(self):
        fake = FakeConnectModule()
        real_disconnect = fake.disconnect

        def disconnect(agent_id, *, home=None):
            entry = real_disconnect(agent_id, home=home)
            entry["warning"] = "The AI Monitor rule block was not removed: <b>x</b> is a symbolic link."
            return entry

        fake.disconnect = disconnect
        mon = monitor.Monitor(data_dir=self.data_dir, connect_module=fake,
                              err_stream=self.err_buf, clock=lambda: T0)
        try:
            res, _e, _q = mon.handle_command({"cmd": "disconnect", "id": "d", "agent": "claude"})
            self.assertTrue(res["ok"])
            self.assertIn("symbolic link", res["warning"])
            self.assertNotIn("<", res["warning"])
            res, _e, _q = mon.handle_command({"cmd": "connect", "id": "c", "agent": "claude"})
            self.assertNotIn("warning", res)
        finally:
            mon.close()


class TestMonitorDbChangeAndCaps(MonitorTestBase):
    def test_db_change_triggers_automatic_snapshot(self):
        mon = monitor.Monitor(
            data_dir=self.data_dir,
            poll_interval=0.1,
            err_stream=self.err_buf,
            clock=lambda: T0,
        )
        harness = PipeHarness(mon)
        try:
            snap0 = harness.next_msg()
            self.assertEqual(snap0["type"], "snapshot")
            self.assertEqual(snap0["today"]["live"], [])

            # Write to the SQLite database from an independent Store connection.
            with store_module.open_store(self.data_dir, clock=lambda: T0) as writer:
                writer.start("Background agent task", topic="Sync", agent="Claude Code")

            # Monitor's poll loop must detect .sqlite3/-wal change and push a snapshot.
            snap1 = harness.next_msg(timeout=2.0)
            self.assertEqual(snap1["type"], "snapshot")
            self.assertEqual(len(snap1["today"]["live"]), 1)
            self.assertEqual(snap1["today"]["live"][0]["title"], "Background agent task")
        finally:
            harness.stop()

    def test_snapshot_caps_and_drops_oldest_first(self):
        # Create 65 works today with large summaries so list cap (>50) and byte cap both trigger.
        with store_module.open_store(self.data_dir, clock=lambda: T0) as writer:
            for i in range(65):
                writer.log(
                    f"Work {i:02d}",
                    ("Detailed readable sentence number %d. " % i) * 45,
                    topic="BigBatch",
                    agent="Claude Code",
                    highlights=[f"Highlight {j} for work {i}" for j in range(6)],
                    started_at=_iso(T0 - (65 - i) * 60),
                    duration_minutes=1,
                )

        # Test default 256 KiB cap (and list cap of 50 -> truncated=True, newest kept).
        mon = monitor.Monitor(
            data_dir=self.data_dir,
            err_stream=self.err_buf,
            clock=lambda: T0,
        )
        try:
            snap = mon.build_snapshot()
            encoded = monitor._encode_line(snap)
            self.assertLessEqual(len(encoded), monitor.MAX_SNAPSHOT_BYTES)
            self.assertTrue(snap.get("truncated"))
            self.assertLessEqual(len(snap["today"]["done"]), monitor.MAX_TODAY_DONE)
            # Newest work ("Work 64") is kept; oldest ("Work 00") was dropped.
            titles = [w["title"] for w in snap["today"]["done"]]
            self.assertIn("Work 64", titles)
            self.assertNotIn("Work 00", titles)
        finally:
            mon.close()

        # Test tight byte cap to verify oldest-first dropping under byte pressure.
        mon_small = monitor.Monitor(
            data_dir=self.data_dir,
            max_snapshot_bytes=8192,
            err_stream=self.err_buf,
            clock=lambda: T0,
        )
        try:
            snap_small = mon_small.build_snapshot()
            encoded_small = monitor._encode_line(snap_small)
            self.assertLessEqual(len(encoded_small), 8192)
            self.assertTrue(snap_small.get("truncated"))
            titles_small = [w["title"] for w in snap_small["today"]["done"]]
            self.assertGreater(len(titles_small), 0)
            self.assertEqual(titles_small[0], "Work 64")
        finally:
            mon_small.close()

    def test_stream_fallback_boundary_and_store_error_resilience(self):
        # 1. Exact 64 KiB boundary & oversized line at EOF without newline via BytesIO.
        exact_prefix = b'{"cmd":"refresh","id":"ok","pad":"'
        exact_suffix = b'"}'
        pad_len = monitor.MAX_LINE_BYTES - len(exact_prefix) - len(exact_suffix)
        exact_line = exact_prefix + (b"a" * pad_len) + exact_suffix + b"\n"
        over_eof = b'{"cmd":"refresh","pad":"' + (b"b" * (monitor.MAX_LINE_BYTES + 100))

        in_buf = io.BytesIO(exact_line + over_eof)
        out_buf = io.BytesIO()
        mon = monitor.Monitor(
            data_dir=self.data_dir,
            err_stream=self.err_buf,
            clock=lambda: T0,
        )
        rc = mon.serve(in_buf, out_buf)
        self.assertEqual(rc, 0)
        messages = [json.loads(line) for line in out_buf.getvalue().splitlines()]
        # [startup snapshot, refresh result, refresh snapshot, oversized EOF error result]
        self.assertEqual(len(messages), 4)
        self.assertEqual(messages[0]["type"], "snapshot")
        self.assertTrue(messages[1]["ok"])
        self.assertEqual(messages[1]["id"], "ok")
        self.assertEqual(messages[2]["type"], "snapshot")
        self.assertFalse(messages[3]["ok"])
        self.assertIn("too long", messages[3]["message"].lower())

        # 2. Store open failure (symlinked data_dir) -> error in snapshot, never crashes.
        real_dir = os.path.join(self.root, "real-data")
        os.makedirs(real_dir, mode=0o700)
        bad_link = os.path.join(self.root, "bad-data-link")
        os.symlink(real_dir, bad_link)

        out_buf2 = io.BytesIO()
        mon2 = monitor.Monitor(
            data_dir=bad_link,
            err_stream=self.err_buf,
            clock=lambda: T0,
        )
        rc2 = mon2.serve(io.BytesIO(b'{"cmd":"quit","id":"q"}\n'), out_buf2)
        self.assertEqual(rc2, 0)
        msgs2 = [json.loads(line) for line in out_buf2.getvalue().splitlines()]
        self.assertEqual(msgs2[0]["type"], "snapshot")
        self.assertIsNotNone(msgs2[0]["error"])
        self.assertTrue(msgs2[1]["ok"])

        # 3. enforce_result_cap drops oldest works from history and marks truncated.
        big_history = {
            "v": 1,
            "type": "result",
            "id": "h1",
            "cmd": "history",
            "ok": True,
            "message": "Loaded works.",
            "days": [
                {
                    "day": "2026-12-05",
                    "works": [{"id": "w-new", "title": "Newest", "summary": "x" * 1000}],
                },
                {
                    "day": "2026-12-04",
                    "works": [
                        {"id": f"w-old-{i}", "title": f"Old {i}", "summary": "y" * 1000}
                        for i in range(10)
                    ],
                },
            ],
        }
        capped = monitor.enforce_result_cap(big_history, max_bytes=3000)
        self.assertLessEqual(len(monitor._encode_line(capped)), 3000)
        self.assertTrue(capped.get("truncated"))
        self.assertEqual(capped["days"][0]["works"][0]["id"], "w-new")


class TestMonitorReviewFixes(MonitorTestBase):
    """Behaviour fixes from the M4 review (each test failed before its fix)."""

    def _wait_for(self, harness, predicate, timeout: float = 2.0):
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.fail("expected snapshot did not arrive")
            try:
                msg = harness.next_msg(timeout=remaining)
            except queue.Empty:
                self.fail("expected snapshot did not arrive")
            if msg.get("type") == "snapshot" and predicate(msg):
                return msg

    def _seed(self, title: str) -> dict:
        with store_module.open_store(self.data_dir, clock=lambda: T0) as writer:
            return writer.log(title, "Done.", started_at=_iso(T0 - 600),
                              duration_minutes=5)

    def test_replaced_database_is_reopened(self):
        self._seed("Old work")
        mon = monitor.Monitor(data_dir=self.data_dir, poll_interval=0.1,
                              err_stream=self.err_buf, clock=lambda: T0)
        harness = PipeHarness(mon)
        try:
            snap0 = harness.next_msg()
            self.assertEqual([w["title"] for w in snap0["today"]["done"]], ["Old work"])
            db_path = os.path.join(self.data_dir, store_module.DB_NAME)
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.unlink(db_path + suffix)
                except FileNotFoundError:
                    pass
            self._seed("New work")
            snap = self._wait_for(
                harness,
                lambda s: [w["title"] for w in s["today"]["done"]] == ["New work"],
            )
            self.assertIsNone(snap["error"])
        finally:
            harness.stop()

    def test_local_day_change_pushes_snapshot_without_db_change(self):
        now = [T0]
        mon = monitor.Monitor(data_dir=self.data_dir, poll_interval=0.1,
                              err_stream=self.err_buf, clock=lambda: now[0])
        harness = PipeHarness(mon)
        try:
            day0 = harness.next_msg()["today"]["day"]
            now[0] = T0 + 86400
            snap = self._wait_for(harness, lambda s: s["today"]["day"] != day0)
            self.assertGreater(snap["today"]["day"], day0)
        finally:
            harness.stop()

    def test_write_during_snapshot_read_is_not_missed(self):
        data_dir = self.data_dir
        wrote = []

        def open_with_late_write(path, **kwargs):
            real = store_module.open_store(path, **kwargs)
            original_active = real.active

            def active():
                result = original_active()
                if not wrote:
                    wrote.append(True)
                    with store_module.open_store(data_dir, clock=lambda: T0) as writer:
                        writer.start("Late work", agent="Claude Code")
                return result

            real.active = active
            return real

        mon = monitor.Monitor(data_dir=data_dir, poll_interval=0.1,
                              open_store_fn=open_with_late_write,
                              err_stream=self.err_buf, clock=lambda: T0)
        harness = PipeHarness(mon)
        try:
            snap0 = harness.next_msg()
            self.assertEqual(snap0["today"]["live"], [])
            snap = self._wait_for(
                harness,
                lambda s: [w["title"] for w in s["today"]["live"]] == ["Late work"],
            )
            self.assertEqual(snap["type"], "snapshot")
        finally:
            harness.stop()

    def test_store_open_failure_is_logged_once(self):
        real_dir = os.path.join(self.root, "real-data")
        os.makedirs(real_dir, mode=0o700)
        bad_link = os.path.join(self.root, "bad-data-link")
        os.symlink(real_dir, bad_link)
        mon = monitor.Monitor(data_dir=bad_link, poll_interval=0.05,
                              err_stream=self.err_buf, clock=lambda: T0)
        harness = PipeHarness(mon)
        try:
            snap = harness.next_msg()
            self.assertIsNotNone(snap["error"])
            time.sleep(0.5)  # about ten polls with the store still failing
        finally:
            harness.stop()
        self.assertEqual(self.err_buf.getvalue().count("store open failed"), 1)

    def test_guide_snippets_keep_indentation_and_markers(self):
        fake = FakeConnectModule()
        yaml_snippet = "extensions:\n  ai-monitor:\n    enabled: true\n    cmd: \"/a&b/x\"\n"
        rule = "<!-- ai-monitor:start -->\n## AI Monitor\nUse work_start.\n<!-- ai-monitor:end -->"
        fake.guide = lambda agent_id, *, home=None: {
            "title": "Connect Goose",
            "steps": ["Paste it."],
            "config_snippet": yaml_snippet + "\x07",
            "rule_text": rule,
        }
        mon = monitor.Monitor(data_dir=self.data_dir, connect_module=fake,
                              err_stream=self.err_buf, clock=lambda: T0)
        try:
            res, _snap, _quit = mon.handle_command({"cmd": "guide", "id": "g", "agent": "goose"})
        finally:
            mon.close()
        self.assertTrue(res["ok"])
        self.assertEqual(res["guide"]["config_snippet"], yaml_snippet)
        self.assertEqual(res["guide"]["rule_text"], rule)

    def test_work_command_uses_work_id_only(self):
        w = self._seed("Detail work")
        mon = monitor.Monitor(data_dir=self.data_dir, err_stream=self.err_buf,
                              clock=lambda: T0)
        try:
            res, _s, _q = mon.handle_command({"cmd": "work", "id": "r1", "work_id": w["id"]})
            self.assertTrue(res["ok"])
            self.assertEqual(res["id"], "r1")
            self.assertEqual(res["work"]["id"], w["id"])
            # "id" is only the request id; it is never read as the work id.
            res, _s, _q = mon.handle_command({"cmd": "work", "id": w["id"]})
            self.assertFalse(res["ok"])
            # No alias fields.
            res, _s, _q = mon.handle_command({"command": "refresh", "id": "r2"})
            self.assertFalse(res["ok"])
        finally:
            mon.close()


class TestMonitorSubprocessRoundTrip(MonitorTestBase):
    def test_subprocess_round_trip(self):
        monitor_script = os.path.join(SCRIPTS, "monitor.py")
        env = dict(os.environ)
        env["HOME"] = self.home
        env["XDG_DATA_HOME"] = self.data_home
        env["XDG_CONFIG_HOME"] = self.config_home

        proc = subprocess.Popen(
            [sys.executable, monitor_script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None
            # 1. Startup snapshot
            first_line = proc.stdout.readline()
            self.assertTrue(first_line)
            snap = json.loads(first_line.decode("utf-8"))
            self.assertEqual(snap["v"], 1)
            self.assertEqual(snap["type"], "snapshot")
            self.assertIsNone(snap["error"])

            # 2. Send stats + quit
            proc.stdin.write(b'{"cmd":"stats","id":"sub-1","period":"7d"}\n')
            proc.stdin.write(b'{"cmd":"quit","id":"sub-2"}\n')
            proc.stdin.flush()

            res_stats = json.loads(proc.stdout.readline().decode("utf-8"))
            self.assertEqual(res_stats["type"], "result")
            self.assertEqual(res_stats["id"], "sub-1")
            self.assertTrue(res_stats["ok"])

            snap_after = json.loads(proc.stdout.readline().decode("utf-8"))
            self.assertEqual(snap_after["type"], "snapshot")

            res_quit = json.loads(proc.stdout.readline().decode("utf-8"))
            self.assertEqual(res_quit["type"], "result")
            self.assertEqual(res_quit["id"], "sub-2")
            self.assertTrue(res_quit["ok"])

            rc = proc.wait(timeout=5.0)
            self.assertEqual(rc, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5.0)
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
