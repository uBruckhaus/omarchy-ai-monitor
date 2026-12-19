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
            self.assertEqual(res["days"][0]["works"][0]["id"], w["id"])
            # (read-only: no trailing snapshot)

            # 6. stats
            harness.send({"cmd": "stats", "id": "r3", "period": "30d"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertEqual(res["stats"]["period"], "30d")
            self.assertEqual(res["stats"]["totals"]["works"], 1)
            self.assertIsNone(res["stats"]["totals"]["cost_usd"])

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
                if cmd_obj["cmd"] != "guide":  # guide only answers
                    _ = harness.next_msg()

            # 8. export (Markdown into temp HOME/Documents/AI Monitor; JSON is gone)
            harness.send({"cmd": "export", "id": "e1", "days": 30, "fmt": "markdown"})
            res = harness.next_msg()
            self.assertTrue(res["ok"])
            self.assertTrue(os.path.isfile(res["path"]))
            self.assertEqual(stat.S_IMODE(os.lstat(res["path"]).st_mode), 0o600)
            _ = harness.next_msg()

            harness.send({"cmd": "export", "id": "e2", "days": 7, "fmt": "json"})
            res = harness.next_msg()
            self.assertFalse(res["ok"])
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
            self.assertEqual(snap["agents"], [])  # panel closed: agent files not read
            harness.send({"cmd": "panel", "id": "p", "open": True})
            self.assertTrue(harness.next_msg()["ok"])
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
                mon.handle_command({"cmd": "panel", "id": "p", "open": True})
                snap = mon.build_snapshot()
                expected, _trunc = monitor._sanitize_agents(connect.detect())
            finally:
                mon.close()
        # Plus the payment type set per agent (none here).
        expected = [dict(a, billing=None) for a in expected]
        self.assertEqual(snap["agents"], expected)
        self.assertEqual([a["id"] for a in snap["agents"]], list(connect.AGENT_IDS))
        claude = snap["agents"][0]
        self.assertEqual((claude["id"], claude["installed"], claude["connected"]),
                         ("claude", True, False))
        for a in snap["agents"]:
            self.assertTrue(a["config_path"].startswith(self.home + os.sep)
                            or a["config_path"].startswith(self.config_home + os.sep))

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

    def test_no_alias_fields(self):
        mon = monitor.Monitor(data_dir=self.data_dir, err_stream=self.err_buf,
                              clock=lambda: T0)
        try:
            res, _s, _q = mon.handle_command({"command": "refresh", "id": "r2"})
            self.assertFalse(res["ok"])
        finally:
            mon.close()


class TestMonitorSettingsAndClear(MonitorTestBase):
    def _mon(self):
        return monitor.Monitor(data_dir=self.data_dir, connect_module=FakeConnectModule(),
                               err_stream=self.err_buf)

    def _config(self):
        return os.path.join(self.config_home, "ai-monitor", "config.json")

    def test_read_defaults_without_a_file(self):
        mon = self._mon()
        try:
            res, emit, _q = mon.handle_command({"cmd": "settings", "id": "s1"})
        finally:
            mon.close()
        self.assertTrue(res["ok"])
        self.assertFalse(emit)
        self.assertEqual(
            res["settings"],
            {"retention_days": 365, "agents_read_history": False, "ui_mode": "everyday"},
        )
        self.assertNotIn("problem", res)
        self.assertFalse(os.path.exists(self._config()))  # reading never writes

    def test_write_is_atomic_0600_keeps_other_keys_and_prunes(self):
        folder = os.path.dirname(self._config())
        os.makedirs(folder, mode=0o700)
        with open(self._config(), "w", encoding="utf-8") as fh:
            json.dump({"retention_days": 365, "future_key": "kept"}, fh)
        os.chmod(self._config(), 0o600)
        st = store_module.open_store(self.data_dir)
        try:
            st.log("Old work", "done long ago",
                   started_at=_iso(int(time.time()) - 60 * 86400))
            st.log("New work", "done now")
        finally:
            st.close()
        mon = self._mon()
        try:
            res, emit, _q = mon.handle_command({"cmd": "settings", "id": "s2", "retention_days": 30})
            self.assertTrue(res["ok"], res)
            self.assertTrue(emit)
            self.assertEqual(
                res["settings"],
                {"retention_days": 30, "agents_read_history": False, "ui_mode": "everyday"},
            )
            self.assertEqual(res["pruned"], 1)
            with open(self._config(), encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), {"retention_days": 30, "future_key": "kept"})
            self.assertEqual(stat.S_IMODE(os.stat(self._config()).st_mode), 0o600)
            self.assertEqual([n for n in os.listdir(folder) if n.endswith(".tmp")], [])
            # Forever = null.
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "s3", "retention_days": None})
            self.assertTrue(res["ok"])
            with open(self._config(), encoding="utf-8") as fh:
                self.assertIsNone(json.load(fh)["retention_days"])
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "s4"})
            self.assertIsNone(res["settings"]["retention_days"])
        finally:
            mon.close()

    def test_new_folder_is_0700(self):
        mon = self._mon()
        try:
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "s", "retention_days": 90})
        finally:
            mon.close()
        self.assertTrue(res["ok"], res)
        folder = os.path.dirname(self._config())
        self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self._config()).st_mode), 0o600)

    def test_bad_values_are_refused_and_nothing_written(self):
        mon = self._mon()
        try:
            for value in (0, 7, -30, "30", True, 1.5, [30], 36500):
                with self.subTest(value=value):
                    res, emit, _q = mon.handle_command(
                        {"cmd": "settings", "id": "b", "retention_days": value})
                    self.assertFalse(res["ok"])
                    self.assertFalse(emit)
        finally:
            mon.close()
        self.assertFalse(os.path.exists(self._config()))

    def test_symlinked_file_or_folder_is_refused(self):
        folder = os.path.dirname(self._config())
        elsewhere = os.path.join(self.root, "elsewhere")
        os.makedirs(elsewhere, mode=0o700)
        target = os.path.join(elsewhere, "target.json")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write("{}")
        os.makedirs(folder, mode=0o700)
        os.symlink(target, self._config())
        mon = self._mon()
        try:
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "l", "retention_days": 30})
            self.assertFalse(res["ok"])
            self.assertIn("not a plain file", res["message"])
            with open(target, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "{}")
            os.unlink(self._config())
            os.rmdir(folder)
            os.symlink(elsewhere, folder)
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "l2", "retention_days": 30})
            self.assertFalse(res["ok"])
            self.assertIn("not a plain folder", res["message"])
            self.assertEqual(sorted(os.listdir(elsewhere)), ["target.json"])
        finally:
            mon.close()

    def test_unusable_file_is_reported_and_never_replaced(self):
        folder = os.path.dirname(self._config())
        os.makedirs(folder, mode=0o700)
        with open(self._config(), "w", encoding="utf-8") as fh:
            fh.write("{broken")
        mon = self._mon()
        try:
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "u"})
            self.assertTrue(res["ok"])
            self.assertIn("cannot be used", res["problem"])
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "u2", "retention_days": 365})
            self.assertFalse(res["ok"], res)
            self.assertIn("cannot be used", res["problem"])
            with open(self._config(), encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "{broken")
        finally:
            mon.close()

    def test_agents_read_history_is_off_by_default_and_saved(self):
        folder = os.path.dirname(self._config())
        os.makedirs(folder, mode=0o700)
        with open(self._config(), "w", encoding="utf-8") as fh:
            json.dump({"retention_days": 90, "future_key": "kept"}, fh)
        os.chmod(self._config(), 0o600)
        mon = self._mon()
        try:
            self.assertIs(mon.build_snapshot()["agents_read_history"], False)
            res, emit, _q = mon.handle_command(
                {"cmd": "settings", "id": "r1", "agents_read_history": True})
            self.assertTrue(res["ok"], res)
            self.assertTrue(emit)
            self.assertEqual(
                res["settings"],
                {"retention_days": 90, "agents_read_history": True, "ui_mode": "everyday"},
            )
            self.assertEqual(res["pruned"], 0)
            with open(self._config(), encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), {"retention_days": 90, "future_key": "kept",
                                                 "agents_read_history": True})
            self.assertEqual(stat.S_IMODE(os.stat(self._config()).st_mode), 0o600)
            self.assertIs(store_module.agents_read_history(), True)
            self.assertIs(mon.build_snapshot()["agents_read_history"], True)
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "r2"})
            self.assertIs(res["settings"]["agents_read_history"], True)
            res, _e, _q = mon.handle_command(
                {"cmd": "settings", "id": "r3", "agents_read_history": False})
            self.assertTrue(res["ok"], res)
            self.assertIs(res["settings"]["agents_read_history"], False)
            # ui_mode switch
            res, emit, _q = mon.handle_command(
                {"cmd": "settings", "id": "m1", "ui_mode": "developer"})
            self.assertTrue(res["ok"], res)
            self.assertTrue(emit)
            self.assertEqual(res["settings"]["ui_mode"], "developer")
            self.assertEqual(mon.build_snapshot()["ui_mode"], "developer")
            bad_m, emit_bad, _q = mon.handle_command(
                {"cmd": "settings", "id": "m2", "ui_mode": "hacker"})
            self.assertFalse(bad_m["ok"])
            self.assertFalse(emit_bad)
            # quick_log + history search query
            ql, emit_ql, _q = mon.handle_command({
                "cmd": "quick_log",
                "id": "q1",
                "title": "Plan summer holiday",
                "summary": "Compared train routes to Italy.",
                "topic": "Travel",
                "agent": "ChatGPT Web",
                "duration_minutes": 10,
            })
            self.assertTrue(ql["ok"], ql)
            self.assertTrue(emit_ql)
            self.assertEqual(ql["work"]["title"], "Plan summer holiday")
            self.assertEqual(ql["work"]["agent"], "ChatGPT Web")
            hist, _eh, _q = mon.handle_command({"cmd": "history", "id": "h1", "days": 7, "query": "Italy"})
            self.assertTrue(hist["ok"], hist)
            self.assertEqual(sum(len(d["works"]) for d in hist["days"]), 1)
            hist_none, _eh2, _q = mon.handle_command({"cmd": "history", "id": "h2", "days": 7, "query": "nonexistentxyz"})
            self.assertTrue(hist_none["ok"])
            self.assertEqual(sum(len(d["works"]) for d in hist_none["days"]), 0)
            self.assertIs(store_module.agents_read_history(), False)
        finally:
            mon.close()

    def test_agents_read_history_bad_values_write_nothing(self):
        mon = self._mon()
        try:
            for value in (1, 0, "true", None, [True], {"on": True}):
                with self.subTest(value=value):
                    res, emit, _q = mon.handle_command(
                        {"cmd": "settings", "id": "b", "agents_read_history": value})
                    self.assertFalse(res["ok"])
                    self.assertFalse(emit)
            # A bad retention_days next to it: nothing is written either.
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "b2", "retention_days": 7,
                                              "agents_read_history": True})
            self.assertFalse(res["ok"])
        finally:
            mon.close()
        self.assertFalse(os.path.exists(self._config()))

    def test_agents_read_history_unusable_file_reads_off_and_is_not_replaced(self):
        folder = os.path.dirname(self._config())
        os.makedirs(folder, mode=0o700)
        with open(self._config(), "w", encoding="utf-8") as fh:
            fh.write('{"agents_read_history": true,')
        mon = self._mon()
        try:
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "u"})
            self.assertIs(res["settings"]["agents_read_history"], False)
            self.assertIs(mon.build_snapshot()["agents_read_history"], False)
            res, _e, _q = mon.handle_command(
                {"cmd": "settings", "id": "u2", "agents_read_history": True})
            self.assertFalse(res["ok"])
            with open(self._config(), encoding="utf-8") as fh:
                self.assertEqual(fh.read(), '{"agents_read_history": true,')
            # Group-writable: off, and never overwritten.
            with open(self._config(), "w", encoding="utf-8") as fh:
                json.dump({"agents_read_history": True}, fh)
            os.chmod(self._config(), 0o620)
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "u3"})
            self.assertIs(res["settings"]["agents_read_history"], False)
            res, _e, _q = mon.handle_command(
                {"cmd": "settings", "id": "u4", "agents_read_history": False})
            self.assertFalse(res["ok"])
        finally:
            mon.close()

    def test_clear_all_needs_confirm_and_keeps_open_works(self):
        st = store_module.open_store(self.data_dir)
        try:
            st.log("Finished", "done")
            st.start("Running")
        finally:
            st.close()
        mon = self._mon()
        try:
            res, _e, _q = mon.handle_command({"cmd": "clear_all", "id": "c0"})
            self.assertFalse(res["ok"])
            res, _e, _q = mon.handle_command({"cmd": "clear_all", "id": "c1", "confirm": "yes"})
            self.assertFalse(res["ok"])
            res, emit, _q = mon.handle_command({"cmd": "clear_all", "id": "c2", "confirm": True})
            self.assertTrue(res["ok"], res)
            self.assertTrue(emit)
            self.assertEqual(res["deleted"], 1)
            snap = mon.build_snapshot()
            self.assertEqual([w["title"] for w in snap["today"]["live"]], ["Running"])
            self.assertEqual(snap["today"]["done"], [])
        finally:
            mon.close()


class TestMonitorTopics(MonitorTestBase):
    """Settings → Topics: topic_mute / topic_delete and the topics in the settings result."""

    def _mon(self):
        return monitor.Monitor(data_dir=self.data_dir, connect_module=FakeConnectModule(),
                               err_stream=self.err_buf)

    def _path(self):
        return os.path.join(self.config_home, "ai-monitor", "config.json")

    def _config(self):
        with open(self._path(), encoding="utf-8") as fh:
            return json.load(fh)

    def _seed(self):
        st = store_module.open_store(self.data_dir)
        try:
            st.log("Fix the header", "Done.", topic="Website")
            st.log("New photos", "Done.", topic="website")
            st.log("Write the newsletter", "Done.", topic="Newsletter")
            st.start("Still running", topic="Website")
        finally:
            st.close()

    def test_settings_result_lists_topics_and_muted_ones(self):
        self._seed()
        mon = self._mon()
        try:
            res, emit, _q = mon.handle_command({"cmd": "settings", "id": "s"})
            self.assertTrue(res["ok"])
            self.assertFalse(emit)
            self.assertEqual(res["muted_topics"], [])
            self.assertEqual(res["topics"], [
                {"id": "newsletter".encode().hex(), "topic": "Newsletter", "key": "newsletter",
                 "works": 1, "muted": False},
                {"id": "website".encode().hex(), "topic": "website", "key": "website",
                 "works": 2, "muted": False},
            ])
        finally:
            mon.close()

    def test_topic_mute_writes_config_and_stops_recording(self):
        self._seed()
        folder = os.path.dirname(self._path())
        os.makedirs(folder, mode=0o700, exist_ok=True)
        with open(self._path(), "w", encoding="utf-8") as fh:
            json.dump({"retention_days": 90, "future_key": "kept"}, fh)
        os.chmod(self._path(), 0o600)
        mon = self._mon()
        try:
            res, emit, _q = mon.handle_command({"cmd": "topic_mute", "id": "m1",
                                               "topic": "  WEBSITE ", "mute": True})
            self.assertTrue(res["ok"], res)
            self.assertTrue(emit)
            self.assertEqual(res["muted_topics"], ["website"])
            self.assertEqual(self._config(), {"retention_days": 90, "future_key": "kept",
                                              "muted_topics": ["website"]})
            self.assertEqual(stat.S_IMODE(os.stat(self._path()).st_mode), 0o600)
            self.assertEqual([n for n in os.listdir(folder) if n.endswith(".tmp")], [])
            website = [t for t in res["topics"] if t["key"] == "website"][0]
            self.assertEqual((website["muted"], website["works"]), (True, 2))
            # Twice is fine; a muted topic that has no works is listed too.
            mon.handle_command({"cmd": "topic_mute", "id": "m2", "topic": "Website", "mute": True})
            res, _e, _q = mon.handle_command({"cmd": "topic_mute", "id": "m3",
                                              "topic": "Holiday trip", "mute": True})
            self.assertEqual(res["muted_topics"], ["website", "holiday trip"])
            self.assertIn({"id": "holiday trip".encode().hex(), "topic": "holiday trip",
                           "key": "holiday trip", "works": 0, "muted": True}, res["topics"])
            st = store_module.open_store(self.data_dir)
            try:
                with self.assertRaises(store_module.TopicMuted):
                    st.log("Another", "Done.", topic="Website")
            finally:
                st.close()
            res, _e, _q = mon.handle_command({"cmd": "topic_mute", "id": "m4",
                                              "topic": "website", "mute": False})
            self.assertTrue(res["ok"])
            self.assertEqual(self._config()["muted_topics"], ["holiday trip"])
        finally:
            mon.close()

    def test_topic_ids_keep_markup_characters(self):
        mon = self._mon()
        try:
            st = store_module.open_store(self.data_dir)
            try:
                st.log("Taxes", "Done.", topic="Tax & Finance")
                st.log("Quiz", "Done.", topic="QA")
            finally:
                st.close()
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "s"})
            row = [t for t in res["topics"] if t["topic"] == "Tax Finance"][0]
            self.assertEqual(bytes.fromhex(row["id"]).decode(), "tax & finance")
            res, _e, _q = mon.handle_command({"cmd": "topic_mute", "id": "m", "topic_id": row["id"],
                                              "mute": True})
            self.assertTrue(res["ok"], res)
            self.assertEqual(self._config()["muted_topics"], ["tax & finance"])
            res, _e, _q = mon.handle_command({"cmd": "topic_delete", "id": "d", "confirm": True,
                                              "topic_id": row["id"]})
            self.assertEqual(res["deleted"], 1)
            for bad in ("zz", "abc", "", 5, "41" * 300):
                res, _e, _q = mon.handle_command({"cmd": "topic_mute", "id": "b", "topic_id": bad,
                                                  "mute": True})
                self.assertFalse(res["ok"], bad)
        finally:
            mon.close()

    def test_bad_topic_mute_values_are_refused(self):
        mon = self._mon()
        try:
            for cmd in ({"topic": "Website"}, {"topic": "Website", "mute": "yes"},
                        {"topic": "", "mute": True}, {"topic": "   ", "mute": True},
                        {"topic": 5, "mute": True}, {"mute": True}):
                with self.subTest(cmd=cmd):
                    res, emit, _q = mon.handle_command(dict(cmd, cmd="topic_mute", id="x"))
                    self.assertFalse(res["ok"])
                    self.assertFalse(emit)
        finally:
            mon.close()
        self.assertFalse(os.path.exists(self._path()))

    def test_at_most_100_muted_topics(self):
        folder = os.path.dirname(self._path())
        os.makedirs(folder, mode=0o700)
        with open(self._path(), "w", encoding="utf-8") as fh:
            json.dump({"muted_topics": [f"topic {i}" for i in range(100)]}, fh)
        os.chmod(self._path(), 0o600)
        mon = self._mon()
        try:
            res, _e, _q = mon.handle_command({"cmd": "topic_mute", "id": "x",
                                              "topic": "One more", "mute": True})
            self.assertFalse(res["ok"])
            res, _e, _q = mon.handle_command({"cmd": "topic_mute", "id": "y",
                                              "topic": "topic 5", "mute": False})
            self.assertTrue(res["ok"], res)
            self.assertEqual(len(self._config()["muted_topics"]), 99)
        finally:
            mon.close()

    def test_unsafe_config_is_refused(self):
        folder = os.path.dirname(self._path())
        os.makedirs(folder, mode=0o700)
        with open(self._path(), "w", encoding="utf-8") as fh:
            json.dump({"retention_days": 30}, fh)
        os.chmod(self._path(), 0o666)
        mon = self._mon()
        try:
            res, emit, _q = mon.handle_command({"cmd": "topic_mute", "id": "u",
                                               "topic": "Website", "mute": True})
            self.assertFalse(res["ok"])
            self.assertFalse(emit)
            self.assertIn("Other accounts", res["message"])
            os.chmod(self._path(), 0o600)
            with open(self._path(), "w", encoding="utf-8") as fh:
                fh.write("{broken")
            res, _e, _q = mon.handle_command({"cmd": "topic_mute", "id": "u2",
                                              "topic": "Website", "mute": True})
            self.assertFalse(res["ok"])
            with open(self._path(), encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "{broken")
        finally:
            mon.close()

    def test_topic_delete_needs_confirm(self):
        self._seed()
        mon = self._mon()
        try:
            for extra in ({}, {"confirm": "yes"}, {"confirm": 1}):
                with self.subTest(extra=extra):
                    res, emit, _q = mon.handle_command(dict(extra, cmd="topic_delete", id="d",
                                                            topic="Website"))
                    self.assertFalse(res["ok"])
                    self.assertFalse(emit)
            res, _e, _q = mon.handle_command({"cmd": "topic_delete", "id": "d0", "topic": "",
                                              "confirm": True})
            self.assertFalse(res["ok"])
            res, emit, _q = mon.handle_command({"cmd": "topic_delete", "id": "d1",
                                               "topic": "WEBSITE", "confirm": True})
            self.assertTrue(res["ok"], res)
            self.assertTrue(emit)
            self.assertEqual(res["deleted"], 2)
            self.assertEqual([t["key"] for t in res["topics"]], ["newsletter"])
            snap = mon.build_snapshot()
            self.assertEqual([w["title"] for w in snap["today"]["live"]], ["Still running"])
            self.assertEqual([w["title"] for w in snap["today"]["done"]], ["Write the newsletter"])
        finally:
            mon.close()
        self.assertFalse(os.path.exists(self._path()))  # deleting writes no config


class TestMonitorBilling(MonitorTestBase):
    def _mon(self):
        return monitor.Monitor(data_dir=self.data_dir, connect_module=FakeConnectModule(),
                               err_stream=self.err_buf)

    def _config(self):
        with open(os.path.join(self.config_home, "ai-monitor", "config.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def test_billing_is_written_shown_and_copied_into_new_works(self):
        mon = self._mon()
        try:
            res, _e, _q = mon.handle_command({"cmd": "settings", "id": "s", "retention_days": 90})
            self.assertTrue(res["ok"])
            res, emit, _q = mon.handle_command({"cmd": "billing", "id": "b1", "agent": "claude",
                                               "type": "subscription", "plan": "Claude <Max>"})
            self.assertTrue(res["ok"], res)
            self.assertTrue(emit)
            self.assertEqual(res["billing"], {"type": "subscription", "plan": "Claude Max"})
            self.assertEqual(self._config(), {"retention_days": 90,
                                              "billing": {"claude": {"type": "subscription",
                                                                     "plan": "Claude Max"}}})
            path = os.path.join(self.config_home, "ai-monitor", "config.json")
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            mon.handle_command({"cmd": "panel", "id": "p", "open": True})
            snap = mon.build_snapshot()
            claude = [a for a in snap["agents"] if a["id"] == "claude"][0]
            self.assertEqual(claude["billing"]["type"], "subscription")
            # A new work of that agent carries it; the plan only for subscriptions.
            st = store_module.open_store(self.data_dir)
            try:
                self.assertEqual(st.start("Write the newsletter", agent="claude-code")["billing"],
                                 "subscription")
            finally:
                st.close()
            snap = mon.build_snapshot()
            self.assertEqual(snap["today"]["live"][0]["billing"], "subscription")
            self.assertEqual(snap["today"]["live"][0]["billing_plan"], "Claude Max")
            res, _e, _q = mon.handle_command({"cmd": "billing", "id": "b2", "agent": "codex",
                                              "type": "per_use", "plan": "dropped"})
            self.assertEqual(res["billing"], {"type": "per_use", "plan": None})
            # Not set removes the entry.
            res, _e, _q = mon.handle_command({"cmd": "billing", "id": "b3", "agent": "claude",
                                              "type": None})
            self.assertTrue(res["ok"])
            self.assertIsNone(res["billing"])
            self.assertEqual(self._config()["billing"], {"codex": {"type": "per_use"}})
            stats = mon.handle_command({"cmd": "stats", "id": "st", "period": "7d"})[0]["stats"]
            self.assertEqual([b["key"] for b in stats["by_billing"]], ["subscription"])
        finally:
            mon.close()

    def test_bad_billing_values_are_refused(self):
        mon = self._mon()
        try:
            for cmd in ({"agent": "zed", "type": "free"}, {"agent": "claude", "type": "cheap"},
                        {"agent": "claude", "type": "subscription", "plan": 5},
                        {"agent": None, "type": "free"}, {"type": "free"}):
                with self.subTest(cmd=cmd):
                    res, emit, _q = mon.handle_command(dict(cmd, cmd="billing", id="x"))
                    self.assertFalse(res["ok"])
                    self.assertFalse(emit)
        finally:
            mon.close()
        self.assertFalse(os.path.exists(os.path.join(self.config_home, "ai-monitor", "config.json")))


class TestMonitorM6ReviewFixes(MonitorTestBase):
    """Milestone 6 review fixes (each test failed before its fix)."""

    def _counting_fake(self):
        fake = FakeConnectModule()
        calls = [0]
        real_detect = fake.detect

        def counting_detect(*, home=None):
            calls[0] += 1
            return real_detect(home=home)

        fake.detect = counting_detect
        return fake, calls

    def test_agent_files_are_read_only_while_the_panel_is_open(self):
        fake, calls = self._counting_fake()
        now = [T0]
        mon = monitor.Monitor(data_dir=self.data_dir, connect_module=fake,
                              err_stream=self.err_buf, clock=lambda: now[0])
        try:
            snap = mon.build_snapshot()  # start, for the bar only
            self.assertEqual(calls[0], 0)
            self.assertEqual(snap["agents"], [])
            now[0] += 3600
            mon.build_snapshot()  # database changes, panel closed
            self.assertEqual(calls[0], 0)
            res, emit, _q = mon.handle_command({"cmd": "panel", "id": "p1", "open": True})
            self.assertTrue(res["ok"])
            self.assertTrue(emit)
            snap = mon.build_snapshot()
            self.assertEqual(calls[0], 1)
            self.assertEqual(len(snap["agents"]), 1)
            now[0] += 30
            mon.build_snapshot()
            self.assertEqual(calls[0], 1)
            now[0] += 31  # 61 s while open
            mon.build_snapshot()
            self.assertEqual(calls[0], 2)
            res, emit, _q = mon.handle_command({"cmd": "panel", "id": "p2", "open": False})
            self.assertTrue(res["ok"])
            self.assertFalse(emit)
            now[0] += 3600
            snap = mon.build_snapshot()
            self.assertEqual(calls[0], 2)  # closed: no reads, the last list is kept
            self.assertEqual(len(snap["agents"]), 1)
            # Explicit actions read them again, open or not.
            for i, cmd in enumerate(({"cmd": "refresh"}, {"cmd": "connect", "agent": "claude"},
                                     {"cmd": "disconnect", "agent": "claude"}, {"cmd": "undo"})):
                with self.subTest(cmd=cmd["cmd"]):
                    mon.handle_command(dict(cmd, id="x"))
                    snap = mon.build_snapshot()
                    self.assertEqual(calls[0], 3 + i)
                    self.assertEqual(snap["agents"][0]["connected"], fake.connected)
            res, _e, _q = mon.handle_command({"cmd": "panel", "id": "p3", "open": "yes"})
            self.assertFalse(res["ok"])
        finally:
            mon.close()

    def test_read_only_commands_push_no_snapshot_and_work_is_gone(self):
        mon = monitor.Monitor(data_dir=self.data_dir, connect_module=FakeConnectModule(),
                              err_stream=self.err_buf, clock=lambda: T0)
        try:
            for cmd in ({"cmd": "history"}, {"cmd": "stats", "period": "30d"},
                        {"cmd": "guide", "agent": "codex"}):
                with self.subTest(cmd=cmd["cmd"]):
                    res, emit, _q = mon.handle_command(dict(cmd, id="r"))
                    self.assertTrue(res["ok"], res)
                    self.assertFalse(emit)
            res, _e, _q = mon.handle_command({"cmd": "work", "id": "w", "work_id": "w-1"})
            self.assertFalse(res["ok"])
            self.assertIn("Unknown command", res["message"])
        finally:
            mon.close()
        self.assertFalse(hasattr(monitor, "MAX_NOTES"))

    def test_json_export_is_refused(self):
        mon = monitor.Monitor(data_dir=self.data_dir, connect_module=FakeConnectModule(),
                              err_stream=self.err_buf, clock=lambda: T0)
        try:
            res, _e, _q = mon.handle_command({"cmd": "export", "id": "e", "days": 7, "fmt": "json"})
        finally:
            mon.close()
        self.assertFalse(res["ok"])
        docs = os.path.join(self.home, "Documents", "AI Monitor")
        self.assertFalse(os.path.exists(docs) and os.listdir(docs))

    def _orphan(self, proc_root, title):
        with store_module.open_store(self.data_dir, clock=lambda: T0,
                                     proc_root=proc_root) as writer:
            return writer.start(title, agent="claude-code", owner_pid=424242,
                                owner_starttime=7)

    def test_orphans_are_closed_at_start(self):
        proc_root = os.path.join(self.root, "proc")  # empty: every owner is gone
        os.makedirs(proc_root)
        self._orphan(proc_root, "Crashed agent work")

        def opener(data_dir, **kw):
            return store_module.open_store(data_dir, proc_root=proc_root, **kw)

        mon = monitor.Monitor(data_dir=self.data_dir, open_store_fn=opener,
                              connect_module=FakeConnectModule(), poll_interval=5.0,
                              err_stream=self.err_buf, clock=lambda: T0)
        harness = PipeHarness(mon)
        try:
            snap = harness.next_msg()
            self.assertEqual(snap["today"]["live"], [])
            self.assertEqual([w["outcome"] for w in snap["today"]["done"]], ["auto_closed"])
        finally:
            harness.stop()

    def test_orphans_are_closed_every_60_s_while_works_are_live(self):
        proc_root = os.path.join(self.root, "proc")
        os.makedirs(proc_root)
        now = [T0]
        checks = [0]

        def opener(data_dir, **kw):
            st = store_module.open_store(data_dir, proc_root=proc_root, **kw)
            real = st.auto_close_orphans

            def counting():
                checks[0] += 1
                return real()

            st.auto_close_orphans = counting
            return st

        mon = monitor.Monitor(data_dir=self.data_dir, open_store_fn=opener,
                              connect_module=FakeConnectModule(),
                              err_stream=self.err_buf, clock=lambda: now[0])
        try:
            self.assertEqual(mon.check_orphans(force=True), 0)  # start
            self.assertEqual(checks[0], 1)
            mon.build_snapshot()  # nothing live
            now[0] += 120
            self.assertFalse(mon.poll())
            self.assertEqual(checks[0], 1)  # no live works: no /proc reads
            self._orphan(proc_root, "Crashed later")
            self.assertTrue(mon.poll())  # database changed
            snap = mon.build_snapshot()
            self.assertEqual(len(snap["today"]["live"]), 1)
            now[0] += 10
            mon.poll()  # live works, and the last check was 130 s ago
            self.assertEqual(checks[0], 2)
            snap = mon.build_snapshot()
            self.assertEqual(snap["today"]["live"], [])
            self.assertEqual(snap["today"]["done"][0]["outcome"], "auto_closed")
        finally:
            mon.close()

    def test_orphan_checks_are_spaced_60_s_apart(self):
        proc_root = os.path.join(self.root, "proc")
        os.makedirs(proc_root)
        os.makedirs(os.path.join(proc_root, "424242"))
        with open(os.path.join(proc_root, "424242", "stat"), "w") as fh:
            fh.write("424242 (python3) S " + " ".join(["0"] * 18) + " 7 0 0\n")
        now = [T0]
        checks = [0]

        def opener(data_dir, **kw):
            st = store_module.open_store(data_dir, proc_root=proc_root, **kw)
            real = st.auto_close_orphans

            def counting():
                checks[0] += 1
                return real()

            st.auto_close_orphans = counting
            return st

        self._orphan(proc_root, "Still running")
        mon = monitor.Monitor(data_dir=self.data_dir, open_store_fn=opener,
                              connect_module=FakeConnectModule(),
                              err_stream=self.err_buf, clock=lambda: now[0])
        try:
            mon.check_orphans(force=True)
            snap = mon.build_snapshot()
            self.assertEqual(len(snap["today"]["live"]), 1)  # owner alive
            for step in (20, 20, 19):
                now[0] += step
                mon.poll()
            self.assertEqual(checks[0], 1)
            now[0] += 2
            mon.poll()
            self.assertEqual(checks[0], 2)
        finally:
            mon.close()

    def _config(self):
        return os.path.join(self.config_home, "ai-monitor", "config.json")

    def test_damaged_or_unsafe_config_is_never_overwritten(self):
        folder = os.path.dirname(self._config())
        os.makedirs(folder, mode=0o700)
        mon = monitor.Monitor(data_dir=self.data_dir, connect_module=FakeConnectModule(),
                              err_stream=self.err_buf)
        try:
            for content, mode in (('{"retention_days": null, oops', 0o600),
                                  ('[1, 2]', 0o600),
                                  ('{"retention_days": null}', 0o620),
                                  ('{"retention_days": null}', 0o602)):
                with self.subTest(content=content, mode=oct(mode)):
                    with open(self._config(), "w", encoding="utf-8") as fh:
                        fh.write(content)
                    os.chmod(self._config(), mode)
                    for cmd in ({"cmd": "billing", "agent": "claude", "type": "free"},
                                {"cmd": "settings", "retention_days": 30}):
                        res, emit, _q = mon.handle_command(dict(cmd, id="x"))
                        self.assertFalse(res["ok"], res)
                        self.assertFalse(emit)
                        self.assertTrue(res["message"])
                        with open(self._config(), encoding="utf-8") as fh:
                            self.assertEqual(fh.read(), content)
                        self.assertEqual(stat.S_IMODE(os.stat(self._config()).st_mode), mode)
                    res, _e, _q = mon.handle_command({"cmd": "settings", "id": "r"})
                    self.assertIn("problem", res)
                    self.assertNotIn("writes a new one", res["problem"])
            os.chmod(self._config(), 0o600)
            with mock.patch.object(monitor.os, "geteuid", return_value=os.geteuid() + 1):
                with self.assertRaises(monitor.SettingsError):
                    monitor.write_settings(30)
        finally:
            mon.close()

    def test_stats_by_billing_carries_the_plan(self):
        raw = {"period": "7d", "totals": {}, "by_agent": [], "by_topic": [], "daily": [],
               "by_billing": [
                   {"key": "subscription", "plan": "Claude <Max>", "works": 2, "active_seconds": 60},
                   {"key": "subscription", "plan": None, "works": 1, "active_seconds": 30},
                   {"key": "per_use", "plan": "dropped", "works": 1, "active_seconds": 5}]}
        clean, _t = monitor._sanitize_stats(raw)
        self.assertEqual([(b["key"], b["plan"]) for b in clean["by_billing"]],
                         [("subscription", "Claude Max"), ("subscription", None), ("per_use", None)])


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

            # stats only answers: the next line is the quit result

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


class TestMonitorTopicGroups(MonitorTestBase):
    """Task 07: topic_groups config write preserves other keys, reset removes key, CRUD & filters."""

    def _mon(self):
        return monitor.Monitor(data_dir=self.data_dir, connect_module=FakeConnectModule(),
                               err_stream=self.err_buf)

    def _cfg_path(self):
        return os.path.join(self.config_home, "ai-monitor", "config.json")

    def _read_cfg(self):
        with open(self._cfg_path(), encoding="utf-8") as fh:
            return json.load(fh)

    def test_config_write_keeps_other_keys_and_reset_removes_topic_groups(self):
        folder = os.path.dirname(self._cfg_path())
        os.makedirs(folder, mode=0o700, exist_ok=True)
        with open(self._cfg_path(), "w", encoding="utf-8") as fh:
            json.dump({
                "retention_days": 90,
                "agents_read_history": True,
                "muted_topics": ["secret"],
                "billing": {"claude": {"type": "subscription", "plan": "Claude Max"}},
                "other_app_flag": {"keep": 42},
            }, fh)
        os.chmod(self._cfg_path(), 0o600)

        mon = self._mon()
        try:
            # Add group
            res, emit, _q = mon.handle_command({
                "cmd": "topic_group_add", "id": "g1",
                "name": "Client work", "color": "#AABBCC", "icon": "work",
            })
            self.assertTrue(res["ok"], res)
            self.assertTrue(emit)
            new_id = res["group_id"]
            self.assertRegex(new_id, r"^g-[0-9a-f]{8}$")

            cfg = self._read_cfg()
            self.assertEqual(cfg["retention_days"], 90)
            self.assertIs(cfg["agents_read_history"], True)
            self.assertEqual(cfg["muted_topics"], ["secret"])
            self.assertEqual(cfg["billing"]["claude"]["plan"], "Claude Max")
            self.assertEqual(cfg["other_app_flag"], {"keep": 42})
            self.assertIn("topic_groups", cfg)
            self.assertEqual(cfg["topic_groups"]["version"], 1)
            # Untouched default groups are written with "" color and icon (§8.9)
            self.assertEqual(cfg["topic_groups"]["groups"][0]["color"], "")
            self.assertEqual(cfg["topic_groups"]["groups"][0]["icon"], "")
            self.assertEqual(cfg["topic_groups"]["groups"][-1]["id"], new_id)
            self.assertEqual(cfg["topic_groups"]["groups"][-1]["color"], "#aabbcc")

            # Rename, move up, add valid rule, reject invalid regex
            res, _e, _q = mon.handle_command({
                "cmd": "topic_group_update", "id": "g2",
                "group_id": new_id, "name": "Clients", "icon": "star",
            })
            self.assertTrue(res["ok"], res)
            res, _e, _q = mon.handle_command({
                "cmd": "topic_group_move", "id": "g3",
                "group_id": new_id, "direction": "up",
            })
            self.assertTrue(res["ok"], res)
            self.assertEqual(self._read_cfg()["topic_groups"]["groups"][-2]["id"], new_id)

            bad_rx, emit_bad, _q = mon.handle_command({
                "cmd": "topic_group_rule_add", "id": "g4",
                "group_id": new_id, "field": "topic", "match": "regex", "text": "(",
            })
            self.assertFalse(bad_rx["ok"])
            self.assertFalse(emit_bad)

            bad_rx2, _e2, _q2 = mon.handle_command({
                "cmd": "topic_group_rule_add", "id": "g4b",
                "group_id": new_id, "field": "topic", "match": "regex", "text": "^acme\\b",
            })
            self.assertFalse(bad_rx2["ok"])

            good_rx, _e, _q = mon.handle_command({
                "cmd": "topic_group_rule_add", "id": "g5",
                "group_id": new_id, "field": "topic", "match": "regex", "text": "^acme(?: |$)",
            })
            self.assertTrue(good_rx["ok"], good_rx)

            # Pin topic and unpin
            pin_res, _e, _q = mon.handle_command({
                "cmd": "topic_group_pin", "id": "g6",
                "topic": "Big Project", "group_id": new_id,
            })
            self.assertTrue(pin_res["ok"], pin_res)
            saved_grp = next(g for g in self._read_cfg()["topic_groups"]["groups"] if g["id"] == new_id)
            self.assertEqual(saved_grp["topics"], ["big project"])

            # Delete requires confirm
            del_no, _e, _q = mon.handle_command({
                "cmd": "topic_group_delete", "id": "g7", "group_id": new_id,
            })
            self.assertFalse(del_no["ok"])
            del_ok, _e, _q = mon.handle_command({
                "cmd": "topic_group_delete", "id": "g8", "group_id": new_id, "confirm": True,
            })
            self.assertTrue(del_ok["ok"], del_ok)
            self.assertNotIn(new_id, [g["id"] for g in self._read_cfg()["topic_groups"]["groups"]])

            # Reset removes topic_groups key and preserves all other keys
            reset_res, emit_reset, _q = mon.handle_command({"cmd": "topic_groups_reset", "id": "g9"})
            self.assertTrue(reset_res["ok"], reset_res)
            self.assertTrue(emit_reset)
            self.assertFalse(reset_res["topic_groups_custom"])
            cfg_after = self._read_cfg()
            self.assertNotIn("topic_groups", cfg_after)
            self.assertEqual(cfg_after["retention_days"], 90)
            self.assertEqual(cfg_after["other_app_flag"], {"keep": 42})
        finally:
            mon.close()

    def test_history_stats_export_with_group_and_csv(self):
        with store_module.open_store(self.data_dir) as st:
            st.log("Plugin bug", "Fixed", topic="Maprisma", agent="Claude Code", duration_minutes=20)
            st.log("Random note", "Done", topic="MiscStuff", agent="Gemini CLI", duration_minutes=10)

        mon = self._mon()
        try:
            snap = mon.build_snapshot()
            self.assertIn("topic_groups", snap)
            self.assertEqual(len(snap["topic_groups"]), 8)

            h_all, _e, _q = mon.handle_command({"cmd": "history", "id": "h1", "days": 30})
            self.assertTrue(h_all["ok"])
            self.assertEqual([u["key"] for u in h_all["uncategorised_topics"]], ["miscstuff"])

            h_code, _e, _q = mon.handle_command({"cmd": "history", "id": "h2", "days": 30, "group": "coding"})
            self.assertTrue(h_code["ok"])
            self.assertEqual(sum(len(d["works"]) for d in h_code["days"]), 1)

            st_res, _e, _q = mon.handle_command({"cmd": "stats", "id": "s1", "period": "7d", "group": "coding"})
            self.assertTrue(st_res["ok"])
            self.assertEqual(st_res["stats"]["totals"]["works"], 1)
            self.assertEqual([g["id"] for g in st_res["stats"]["by_group"]], ["coding"])

            exp_csv, _e, _q = mon.handle_command({"cmd": "export", "id": "e1", "days": 30, "fmt": "csv", "group": "coding"})
            self.assertTrue(exp_csv["ok"], exp_csv)
            self.assertTrue(exp_csv["path"].endswith(".csv"))
            with open(exp_csv["path"], encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("Plugin bug", content)
            self.assertNotIn("Random note", content)
        finally:
            mon.close()

    def test_config_lock_size_cap_and_total_pinned_topics(self):
        import fcntl
        # 1. Lock file created 0600 and actually locked with flock during change()
        lock_path = self._cfg_path() + ".lock"
        lock_checked = []

        def verify_locked(data):
            with open(lock_path, "rb+") as probe:
                try:
                    fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    lock_checked.append(False)
                    fcntl.flock(probe.fileno(), fcntl.LOCK_UN)
                except BlockingIOError:
                    lock_checked.append(True)
            data["retention_days"] = 90

        monitor.write_config(verify_locked)
        self.assertEqual(lock_checked, [True])
        self.assertEqual(stat.S_IMODE(os.lstat(lock_path).st_mode), 0o600)

        # 2. Symlink lock file is refused without modifying config.json
        os.unlink(lock_path)
        target = os.path.join(self.root, "lock-target")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write("")
        os.symlink(target, lock_path)
        with self.assertRaises(monitor.SettingsError):
            monitor.write_settings(30)
        self.assertEqual(self._read_cfg()["retention_days"], 90)
        os.unlink(lock_path)

        # 3. > 64 KiB config write is refused; existing file stays intact (§8.2)
        with self.assertRaises(monitor.SettingsError) as ctx:
            monitor.write_config(lambda d: d.__setitem__("huge", "x" * 70000))
        self.assertIn("Too many", str(ctx.exception))
        self.assertNotIn("huge", self._read_cfg())

        # 4. > 1000 total pinned topics across groups is refused (§8.2)
        groups_1001 = [
            {"id": "a", "name": "A", "color": "", "icon": "",
             "topics": [f"ta-{i}" for i in range(500)], "rules": []},
            {"id": "b", "name": "B", "color": "", "icon": "",
             "topics": [f"tb-{i}" for i in range(500)], "rules": []},
            {"id": "c", "name": "C", "color": "", "icon": "",
             "topics": ["tc-0"], "rules": []},
        ]
        with self.assertRaises(monitor.SettingsError):
            monitor.write_topic_groups(groups_1001)

    def test_unknown_version_reads_and_refuses_changes_except_reset(self):
        folder = os.path.dirname(self._cfg_path())
        os.makedirs(folder, mode=0o700, exist_ok=True)
        v2_payload = {
            "retention_days": 365,
            "topic_groups": {
                "version": 2,
                "groups": [
                    {"id": "g-11223344", "name": "Future", "color": "#112233", "icon": "star",
                     "topics": ["mars"], "rules": []},
                ],
            },
        }
        with open(self._cfg_path(), "w", encoding="utf-8") as fh:
            json.dump(v2_payload, fh)
        os.chmod(self._cfg_path(), 0o600)

        groups, custom = monitor.read_topic_groups()
        self.assertTrue(custom)
        self.assertEqual([g["id"] for g in groups], ["g-11223344"])

        mon = self._mon()
        try:
            for cmd in (
                {"cmd": "topic_group_add", "id": "u1", "name": "New"},
                {"cmd": "topic_group_update", "id": "u2", "group_id": "g-11223344", "name": "Edit"},
                {"cmd": "topic_group_pin", "id": "u3", "topic": "venus", "group_id": "g-11223344"},
                {"cmd": "topic_group_delete", "id": "u4", "group_id": "g-11223344", "confirm": True},
                {"cmd": "topic_group_rule_add", "id": "u5", "group_id": "g-11223344",
                 "field": "topic", "match": "contains", "text": "mars"},
            ):
                res, emit, _q = mon.handle_command(cmd)
                self.assertFalse(res["ok"], cmd)
                self.assertFalse(emit)
                self.assertIn("newer version", res["message"])
            self.assertEqual(self._read_cfg()["topic_groups"]["version"], 2)

            # Other config keys can still be written without disturbing version 2 topic_groups
            res_s, _e, _q = mon.handle_command({"cmd": "settings", "id": "s1", "retention_days": 90})
            self.assertTrue(res_s["ok"], res_s)
            self.assertEqual(self._read_cfg()["topic_groups"]["version"], 2)

            # Reset is allowed
            res_r, emit_r, _q = mon.handle_command({"cmd": "topic_groups_reset", "id": "r1"})
            self.assertTrue(res_r["ok"], res_r)
            self.assertTrue(emit_r)
            self.assertNotIn("topic_groups", self._read_cfg())
        finally:
            mon.close()

    def test_sort_now_uncategorised_topics_all_time(self):
        now = 1_796_500_000
        with store_module.open_store(self.data_dir, clock=lambda: now) as st:
            st.log("Ancient task", "Done", topic="OldMisc", agent="Claude Code",
                   started_at=store_module._iso(now - 120 * 86400), duration_minutes=15)
            st.log("Recent task", "Done", topic="Website", agent="Claude Code",
                   started_at=store_module._iso(now - 3600), duration_minutes=10)

        mon = monitor.Monitor(data_dir=self.data_dir, connect_module=FakeConnectModule(),
                              err_stream=self.err_buf, clock=lambda: now)
        try:
            h7, _e, _q = mon.handle_command({"cmd": "history", "id": "h7", "days": 7})
            self.assertTrue(h7["ok"])
            self.assertEqual([u["key"] for u in h7["uncategorised_topics"]], ["oldmisc"])
            tg, _e, _q = mon.handle_command({"cmd": "topic_groups", "id": "tg1", "days": 7})
            self.assertTrue(tg["ok"])
            self.assertEqual([u["key"] for u in tg["uncategorised_topics"]], ["oldmisc"])
        finally:
            mon.close()

    def test_rule_update_requires_matching_old_rule(self):
        # §9.4: topic_group_rule_update carries old {field, match, text} and is refused
        # when missing or when the rule at that index changed elsewhere.
        mon = self._mon()
        try:
            add_res, _e, _q = mon.handle_command({
                "cmd": "topic_group_add", "id": "a1", "name": "Dev", "color": "#4dd6c8", "icon": "code",
            })
            self.assertTrue(add_res["ok"], add_res)
            gid = add_res["group_id"]

            r1 = {"field": "topic", "match": "contains", "text": "alpha"}
            r2 = {"field": "title", "match": "is", "text": "beta"}
            for i, r in enumerate((r1, r2)):
                res, _e, _q = mon.handle_command({"cmd": "topic_group_rule_add", "id": f"ra{i}", "group_id": gid, **r})
                self.assertTrue(res["ok"], res)

            # Missing old_rule is refused
            no_old, emit, _q = mon.handle_command({
                "cmd": "topic_group_rule_update", "id": "u0",
                "group_id": gid, "index": 0, "field": "topic", "match": "contains", "text": "alpha2",
            })
            self.assertFalse(no_old["ok"])
            self.assertFalse(emit)

            # Matching old_rule succeeds
            ok_res, emit, _q = mon.handle_command({
                "cmd": "topic_group_rule_update", "id": "u1",
                "group_id": gid, "index": 0, "field": "topic", "match": "contains", "text": "alpha2",
                "old_rule": r1,
            })
            self.assertTrue(ok_res["ok"], ok_res)
            self.assertTrue(emit)
            cfg_now = self._read_cfg()
            grp = next(g for g in cfg_now["topic_groups"]["groups"] if g["id"] == gid)
            self.assertEqual(grp["rules"][0]["text"], "alpha2")

            # Simulate an outside edit (other app changes rule 0 to "gamma" / deletes rule 0)
            grp["rules"] = [r2]
            with open(self._cfg_path(), "w", encoding="utf-8") as fh:
                json.dump(cfg_now, fh)
            os.chmod(self._cfg_path(), 0o600)

            # Updating index 0 with stale old_rule (alpha2) is refused and does not overwrite r2
            stale_res, emit, _q = mon.handle_command({
                "cmd": "topic_group_rule_update", "id": "u2",
                "group_id": gid, "index": 0, "field": "topic", "match": "contains", "text": "alpha3",
                "old_rule": {"field": "topic", "match": "contains", "text": "alpha2"},
            })
            self.assertFalse(stale_res["ok"])
            self.assertFalse(emit)
            cfg_after = self._read_cfg()
            grp_after = next(g for g in cfg_after["topic_groups"]["groups"] if g["id"] == gid)
            self.assertEqual(grp_after["rules"], [r2])
        finally:
            mon.close()

    def test_qml_model_offscreen_suite(self):
        import shutil
        qml_bin = shutil.which("qml6") or ("/usr/lib/qt6/bin/qml" if os.path.exists("/usr/lib/qt6/bin/qml") else None)
        if not qml_bin:
            self.skipTest("qml6 not installed")
        qml_test = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_model.qml")
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["QML_XHR_ALLOW_FILE_READ"] = "1"
        # Without a terminal Qt may log to the journal; the result line must reach stderr.
        env["QT_FORCE_STDERR_LOGGING"] = "1"
        proc = subprocess.run([qml_bin, qml_test], env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertIn("Model.js (QML): all checks passed", proc.stdout + proc.stderr)

    def test_round4_regex_too_complex_and_all_stats_trend_command(self):
        # §11.4 error surfaced by add_topic_group_rule, and §10 stats period="all" trend via monitor command.
        now = int(time.time())
        DAY = 86400
        with store_module.open_store(self.data_dir) as st:
            st.log("Recent app", "Done", topic="Maprisma App", agent="Claude Code",
                   started_at=store_module._iso(now - 5 * DAY), duration_minutes=30)
            st.log("Prev mail", "Done", topic="Email", agent="Claude Code",
                   started_at=store_module._iso(now - 40 * DAY), duration_minutes=20)
            st.log("Old home", "Done", topic="Home Assistant", agent="Claude Code",
                   started_at=store_module._iso(now - 90 * DAY), duration_minutes=45)

        mon = self._mon()
        try:
            g_res, _e, _q = mon.handle_command({"cmd": "topic_group_add", "id": "g1", "name": "Dev"})
            self.assertTrue(g_res["ok"], g_res)
            gid = g_res["group_id"]

            for bad in (".?" * 26 + "!", "(ab){2}", "a{0,100}" * 4 + "b", "(a|b)(c|d)", r"\d{60}\d{60}", "(?:a|b|c).*.{99}!"):
                res, emit, _q = mon.handle_command({
                    "cmd": "topic_group_rule_add", "id": "rbad",
                    "group_id": gid, "field": "title", "match": "regex", "text": bad,
                })
                self.assertFalse(res["ok"])
                self.assertFalse(emit)
                self.assertEqual(res["message"], store_module.REGEX_TOO_COMPLEX_ERROR)

            res_all, _e, _q = mon.handle_command({"cmd": "stats", "id": "s1", "period": "all"})
            res_30, _e, _q = mon.handle_command({"cmd": "stats", "id": "s2", "period": "30d"})
            self.assertTrue(res_all["ok"], res_all)
            self.assertTrue(res_30["ok"], res_30)
            self.assertEqual(res_all["stats"]["group_trend"], res_30["stats"]["group_trend"])
            trend_ids = [t["id"] for t in res_all["stats"]["group_trend"]]
            self.assertIn("coding", trend_ids)
            self.assertIn("mail", trend_ids)
            self.assertNotIn("home", trend_ids)

            res_filtered, _e, _q = mon.handle_command(
                {"cmd": "stats", "id": "s3", "period": "all", "group": "mail"}
            )
            self.assertTrue(res_filtered["ok"], res_filtered)
            self.assertEqual([t["id"] for t in res_filtered["stats"]["group_trend"]], ["mail"])
        finally:
            mon.close()


class TestPhaseAParityCommands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = os.path.join(self.tmp.name, "data", "ai-monitor")
        self.cfg_dir = os.path.join(self.tmp.name, "cfg", "ai-monitor")
        os.makedirs(self.data_dir, mode=0o700)
        os.makedirs(self.cfg_dir, mode=0o700)
        self.old_xdg_cfg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = os.path.join(self.tmp.name, "cfg")
        self.addCleanup(self._restore_env)
        self.err_buf = io.StringIO()

    def _restore_env(self):
        if self.old_xdg_cfg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self.old_xdg_cfg

    def _mon(self):
        return monitor.Monitor(data_dir=self.data_dir, err_stream=self.err_buf, clock=lambda: T0)

    def test_quick_log_validation_edit_delete_and_receiving(self):
        mon = self._mon()
        try:
            # Invalid duration rejected cleanly (no silent default to 5)
            bad, emit, _q = mon.handle_command({"cmd": "quick_log", "id": "q1", "title": "Bad", "duration_minutes": "abc"})
            self.assertFalse(bad["ok"])
            self.assertFalse(emit)
            bad_b, _e, _q = mon.handle_command({"cmd": "quick_log", "id": "q2", "title": "Bad", "duration_minutes": True})
            self.assertFalse(bad_b["ok"])

            # Valid quick_log with backdated ended_at uses MANUAL_ENTRY_CLIENT
            end_iso = store_module._iso(T0 - 600)
            ok_log, emit, _q = mon.handle_command({
                "cmd": "quick_log", "id": "q3", "title": "Quick note",
                "summary": "Manual sum.", "duration_minutes": 15, "ended_at": end_iso,
            })
            self.assertTrue(ok_log["ok"], ok_log)
            self.assertTrue(emit)
            wid = ok_log["work"]["id"]
            self.assertEqual(ok_log["work"]["client"], store_module.MANUAL_ENTRY_CLIENT)
            self.assertEqual(ok_log["work"]["ended_at"], end_iso)

            # Manual note does NOT mark snapshot as receiving
            snap0 = mon.build_snapshot()
            self.assertEqual(snap0["receiving"], 0)

            # Non-manual recent work DOES mark snapshot as receiving
            st = mon._ensure_store()
            st.log("Agent work", "Done.", agent="Claude Code", duration_minutes=5)
            snap1 = mon.build_snapshot()
            self.assertEqual(snap1["receiving"], 1)
            self.assertTrue(snap1["agent_activity"]["claude"]["receiving"])

            # Edit & delete finished work
            ed, emit, _q = mon.handle_command({
                "cmd": "work_edit", "id": "e1", "work_id": wid,
                "title": "Renamed", "summary": "Updated summary.",
                "expected_updated_at": ok_log["work"]["updated_at"],
            })
            self.assertTrue(ed["ok"], ed)
            self.assertTrue(emit)
            self.assertEqual(ed["work"]["title"], "Renamed")

            bad_del, _e, _q = mon.handle_command({"cmd": "work_delete", "id": "d1", "work_id": wid})
            self.assertFalse(bad_del["ok"])
            ok_del, emit, _q = mon.handle_command({
                "cmd": "work_delete", "id": "d2", "work_id": wid, "confirm": True,
                "expected_updated_at": ed["work"]["updated_at"],
            })
            self.assertTrue(ok_del["ok"], ok_del)
            self.assertTrue(emit)
        finally:
            mon.close()

    def test_token_collection_impact_commands_and_developer_gate(self):
        mon = self._mon()
        try:
            tc, emit, _q = mon.handle_command({"cmd": "token_collection", "id": "t1", "agent": "claude", "enabled": False})
            self.assertTrue(tc["ok"], tc)
            self.assertTrue(emit)
            self.assertFalse(tc["token_collection"]["claude"])

            # Everyday mode blocks enabling impact estimates and mutating factors
            tog_blocked, _e, _q = mon.handle_command({"cmd": "impact_toggle", "id": "i1", "enabled": True})
            self.assertFalse(tog_blocked["ok"])
            apply_blocked, _e, _q = mon.handle_command({"cmd": "impact_apply", "id": "i2", "json": "{}"})
            self.assertFalse(apply_blocked["ok"])

            # Switch to Developer mode
            s_res, _e, _q = mon.handle_command({"cmd": "settings", "id": "s1", "ui_mode": "developer"})
            self.assertTrue(s_res["ok"], s_res)
            tog_ok, _e, _q = mon.handle_command({"cmd": "impact_toggle", "id": "i3", "enabled": True})
            self.assertTrue(tog_ok["ok"], tog_ok)

            tbl = monitor.impact_module.default_factor_table()
            tbl["version"] = "2026.12-custom"
            raw = json.dumps(tbl)
            prev, emit, _q = mon.handle_command({"cmd": "impact_preview", "id": "p1", "json": raw})
            self.assertTrue(prev["ok"], prev)
            self.assertFalse(emit)
            self.assertTrue(prev["diffs"])

            app, emit, _q = mon.handle_command({"cmd": "impact_apply", "id": "a1", "json": raw})
            self.assertTrue(app["ok"], app)
            self.assertTrue(emit)
            self.assertEqual(app["impact"]["table"]["version"], "2026.12-custom")

            rb, _e, _q = mon.handle_command({"cmd": "impact_rollback", "id": "r1"})
            self.assertTrue(rb["ok"], rb)
            self.assertEqual(rb["impact"]["table"]["version"], "2026.12-default")

            rs, _e, _q = mon.handle_command({"cmd": "impact_reset", "id": "r2"})
            self.assertTrue(rs["ok"], rs)
        finally:
            mon.close()

    def test_history_pagination_and_everyday_export_hides_usage(self):
        mon = self._mon()
        try:
            st = mon._ensure_store()
            for i in range(5):
                st.log(f"Item {i}", "Sum.", started_at=store_module._iso(T0 - (5 - i) * 60),
                       duration_minutes=5, input_tokens=100, output_tokens=50, cost_usd=0.1)
            h1, _e, _q = mon.handle_command({"cmd": "history", "id": "h1", "days": 7, "limit": 2})
            self.assertTrue(h1["ok"], h1)
            self.assertEqual(h1["total_count"], 5)
            self.assertEqual(h1["shown_count"], 2)
            self.assertTrue(h1["has_more"])
            cur = h1["next_cursor"]
            h2, _e, _q = mon.handle_command({
                "cmd": "history", "id": "h2", "days": 7, "limit": 2,
                "before_started_at": cur["before_started_at"], "before_id": cur["before_id"],
            })
            self.assertTrue(h2["ok"], h2)
            self.assertEqual(h2["shown_count"], 2)
            ids1 = {w["id"] for d in h1["days"] for w in d["works"]}
            ids2 = {w["id"] for d in h2["days"] for w in d["works"]}
            self.assertEqual(ids1 & ids2, set())

            # Everyday export hides usage
            old_home = os.environ.get("HOME")
            os.environ["HOME"] = self.tmp.name
            try:
                exp, _e, _q = mon.handle_command({"cmd": "export", "id": "ex1", "days": 7, "fmt": "markdown"})
                self.assertTrue(exp["ok"], exp)
                with open(exp["path"], encoding="utf-8") as fh:
                    md = fh.read()
                self.assertNotIn("Tokens:", md)
                self.assertNotIn("Cost:", md)
            finally:
                if old_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old_home
        finally:
            mon.close()

    def test_history_result_cap_reconciles_cursor_and_trims_timeline_first(self):
        works = [
            {"id": f"w-20261219-00000{i}-aaaaaa", "started_at": f"2026-12-19T10:0{i}:00Z", "summary": "x" * 600}
            for i in range(9, -1, -1)
        ]
        res = {
            "v": 1, "type": "result", "id": "hcap", "ok": True, "cmd": "history",
            "days": [{"day": "2026-12-19", "works": works, "timeline_works": list(works)}],
            "total_count": 10, "shown_count": 10, "has_more": False, "next_cursor": None,
        }
        capped = monitor.enforce_result_cap(res, max_bytes=3500)
        self.assertTrue(capped.get("truncated"))
        kept = [w for d in capped["days"] for w in d["works"]]
        self.assertGreater(len(kept), 0)
        self.assertLess(len(kept), 10)
        self.assertEqual(capped["shown_count"], len(kept))
        self.assertTrue(capped["has_more"])
        self.assertEqual(capped["next_cursor"]["before_id"], kept[-1]["id"])
        self.assertNotIn("timeline_works", capped["days"][0])

    def test_malformed_saved_impact_file_does_not_crash_snapshot_and_receiving_expires(self):
        bad_path = os.path.join(self.cfg_dir, monitor.impact_module.FACTORS_FILE)
        tbl = monitor.impact_module.default_factor_table()
        tbl["sources"] = [{"name": "Bad", "url": "https://[broken", "published_date": "2026-01", "scope_note": "x"}]
        with open(bad_path, "w", encoding="utf-8") as fh:
            json.dump(tbl, fh)
        os.chmod(bad_path, 0o600)

        now_box = [T0]
        mon = monitor.Monitor(data_dir=self.data_dir, err_stream=self.err_buf, clock=lambda: now_box[0])
        try:
            st = mon._ensure_store()
            st.log("Recent", "Sum.", agent="Claude Code", duration_minutes=5)
            snap = mon.build_snapshot()
            self.assertEqual(snap["receiving"], 1)
            self.assertEqual(snap["impact_factors"]["version"], "2026.12-default")
            self.assertTrue(snap["impact_factors_problem"])
            # Before expiry: no snapshot due.
            self.assertFalse(mon.poll())
            # After cooldown expires: poll() returns True even with no DB write!
            now_box[0] = T0 + store_module.RECEIVING_WINDOW_SECONDS + 2
            self.assertTrue(mon.poll())
            snap_after = mon.build_snapshot()
            self.assertEqual(snap_after["receiving"], 0)
        finally:
            mon.close()

    def test_huge_int_and_deep_json_in_saved_impact_files_allow_startup(self):
        active_path = os.path.join(self.cfg_dir, monitor.impact_module.FACTORS_FILE)
        prev_path = os.path.join(self.cfg_dir, monitor.impact_module.PREV_FILE)
        tbl = monitor.impact_module.default_factor_table()
        tbl["energy_wh_per_1k_tokens"]["low"] = 10 ** 400
        with open(active_path, "w", encoding="utf-8") as fh:
            json.dump(tbl, fh)
        os.chmod(active_path, 0o600)
        with open(prev_path, "w", encoding="utf-8") as fh:
            fh.write("[" * 2000 + "]" * 2000)
        os.chmod(prev_path, 0o600)

        mon = self._mon()
        try:
            snap = mon.build_snapshot()
            self.assertEqual(snap["impact_factors"]["version"], "2026.12-default")
            self.assertFalse(snap["impact_factors_can_rollback"])
            self.assertTrue(snap["impact_factors_problem"])
        finally:
            mon.close()

    def test_work_get_edit_preserves_markup_and_partial_edit_keeps_summary(self):
        mon = self._mon()
        try:
            st = mon._ensure_store()
            w = st.log("Title & 1", "Compared A & B < C.", duration_minutes=5)
            fetched, _e, _q = mon.handle_command({"cmd": "work_get_edit", "id": "ge1", "work_id": w["id"]})
            self.assertTrue(fetched["ok"], fetched)
            self.assertEqual(fetched["work"]["title"], "Title & 1")
            self.assertEqual(fetched["work"]["summary"], "Compared A & B < C.")

            edited, emit, _q = mon.handle_command({
                "cmd": "work_edit", "id": "ed1", "work_id": w["id"],
                "title": "Renamed title", "expected_revision": fetched["work"]["revision"],
            })
            self.assertTrue(edited["ok"], edited)
            self.assertTrue(emit)
            self.assertEqual(st.get(w["id"])["summary"], "Compared A & B < C.")
        finally:
            mon.close()

    def test_24k_factor_table_preview_fits_under_wire_limit(self):
        mon = self._mon()
        try:
            tbl = monitor.impact_module.default_factor_table()
            tbl["workload_basis"] = "Valid basis " + ("x" * 350)
            raw_json = json.dumps(tbl, indent=2)
            pad = " " * max(0, 24000 - len(raw_json))
            payload = json.dumps({"cmd": "impact_preview", "id": "p24k", "json": raw_json + pad}).encode("utf-8")
            self.assertLessEqual(len(payload), monitor.MAX_LINE_BYTES)
            res, emit, _q = mon.handle_line(payload)
            self.assertTrue(res["ok"], res)
            self.assertFalse(emit)
        finally:
            mon.close()


if __name__ == "__main__":
    unittest.main()
