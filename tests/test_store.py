"""Tests for scripts/store.py (milestone 1). Run: python3 -m unittest tests.test_store -v"""

import json
import os
import sqlite3
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "scripts"))

import store  # noqa: E402
from store import StoreError, open_store  # noqa: E402

T0 = 1_796_000_000  # 2026-11-30, a fixed "now" for the fake clock
DAY = 86400


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def tick(self, seconds):
        self.t += seconds


def fake_stat_line(pid, comm, state="S", starttime=12345):
    # Fields 4..21 as zeros, then field 22 = starttime, then a few more.
    rest = ["0"] * 18 + [str(starttime)] + ["0"] * 10
    return f"{pid} ({comm}) {state} " + " ".join(rest) + "\n"


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.env = mock.patch.dict(os.environ, {
            "HOME": os.path.join(root, "home"),
            "XDG_DATA_HOME": os.path.join(root, "data"),
            "XDG_CONFIG_HOME": os.path.join(root, "config"),
        })
        self.env.start()
        self.clock = Clock()
        self.proc = os.path.join(root, "proc")
        os.makedirs(self.proc)
        self.stores = []

    def tearDown(self):
        for s in self.stores:
            s.close()
        self.env.stop()
        self.tmp.cleanup()

    def open(self, data_dir=None):
        s = open_store(data_dir, clock=self.clock, proc_root=self.proc)
        self.stores.append(s)
        return s

    def write_config(self, content):
        path = store.config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content if isinstance(content, str) else json.dumps(content))
        os.chmod(path, 0o600)
        return path

    def fake_proc(self, pid, comm="python3", state="S", starttime=12345):
        os.makedirs(os.path.join(self.proc, str(pid)), exist_ok=True)
        with open(os.path.join(self.proc, str(pid), "stat"), "w") as fh:
            fh.write(fake_stat_line(pid, comm, state, starttime))


# --------------------------------------------------------------------------

class PathsAndModesTest(StoreTestCase):
    def test_default_location_and_modes(self):
        s = self.open()
        expected = os.path.join(os.environ["XDG_DATA_HOME"], "ai-monitor")
        self.assertEqual(s.data_dir, expected)
        self.assertEqual(stat.S_IMODE(os.stat(expected).st_mode), 0o700)
        s.start("Write a letter")
        db = os.path.join(expected, "ai-monitor.sqlite3")
        for path in (db, db + "-wal", db + "-shm"):
            self.assertTrue(os.path.exists(path), path)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600, path)

    def test_wal_busy_timeout_user_version(self):
        s = self.open()
        conn = sqlite3.connect(s.db_path)
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], store.SCHEMA_VERSION)
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"works", "notes", "meta"} <= tables)
        finally:
            conn.close()
        self.assertEqual(s._conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
        self.assertEqual(s._conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_existing_readable_dir_is_tightened(self):
        d = os.path.join(self.tmp.name, "mine")
        os.makedirs(d, mode=0o755)
        os.chmod(d, 0o755)
        self.open(d)
        self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)

    def test_existing_db_with_loose_mode_is_tightened(self):
        d = os.path.join(self.tmp.name, "loose")
        self.open(d).close()
        db = os.path.join(d, "ai-monitor.sqlite3")
        os.chmod(db, 0o644)
        self.open(d)
        self.assertEqual(stat.S_IMODE(os.stat(db).st_mode), 0o600)

    def test_refuses_symlinked_data_dir(self):
        real = os.path.join(self.tmp.name, "real")
        os.makedirs(real, mode=0o700)
        link = os.path.join(self.tmp.name, "link")
        os.symlink(real, link)
        with self.assertRaisesRegex(StoreError, "symbolic link"):
            self.open(link)

    def test_refuses_group_or_other_writable_dir(self):
        for mode in (0o770, 0o707):
            d = os.path.join(self.tmp.name, f"w{mode:o}")
            os.makedirs(d)
            os.chmod(d, mode)
            with self.assertRaisesRegex(StoreError, "other users can write"):
                self.open(d)

    def test_refuses_dir_of_another_user(self):
        d = os.path.join(self.tmp.name, "other")
        os.makedirs(d, mode=0o700)
        with mock.patch.object(store, "_euid", return_value=os.geteuid() + 1):
            with self.assertRaisesRegex(StoreError, "another user"):
                self.open(d)

    def test_refuses_data_dir_that_is_a_file(self):
        f = os.path.join(self.tmp.name, "file")
        open(f, "w").close()
        with self.assertRaisesRegex(StoreError, "not a folder"):
            self.open(f)

    def test_refuses_symlinked_database(self):
        d = os.path.join(self.tmp.name, "d")
        os.makedirs(d, mode=0o700)
        target = os.path.join(self.tmp.name, "elsewhere.sqlite3")
        open(target, "w").close()
        os.symlink(target, os.path.join(d, "ai-monitor.sqlite3"))
        with self.assertRaisesRegex(StoreError, "symbolic link"):
            self.open(d)

    def test_refuses_database_that_is_not_a_regular_file(self):
        d = os.path.join(self.tmp.name, "d")
        os.makedirs(os.path.join(d, "ai-monitor.sqlite3"), mode=0o700)
        os.chmod(d, 0o700)
        with self.assertRaisesRegex(StoreError, "not a regular file"):
            self.open(d)

    def test_refuses_database_of_another_user(self):
        d = os.path.join(self.tmp.name, "d")
        self.open(d).close()
        real = os.geteuid()
        calls = {"n": 0}

        def euid():  # the folder check passes, the file check sees a stranger
            calls["n"] += 1
            return real if calls["n"] == 1 else real + 1
        with mock.patch.object(store, "_euid", side_effect=euid):
            with self.assertRaisesRegex(StoreError, "another user"):
                self.open(d)

    def test_refuses_symlinked_wal(self):
        d = os.path.join(self.tmp.name, "d")
        self.open(d).close()
        target = os.path.join(self.tmp.name, "x-wal")
        open(target, "w").close()
        os.symlink(target, os.path.join(d, "ai-monitor.sqlite3-wal"))
        with self.assertRaisesRegex(StoreError, "symbolic link"):
            self.open(d)

    def test_not_a_database(self):
        d = os.path.join(self.tmp.name, "d")
        os.makedirs(d, mode=0o700)
        db = os.path.join(d, "ai-monitor.sqlite3")
        with open(db, "wb") as fh:
            fh.write(b"this is not sqlite" * 100)
        os.chmod(db, 0o600)
        with self.assertRaisesRegex(StoreError, "damaged or not a database"):
            self.open(d)

    def test_reopen_keeps_data(self):
        s = self.open()
        work = s.start("Plan the garden")
        s.close()
        s2 = self.open()
        self.assertEqual(s2.get(work["id"])["title"], "Plan the garden")

    def test_closed_store_raises(self):
        s = self.open()
        s.close()
        with self.assertRaisesRegex(StoreError, "closed"):
            s.active()


class MigrationTest(StoreTestCase):
    def test_migrates_empty_db_from_version_0(self):
        d = os.path.join(self.tmp.name, "d")
        os.makedirs(d, mode=0o700)
        db = os.path.join(d, "ai-monitor.sqlite3")
        sqlite3.connect(db).close()
        os.chmod(db, 0o600)
        s = self.open(d)
        self.assertEqual(s._conn.execute("PRAGMA user_version").fetchone()[0], store.SCHEMA_VERSION)
        s.start("Works after migration")

    def test_migration_hook_runs_additive_steps_in_order(self):
        d = os.path.join(self.tmp.name, "d")
        self.open(d).close()
        seen = []
        next_ver = store.SCHEMA_VERSION + 1

        def to_next(conn):
            seen.append(next_ver)
            conn.execute("ALTER TABLE works ADD COLUMN extra TEXT")

        with mock.patch.dict(store.MIGRATIONS, {next_ver: to_next}):
            conn = sqlite3.connect(os.path.join(d, "ai-monitor.sqlite3"), isolation_level=None)
            try:
                store._migrate(conn, target=next_ver)
                store._migrate(conn, target=next_ver)  # second run is a no-op
                self.assertEqual(seen, [next_ver])
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], next_ver)
            finally:
                conn.close()
        # Code for current version keeps working on the newer, additive schema.
        s = self.open(d)
        self.assertEqual(s.start("Still fine")["title"], "Still fine")

    def test_git_fields_sanitized_and_hostile_urls_rejected(self):
        d = os.path.join(self.tmp.name, "git_fields")
        with self.open(d) as s:
            w = s.log(
                "Ship AI Journal",
                "Renamed to AI Journal and added developer mode.",
                repo_name="omarchy-ai-monitor",
                repo_branch="main",
                git_base_sha="ABCDEF1234",
                git_head_sha="0123456789abcdef",
                github_url="https://github.com/uBruckhaus/omarchy-ai-monitor/commit/01234567",
            )
            self.assertEqual(w["repo_name"], "omarchy-ai-monitor")
            self.assertEqual(w["repo_branch"], "main")
            self.assertEqual(w["git_base_sha"], "abcdef1234")
            self.assertEqual(w["git_head_sha"], "0123456789abcdef")
            self.assertEqual(
                w["github_url"],
                "https://github.com/uBruckhaus/omarchy-ai-monitor/commit/01234567",
            )
            # Hostile URLs & SHAs are dropped to None
            bad = s.log(
                "Hostile check",
                "Check hostile inputs.",
                git_base_sha="not-a-sha;rm -rf /",
                git_head_sha="123",
                github_url="javascript:alert(1)",
            )
            self.assertIsNone(bad["git_base_sha"])
            self.assertIsNone(bad["git_head_sha"])
            self.assertIsNone(bad["github_url"])
            bad2 = s.log(
                "Hostile host",
                "Check untrusted host.",
                github_url="https://evil.example/u/repo",
            )
            self.assertIsNone(bad2["github_url"])
            bad3 = s.log(
                "Traversal",
                "Check traversal.",
                github_url="https://github.com/u/repo/../other",
            )
            self.assertIsNone(bad3["github_url"])
            # URL containing a secret token shape must be rejected
            bad4 = s.log(
                "Secret in URL",
                "Check secret redaction on repo URL.",
                github_url="https://github.com/u/ghp_123456789012345678901234567890123456",
            )
            self.assertIsNone(bad4["github_url"])
            # Query search matches repo_name locally, but include_repo=False hides it for MCP reads
            found = s.list(days=7, query="omarchy-ai-monitor")
            self.assertEqual([x["id"] for x in found], [w["id"]])
            hidden_from_mcp = s.list(days=7, query="omarchy-ai-monitor", include_repo=False)
            self.assertEqual(hidden_from_mcp, [])
            quoted = s.log(
                "Quote search",
                "Testing highlight search.",
                highlights=['Checked "exact phrase" in notes'],
            )
            found_q = s.list(days=7, query='"exact phrase"')
            self.assertEqual([x["id"] for x in found_q], [quoted["id"]])


# --------------------------------------------------------------------------

class SanitizeTest(unittest.TestCase):
    # (pattern name, input, secret text that must disappear)
    SECRET_CASES = [
        ("pem_private_key",
         "key: -----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA1234\nabcd\n-----END RSA PRIVATE KEY----- done",
         "MIIEpAIBAAKCAQEA1234"),
        ("pem_private_key", "x -----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjE unterminated",
         "b3BlbnNzaC1rZXktdjE"),
        ("url_credentials", "cloned https://alice:s3cretPass@example.com/repo.git",
         "s3cretPass"),
        ("url_credentials", "db at postgres://admin:hunter2@db.local:5432/app", "hunter2"),
        ("bearer", "sent Authorization: Bearer abcDEF123456ghijkl789 to the API",
         "abcDEF123456ghijkl789"),
        ("sk_key", "used sk-proj-Abc123Def456Ghi789Jkl0 for it", "sk-proj-Abc123Def456Ghi789Jkl0"),
        ("sk_key", "anthropic sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAA", "sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAA"),
        ("github_token", "token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 set",
         "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"),
        ("github_token", "github_pat_11ABCDEFG0123456789_abcdefghijklmnop here",
         "github_pat_11ABCDEFG0123456789_abcdefghijklmnop"),
        ("google_api_key", "maps AIzaSyA1234567890abcdefghijklmnopqrstu ok",
         "AIzaSyA1234567890abcdefghijklmnopqrstu"),
        ("slack_token", "slack xoxb-1234567890-abcdefghij posted", "xoxb-1234567890-abcdefghij"),
        ("aws_access_key", "aws AKIAIOSFODNN7EXAMPLE key", "AKIAIOSFODNN7EXAMPLE"),
        ("huggingface_token", "hf_abcdefghijklmnopqrstuvwxyzABCDEF used", "hf_abcdefghijklmnopqrstuvwxyzABCDEF"),
        ("jwt", "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
         "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N"),
        ("keyword_token", "api_key=0123456789abcdef0123456789abcdef01 in env",
         "0123456789abcdef0123456789abcdef01"),
        ("keyword_token", 'secret: "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3ODk="',
         "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3ODk"),
        ("keyword_token", "the access token is 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b",
         "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b"),
        ("password_assignment", "login with password=hunter2 worked", "hunter2"),
        ("password_assignment", "PWD: correct-horse", "correct-horse"),
    ]

    def test_every_secret_pattern_is_covered(self):
        covered = {name for name, _text, _secret in self.SECRET_CASES}
        declared = {name for name, _p, _r in store.SECRET_PATTERNS}
        self.assertEqual(covered, declared)

    def test_secret_redaction_table(self):
        for name, text, secret in self.SECRET_CASES:
            for multiline in (False, True):
                with self.subTest(name=name, text=text, multiline=multiline):
                    out = store.sanitize_text(text, 2000, multiline=multiline)
                    self.assertNotIn(secret, out)
                    self.assertIn("[REDACTED]", out)

    def test_plain_prose_is_kept(self):
        for text in ("Fixed the password reset page", "Bearer tokens are now checked",
                     "Added a keyboard shortcut", "Asked the task-runner to retry",
                     "Updated the monkey business plan"):
            with self.subTest(text=text):
                self.assertEqual(store.sanitize_text(text, 200), text)

    def test_secret_straddling_the_cap_is_still_redacted(self):
        text = "a" * 150 + " sk-" + "B" * 40
        out = store.sanitize_text(text, 160)
        self.assertNotIn("BBBBBBB", out)
        self.assertLessEqual(len(out), 160)

    def test_control_characters(self):
        raw = "Hello\x00\x07 wo\x1brld\x7f\x85‮evil​﻿\tend\r\nnext"
        self.assertEqual(store.sanitize_text(raw, 200), "Hello world evil end next")
        self.assertEqual(store.sanitize_text("line one\r\nline two\n\n\n\nthree", 200,
                                             multiline=True),
                         "line one\nline two\n\nthree")

    def test_length_caps(self):
        out = store.sanitize_text("x" * 500, 160)
        self.assertEqual(len(out), 160)
        self.assertTrue(out.endswith("…"))

    def test_odd_input_never_raises(self):
        class Evil(str):
            def __getitem__(self, item):
                raise RuntimeError("boom")

            def __str__(self):
                raise RuntimeError("boom")

        class Weird:
            def __str__(self):
                raise RuntimeError("boom")

        odd = [None, 42, 3.5, True, ["a"], {"a": 1}, Weird(), Evil("x"), b"bytes \xff",
               bytearray(b"ba"), "\ud800lone\udfffsurrogates", "x" * 5_000_000,
               "\x00" * 10000, 10 ** 5000, float("nan"), object()]
        for value in odd:
            for cap in (0, 1, 160, 2000):
                with self.subTest(value=type(value).__name__, cap=cap):
                    out = store.sanitize_text(value, cap, multiline=True)
                    self.assertIsInstance(out, str)
                    out.encode("utf-8")  # no lone surrogates left
        self.assertEqual(store.sanitize_text("\ud800lone", 50), "lone")
        self.assertEqual(store.sanitize_text(b"bytes \xff", 50), "bytes �")
        self.assertEqual(store.sanitize_list({"not": "a list"}, 40, 12), [])
        self.assertEqual(store.sanitize_list("single", 40, 12), ["single"])
        self.assertEqual(store.sanitize_list(["a", "A", None, "", "a", 5], 40, 12,
                                             casefold_dedupe=True), ["a", "5"])

    def test_huge_string_is_fast(self):
        start = time.perf_counter()
        store.sanitize_text("key " * 3_000_000, 2000, multiline=True)
        self.assertLess(time.perf_counter() - start, 2.0)


class WriteBoundaryTest(StoreTestCase):
    def test_all_fields_sanitized_and_capped(self):
        s = self.open()
        w = s.start("T" * 300 + "\x00", topic="P" * 100, description="d\x07" * 600,
                    agent="Claude\x1b[31m", model="m" * 300, language="en-US",
                    tags=["t" * 80] + [f"tag{i}" for i in range(30)])
        self.assertEqual(len(w["title"]), 160)
        self.assertEqual(len(w["topic"]), 60)
        self.assertEqual(len(w["description"]), 500)
        self.assertNotIn("\x07", w["description"])
        self.assertEqual(w["agent"], "Claude[31m")
        self.assertEqual(len(w["model"]), 120)
        self.assertEqual(len(w["tags"]), 12)
        self.assertEqual(len(w["tags"][0]), 40)
        w = s.update(note="n" * 400, add_highlights=[f"h{i} " + "x" * 300 for i in range(20)])
        self.assertEqual(len(w["highlights"]), 12)
        self.assertTrue(all(len(h) == 200 for h in w["highlights"]))
        self.assertEqual(len(s.get(w["id"])["notes"][-1]["text"]), 240)
        w = s.finish(summary="ok sk-ABCDEFGHIJKLMNOPQRSTUV\nsecond line " + "s" * 3000)
        self.assertEqual(len(w["summary"]), 2000)
        self.assertIn("[REDACTED]", w["summary"])
        self.assertIn("\n", w["summary"])
        json.dumps(w)

    def test_title_and_summary_required(self):
        s = self.open()
        with self.assertRaisesRegex(StoreError, "title is required"):
            s.start("\x00 \x07")
        s.start("Real work")
        with self.assertRaisesRegex(StoreError, "summary is required"):
            s.finish(summary="   ")
        with self.assertRaisesRegex(StoreError, "title is required"):
            s.log(None, "summary")

    def test_default_topic_and_invalid_numbers(self):
        s = self.open()
        w = s.start("x")
        self.assertEqual(w["topic"], "General")
        for kwargs in ({"input_tokens": -1}, {"output_tokens": "lots"}, {"cost_usd": float("inf")},
                       {"input_tokens": True}, {"cost_usd": [1]}):
            with self.subTest(kwargs=kwargs), self.assertRaises(StoreError):
                s.update(**kwargs)
        w = s.update(input_tokens=1200, output_tokens=300.0, cost_usd="0.12")
        self.assertEqual((w["input_tokens"], w["output_tokens"], w["cost_usd"]), (1200, 300, 0.12))
        with self.assertRaisesRegex(StoreError, "owner_pid"):
            s.start("y", owner_pid=-3)
        with self.assertRaisesRegex(StoreError, "status"):
            s.update(status="done")
        with self.assertRaisesRegex(StoreError, "outcome"):
            s.finish(summary="ok", outcome="auto_closed")


# --------------------------------------------------------------------------

class ResolutionTest(StoreTestCase):
    def test_no_open_work(self):
        s = self.open()
        with self.assertRaisesRegex(StoreError, "no open work"):
            s.update(note="x")
        with self.assertRaisesRegex(StoreError, "no open work"):
            s.finish(summary="x")

    def test_single_open_work_resolves(self):
        s = self.open()
        w = s.start("Only one")
        self.assertEqual(s.update(note="hi")["id"], w["id"])
        self.assertEqual(s.finish(summary="done")["id"], w["id"])

    def test_two_open_works_name_the_choices(self):
        s = self.open()
        a = s.start("First task")
        b = s.start("Second task")
        with self.assertRaises(StoreError) as ctx:
            s.update(note="x")
        msg = str(ctx.exception)
        for w in (a, b):
            self.assertIn(w["id"], msg)
            self.assertIn(w["title"], msg)

    def test_owner_scoping(self):
        s = self.open()
        a = s.start("Agent A work", owner_pid=100)
        b = s.start("Agent B work", owner_pid=200)
        self.assertEqual(s.update(note="a", owner_pid=100)["id"], a["id"])
        self.assertEqual(s.finish(summary="b done", owner_pid=200)["id"], b["id"])
        # Agent B has nothing open now: never falls back to A's work.
        with self.assertRaises(StoreError) as ctx:
            s.update(note="x", owner_pid=200)
        self.assertIn("This connection has no open work", str(ctx.exception))
        # ... and never names another connection's works (id or title).
        self.assertNotIn(a["id"], str(ctx.exception))
        self.assertNotIn("Agent A", str(ctx.exception))
        s.start("Agent A second", owner_pid=100)
        with self.assertRaisesRegex(StoreError, "more than one open work"):
            s.finish(summary="?", owner_pid=100)

    def test_explicit_ids(self):
        s = self.open()
        a = s.start("A", owner_pid=100)
        s.start("B", owner_pid=200)
        self.assertEqual(s.update(a["id"], note="by id", owner_pid=100)["id"], a["id"])
        # Without owner_pid (not the MCP server) an explicit id may be any work.
        self.assertEqual(s.update(a["id"], note="by id")["id"], a["id"])
        with self.assertRaisesRegex(StoreError, "No work with id w-nope"):
            s.update("w-nope")
        with self.assertRaisesRegex(StoreError, "Unknown work id"):
            s.update("'; DROP TABLE works; --")
        with self.assertRaisesRegex(StoreError, "Unknown work id"):
            s.update(12345)
        s.finish(a["id"], summary="fine")
        with self.assertRaisesRegex(StoreError, "already finished"):
            s.update(a["id"], note="late")
        with self.assertRaisesRegex(StoreError, "already finished"):
            s.finish(a["id"], summary="again")
        self.assertIsNone(s.get("w-missing"))
        self.assertIsNone(s.get(None))

    def test_id_format_and_json(self):
        s = self.open()
        w = s.start("Format")
        self.assertRegex(w["id"], r"^w-\d{8}-\d{6}-[0-9a-f]{6}$")
        self.assertNotIn("owner_pid", w)
        json.dumps(s.get(w["id"]))


# --------------------------------------------------------------------------

class TimeTest(StoreTestCase):
    def test_active_seconds_minus_paused(self):
        s = self.open()
        w = s.start("Timed")
        self.clock.tick(100)
        self.assertEqual(s.active()[0]["active_seconds"], 100)
        s.update(status="paused")
        self.clock.tick(50)
        s.update(note="while paused")
        self.clock.tick(25)
        self.assertEqual(s.get(w["id"])["active_seconds"], 100)
        s.update(status="paused")  # already paused: no change
        s.update(status="active")
        self.clock.tick(30)
        s.update(note="folds time")
        self.clock.tick(10)
        done = s.finish(summary="ok")
        self.assertEqual(done["active_seconds"], 140)
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["outcome"], "done")
        kinds = [n["kind"] for n in s.get(w["id"])["notes"]]
        self.assertEqual(kinds, ["start", "pause", "note", "resume", "note", "finish"])

    def test_finish_while_paused(self):
        s = self.open()
        s.start("Paused end")
        self.clock.tick(60)
        s.update(status="paused")
        self.clock.tick(600)
        w = s.finish(summary="ok", outcome="partial")
        self.assertEqual((w["active_seconds"], w["outcome"], w["paused_at"]), (60, "partial", None))

    def test_duration_override_clamped(self):
        s = self.open()
        for minutes, expected in ((30, 1800), (2000, 86400), (-5, 0), (1.6, 120)):
            with self.subTest(minutes=minutes):
                s.start("x")
                self.assertEqual(s.finish(summary="ok", duration_minutes=minutes)["active_seconds"],
                                 expected)
        s.start("x")
        with self.assertRaisesRegex(StoreError, "duration_minutes"):
            s.finish(summary="ok", duration_minutes="long")

    def test_log(self):
        s = self.open()
        w = s.log("Quick fix", "Fixed a typo on the welcome page.", topic="Website",
                  highlights=["typo"], agent="codex")
        self.assertEqual(w["active_seconds"], 300)
        self.assertEqual(w["status"], "done")
        self.assertEqual(w["ended_at"], store._iso(T0))
        self.assertEqual(w["started_at"], store._iso(T0 - 300))
        w = s.log("Retro", "Earlier work.", started_at="2026-11-28T10:00:00Z", duration_minutes=5000)
        self.assertEqual(w["active_seconds"], 86400)
        self.assertEqual(w["started_at"], "2026-11-28T10:00:00Z")
        self.assertEqual(w["ended_at"], "2026-11-29T10:00:00Z")
        # A duration reaching past "now" ends now.
        w = s.log("Late", "x", started_at=store._iso(T0 - 600), duration_minutes=60)
        self.assertEqual((w["ended_at"], w["active_seconds"]), (store._iso(T0), 3600))
        with self.assertRaisesRegex(StoreError, "future"):
            s.log("x", "y", started_at="2030-01-01T00:00:00Z")
        with self.assertRaisesRegex(StoreError, "ISO-8601"):
            s.log("x", "y", started_at="yesterday")
        self.assertEqual(s.active(), [])


class NotesCapTest(StoreTestCase):
    def test_notes_capped_at_50_keeping_start_and_newest(self):
        s = self.open()
        w = s.start("Chatty")
        for i in range(70):
            s.update(note=f"note {i}")
        s.finish(summary="ok")
        notes = s.get(w["id"])["notes"]
        self.assertEqual(len(notes), 50)
        self.assertEqual(notes[0]["kind"], "start")
        self.assertEqual(notes[-1]["kind"], "finish")
        self.assertEqual(notes[-2]["text"], "note 69")
        count = s._conn.execute("SELECT COUNT(*) FROM notes WHERE work_id=?", (w["id"],)).fetchone()[0]
        self.assertEqual(count, 50)

    def test_highlights_keep_newest_and_tags_keep_first(self):
        s = self.open()
        s.start("x", tags=["a", "b"])
        for i in range(15):
            s.update(add_highlights=[f"h{i}"], add_tags=[f"t{i}", "A"])
        w = s.active()[0]
        self.assertEqual(w["highlights"], [f"h{i}" for i in range(3, 15)])
        self.assertEqual(w["tags"], ["a", "b"] + [f"t{i}" for i in range(10)])
        w = s.finish(summary="ok", highlights=["final one"])
        self.assertEqual(w["highlights"], ["final one"])


# --------------------------------------------------------------------------

class ListTest(StoreTestCase):
    def test_filters_and_days_clamp(self):
        s = self.open()
        s.log("Very old", "x", started_at=store._iso(T0 - 400 * DAY))
        s.log("Old", "x", started_at=store._iso(T0 - 300 * DAY), topic="Garden")
        s.log("Recent", "x", topic="Garden", agent="claude-code")
        s.start("Open one", topic="Kitchen", agent="codex")
        titles = lambda rows: sorted(r["title"] for r in rows)  # noqa: E731
        self.assertEqual(titles(s.list()), ["Open one", "Recent"])
        self.assertEqual(titles(s.list(days=1000, limit=50)), ["Old", "Open one", "Recent"])
        self.assertEqual(titles(s.list(days=0)), ["Open one", "Recent"])
        self.assertEqual(titles(s.list(days="junk")), ["Open one", "Recent"])
        self.assertEqual(titles(s.list(days=365, topic="garden")), ["Old", "Recent"])
        self.assertEqual(titles(s.list(agent="CODEX")), ["Open one"])
        self.assertEqual(titles(s.list(status="active")), ["Open one"])
        self.assertEqual(titles(s.list(status="completed")), ["Recent"])
        self.assertEqual(titles(s.list(status="done")), ["Recent"])
        with self.assertRaisesRegex(StoreError, "status"):
            s.list(status="bogus")

    def test_limit_clamped_to_100(self):
        s = self.open()
        for i in range(105):
            s.log(f"w{i}", "x")
        self.assertEqual(len(s.list(limit=500)), 100)
        self.assertEqual(len(s.list(limit=0)), 1)
        self.assertEqual(len(s.list()), 20)

    def test_query_like_escaping_and_fields(self):
        s = self.open()
        s.log("Raised price by 50% today", "x")
        s.log("Raised price by 50 percent", "x")
        s.log("snake_case names", "x")
        s.log("snakeXcase names", "x")
        s.log("Back\\slash", "x")
        s.log("Plain", "Summary mentions Zebra")
        s.log("Other", "x", highlights=["Moved the giraffe"], topic="Zoo")
        q = lambda text: sorted(r["title"] for r in s.list(query=text))  # noqa: E731
        self.assertEqual(q("50%"), ["Raised price by 50% today"])
        self.assertEqual(q("e_c"), ["snake_case names"])
        self.assertEqual(q("%"), ["Raised price by 50% today"])
        self.assertEqual(q("\\"), ["Back\\slash"])
        self.assertEqual(q("zebra"), ["Plain"])
        self.assertEqual(q("giraffe"), ["Other"])
        self.assertEqual(q("zoo"), ["Other"])
        self.assertEqual(q("'; DROP TABLE works; --"), [])
        self.assertEqual(len(s.list(limit=100)), 7)


# --------------------------------------------------------------------------

class ReportTest(StoreTestCase):
    def test_report_groups_and_null_tokens(self):
        s = self.open()
        s.log("A", "a", topic="Garden", agent="claude-code", duration_minutes=10)
        s.log("B", "b", topic="Garden", agent="codex", duration_minutes=20)
        s.log("C", "c", topic="Kitchen", agent="codex", duration_minutes=30)
        s.start("D", topic="Kitchen", agent="codex")
        self.clock.tick(60)
        r = s.report(group_by="topic")
        self.assertEqual(r["totals"]["works"], 4)
        self.assertEqual(r["totals"]["active_seconds"], 3660)
        self.assertIsNone(r["totals"]["input_tokens"])
        self.assertIsNone(r["totals"]["output_tokens"])
        self.assertIsNone(r["totals"]["cost_usd"])
        groups = {g["key"]: g for g in r["groups"]}
        self.assertEqual(groups["Garden"]["works"], 2)
        self.assertEqual(groups["Garden"]["active_seconds"], 1800)
        self.assertEqual(groups["Kitchen"]["active_seconds"], 1860)
        self.assertEqual([g["key"] for g in r["groups"]], ["Kitchen", "Garden"])
        r = s.report(group_by="agent")
        self.assertEqual({g["key"]: g["works"] for g in r["groups"]},
                         {"Codex": 3, "Claude Code": 1})
        r = s.report(group_by="day", agent="codex")
        self.assertEqual(sum(g["works"] for g in r["groups"]), 3)
        self.assertEqual(r["period"]["days"], 7)
        self.assertEqual(r["period"]["to"], store._iso(T0 + 60))
        json.dumps(r)
        with self.assertRaisesRegex(StoreError, "group_by"):
            s.report(group_by="month")

    def test_report_token_totals_when_reported(self):
        s = self.open()
        s.log("A", "a", input_tokens=100, output_tokens=40, cost_usd=0.25)
        s.log("B", "b")
        s.log("C", "c", input_tokens=50, cost_usd=0.5)
        r = s.report(days=900)
        self.assertEqual(r["period"]["days"], 365)
        self.assertEqual(r["totals"]["input_tokens"], 150)
        self.assertEqual(r["totals"]["output_tokens"], 40)
        self.assertAlmostEqual(r["totals"]["cost_usd"], 0.75)

    def test_report_markdown(self):
        s = self.open()
        s.log("Fix | the *menu*", "Line one.\nLine <b>two</b>.", topic="Web",
              highlights=["first"], duration_minutes=75)
        r = s.report(group_by="topic")
        md = s.report_markdown(r)
        self.assertIn("# AI work report", md)
        self.assertIn("1 h 15 min", md)
        self.assertIn("Fix \\| the \\*menu\\*", md)
        self.assertIn("\\<b\\>two\\</b\\>", md)
        self.assertIn("  - first", md)
        self.assertNotIn("Tokens", md)
        self.assertNotIn("Cost", md)
        s.log("Paid", "p", input_tokens=1000, output_tokens=10, cost_usd=1.5)
        md = s.report_markdown(s.report())
        self.assertIn("Tokens: 1,000 in, 10 out", md)
        self.assertIn("Cost: $1.50", md)
        empty = self.open(os.path.join(self.tmp.name, "empty"))
        self.assertIn("No work was logged", empty.report_markdown(empty.report()))
        for junk in (None, {}, {"groups": [1, None], "items": ["x"], "totals": {"works": "?"}}):
            self.assertIsInstance(s.report_markdown(junk), str)


# --------------------------------------------------------------------------

class AutoCloseTest(StoreTestCase):
    def test_auto_close_owned(self):
        s = self.open()
        mine = s.start("My work", owner_pid=500, owner_starttime=777)
        s.update(mine["id"], add_highlights=["step one", "step two"])
        paused = s.start("Paused work", owner_pid=500, owner_starttime=777)
        s.update(paused["id"], status="paused")
        other_start = s.start("Same pid, older process", owner_pid=500, owner_starttime=1)
        other = s.start("Another server", owner_pid=600, owner_starttime=777)
        self.clock.tick(120)
        self.assertEqual(s.auto_close_owned(500, 777), 2)
        w = s.get(mine["id"])
        self.assertEqual((w["status"], w["outcome"]), ("done", "auto_closed"))
        self.assertEqual(w["summary"], "My work. Highlights: step one; step two")
        self.assertEqual(w["active_seconds"], 120)
        self.assertEqual(w["notes"][-1]["kind"], "auto_closed")
        self.assertEqual(s.get(paused["id"])["active_seconds"], 0)
        self.assertEqual(s.get(other_start["id"])["status"], "active")
        self.assertEqual(s.get(other["id"])["status"], "active")
        self.assertEqual(s.auto_close_owned(500, 777), 0)
        self.assertEqual(s.auto_close_owned(None, None), 0)

    def test_auto_close_orphans_with_fake_proc(self):
        s = self.open()
        uid = os.geteuid()
        self.fake_proc(101, comm="my server) S 1 (odd", starttime=1000)  # alive, same start
        self.fake_proc(102, starttime=9999)                                # pid reused
        self.fake_proc(103, state="Z", starttime=1000)                     # zombie
        # 104 has no /proc entry: gone.
        alive = s.start("Alive", owner_pid=101, owner_starttime=1000)
        reused = s.start("Reused", owner_pid=102, owner_starttime=1000)
        zombie = s.start("Zombie", owner_pid=103, owner_starttime=1000)
        gone = s.start("Gone", owner_pid=104, owner_starttime=1000)
        unowned = s.start("No owner")
        self.clock.tick(30)
        s.update(gone["id"], note="last sign of life")
        self.clock.tick(3600)
        with mock.patch.object(os, "kill", side_effect=AssertionError("never signal")):
            self.assertEqual(s.auto_close_orphans(), 3)
        self.assertEqual(s.get(alive["id"])["status"], "active")
        self.assertEqual(s.get(unowned["id"])["status"], "active")
        for w in (reused, zombie, gone):
            got = s.get(w["id"])
            self.assertEqual((got["status"], got["outcome"]), ("done", "auto_closed"), w["title"])
        # Orphans count active time only up to their last recorded activity.
        self.assertEqual(s.get(gone["id"])["active_seconds"], 30)
        with mock.patch.object(store, "_euid", return_value=uid + 1):
            # The process now looks foreign (another uid): treated as gone.
            self.assertEqual(s.auto_close_orphans(), 1)
        self.assertEqual(s.get(alive["id"])["outcome"], "auto_closed")

    def test_read_starttime(self):
        self.fake_proc(4242, comm="a (b) c) d", starttime=55555)
        self.assertEqual(store.read_starttime(4242, self.proc), 55555)
        self.assertIsNone(store.read_starttime(4243, self.proc))
        for bad in (0, -1, True, "12", 10**9, None):
            self.assertIsNone(store.read_starttime(bad, self.proc))
        with open(os.path.join(self.proc, "4242", "stat"), "w") as fh:
            fh.write("4242 (broken")
        self.assertIsNone(store.read_starttime(4242, self.proc))
        # The real /proc: our own start time matches field 22.
        with open(f"/proc/{os.getpid()}/stat", "rb") as fh:
            data = fh.read()
        expected = int(data[data.rfind(b")") + 2:].split()[19])
        self.assertEqual(store.read_starttime(os.getpid()), expected)


# --------------------------------------------------------------------------

class PruneTest(StoreTestCase):
    def make_works(self, s):
        old = s.log("Old", "x", started_at=store._iso(T0 - 400 * DAY))
        mid = s.log("Mid", "x", started_at=store._iso(T0 - 100 * DAY))
        new = s.log("New", "x")
        self.clock.t = T0 - 500 * DAY
        ancient_open = s.start("Ancient but open")
        self.clock.t = T0
        return old, mid, new, ancient_open

    def remaining(self, s):
        return sorted(r[0] for r in s._conn.execute("SELECT title FROM works"))

    def test_missing_config_defaults_to_365_days(self):
        s = self.open()
        old, *_ = self.make_works(s)
        self.assertEqual(s.prune(), 1)
        self.assertEqual(self.remaining(s), ["Ancient but open", "Mid", "New"])
        notes = s._conn.execute("SELECT COUNT(*) FROM notes WHERE work_id=?", (old["id"],)).fetchone()[0]
        self.assertEqual(notes, 0)  # cascade
        self.assertIsNotNone(s._conn.execute("SELECT value FROM meta WHERE key='last_prune'").fetchone())

    def test_retention_values(self):
        ALL = ["Ancient but open", "Mid", "New", "Old"]
        cases = [
            ({"retention_days": 30}, ["Ancient but open", "New"]),
            ({"retention_days": None}, ["Ancient but open", "Mid", "New", "Old"]),
            ({}, ["Ancient but open", "Mid", "New"]),  # no key: default 365
            # Present but unusable: skip pruning, never guess.
            ({"retention_days": 0}, ALL),
            ({"retention_days": -5}, ALL),
            ({"retention_days": "30"}, ALL),
            ({"retention_days": True}, ALL),
            ({"retention_days": 1.5}, ALL),
            ("{broken json", ALL),
            ("[1, 2]", ALL),
            ('{"retention_days": 30}' + " " * (70 * 1024), ALL),
        ]
        for i, (config, expected) in enumerate(cases):
            with self.subTest(config=str(config)[:60]):
                self.write_config(config)
                s = self.open(os.path.join(self.tmp.name, f"p{i}"))
                self.make_works(s)
                s.prune()
                self.assertEqual(self.remaining(s), expected)

    def test_symlinked_foreign_or_unreadable_config_skips_pruning(self):
        real = os.path.join(self.tmp.name, "real.json")
        with open(real, "w") as fh:
            json.dump({"retention_days": 1}, fh)  # would delete everything if followed
        path = store.config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.symlink(real, path)
        self.assertIsNone(store._read_config())
        s = self.open(os.path.join(self.tmp.name, "a"))
        self.make_works(s)
        self.assertEqual(s.prune(), 0)  # neither the link's value nor the 365-day default
        self.assertEqual(len(self.remaining(s)), 4)
        self.assertIsNone(s._conn.execute("SELECT value FROM meta WHERE key='last_prune'").fetchone())
        os.unlink(path)

        self.write_config({"retention_days": 30})
        s2 = self.open(os.path.join(self.tmp.name, "b"))
        self.make_works(s2)
        with mock.patch.object(store, "_euid", return_value=os.geteuid() + 1):
            self.assertIsNone(store._read_config())
            self.assertEqual(s2.prune(), 0)  # foreign owner: skip
        self.assertEqual(len(self.remaining(s2)), 4)

        if os.geteuid() != 0:  # root can read a 0000 file
            os.chmod(path, 0)
            try:
                self.assertIsNone(store._read_config())
                self.assertEqual(s2.prune(), 0)  # unreadable: skip
            finally:
                os.chmod(path, 0o600)
        self.assertEqual(s2.prune(), 2)  # own readable file again: 30 days

    def test_group_or_other_writable_config_skips_pruning(self):
        # Another account could have written retention_days: 1 into it.
        for i, mode in enumerate((0o620, 0o602, 0o666)):
            with self.subTest(mode=oct(mode)):
                path = self.write_config({"retention_days": 1})
                os.chmod(path, mode)
                self.assertIsNone(store._read_config())
                s = self.open(os.path.join(self.tmp.name, f"w{i}"))
                self.make_works(s)
                self.assertEqual(s.prune(), 0)
                self.assertEqual(len(self.remaining(s)), 4)
                self.assertIsNone(
                    s._conn.execute("SELECT value FROM meta WHERE key='last_prune'").fetchone())
        os.chmod(path, 0o644)  # only readable by others: still trusted
        self.assertEqual(store._read_config(), {"retention_days": 1})

    def test_missing_config_folder_means_default(self):
        self.assertEqual(store._read_config(), {})
        os.makedirs(os.path.dirname(store.config_path()), exist_ok=True)
        self.assertEqual(store._read_config(), {})

    def test_bounded_batches(self):
        s = self.open()
        for i in range(25):
            s.log(f"old {i}", "x", started_at=store._iso(T0 - 400 * DAY))
        with mock.patch.object(store, "PRUNE_BATCH", 4), \
                mock.patch.object(store, "PRUNE_MAX_BATCHES", 3):
            self.assertEqual(s.prune(), 12)
            self.assertEqual(s.prune(), 12)
            self.assertEqual(s.prune(), 1)
            self.assertEqual(s.prune(), 0)


# --------------------------------------------------------------------------

class ClearAllTest(StoreTestCase):
    def test_clear_all_deletes_finished_works_and_keeps_open_ones(self):
        s = self.open()
        done1 = s.log("Done one", "secret-free summary")
        done2 = s.start("Done two")
        s.finish(done2["id"], summary="finished")
        open_work = s.start("Still running")
        paused = s.start("Paused one")
        s.update(paused["id"], status="paused")
        self.assertEqual(s.clear_all(), 2)
        titles = sorted(r[0] for r in s._conn.execute("SELECT title FROM works"))
        self.assertEqual(titles, ["Paused one", "Still running"])
        for work in (done1, done2):
            self.assertIsNone(s.get(work["id"]))
            notes = s._conn.execute("SELECT COUNT(*) FROM notes WHERE work_id=?",
                                    (work["id"],)).fetchone()[0]
            self.assertEqual(notes, 0)  # cascade
        self.assertEqual(s.get(open_work["id"])["status"], "active")
        # Nothing left to delete; the open works still work normally.
        self.assertEqual(s.clear_all(), 0)
        s.finish(open_work["id"], summary="done later")
        self.assertEqual(s.clear_all(), 1)

    def test_clear_all_leaves_no_text_in_the_database_file(self):
        s = self.open()
        s.log("Unforgettable title 7f3a", "Unforgettable summary 7f3a")
        s.clear_all()
        s.close()
        with open(s.db_path, "rb") as fh:
            data = fh.read()
        wal = s.db_path + "-wal"
        if os.path.exists(wal):
            with open(wal, "rb") as fh:
                data += fh.read()
        self.assertNotIn(b"Unforgettable", data)

    def test_clear_all_on_closed_store(self):
        s = self.open()
        s.close()
        with self.assertRaises(StoreError):
            s.clear_all()


class BillingTest(StoreTestCase):
    def billing(self, entries):
        self.write_config(json.dumps({"billing": entries}))

    def test_alias_table(self):
        cases = {
            "claude-code": "claude", "Claude Code": "claude", "antigravity-client": "agy",
            "antigravity": "agy", "agy": "agy", "Antigravity (agy)": "agy",
            "gemini-cli-mcp-client": "gemini", "Gemini CLI": "gemini", "opencode": "opencode",
            "OpenCode": "opencode", "copilot": "copilot", "GitHub Copilot CLI": "copilot",
            "LM Studio": "lmstudio", "lmstudio": "lmstudio", "lms": "lmstudio",
            "codex-mcp-client": "codex", "codex": "codex", "Codex": "codex", "goose": "goose",
            "": None, "   ": None, None: None, 42: None, "zed": None, "agyle": None, "helms": None,
        }
        for name, key in cases.items():
            with self.subTest(name=name):
                self.assertEqual(store.agent_key(name), key)

    def test_start_and_log_copy_the_current_setting(self):
        self.billing({"claude": {"type": "subscription", "plan": "Claude Max"},
                      "codex": {"type": "per_use", "plan": "ignored for per_use"},
                      "goose": {"type": "bogus"}})
        s = self.open()
        w = s.start("Plan the holiday trip", agent="claude-code")
        self.assertEqual((w["billing"], w["billing_plan"]), ("subscription", "Claude Max"))
        l = s.log("Research e-bikes", "Compared three models.", agent="codex-mcp-client")
        self.assertEqual((l["billing"], l["billing_plan"]), ("per_use", None))
        for agent in ("goose", "zed", None):
            with self.subTest(agent=agent):
                x = s.start("Other", agent=agent)
                self.assertEqual((x["billing"], x["billing_plan"]), (None, None))
        # A later change of the setting does not rewrite history.
        self.billing({"claude": {"type": "per_use"}})
        self.assertEqual(s.get(w["id"])["billing"], "subscription")
        self.assertEqual(s.start("Write the newsletter", agent="Claude Code")["billing"], "per_use")

    def test_plan_is_sanitized_and_capped(self):
        self.billing({"claude": {"type": "subscription", "plan": "<b>Max</b>\x07" + "x" * 80}})
        w = self.open().start("T", agent="claude")
        self.assertLessEqual(len(w["billing_plan"]), store.BILLING_PLAN_CAP)
        self.assertNotIn("\x07", w["billing_plan"])

    def test_unusable_config_gives_no_billing(self):
        self.write_config("{broken")
        self.assertEqual(self.open().start("T", agent="claude")["billing"], None)

    def test_migration_v1_to_v2_keeps_works(self):
        d = os.path.join(self.tmp.name, "v1")
        os.makedirs(d, mode=0o700)
        db = os.path.join(d, "ai-monitor.sqlite3")
        conn = sqlite3.connect(db, isolation_level=None)
        store._migrate_to_1(conn)
        conn.execute("PRAGMA user_version = 1")
        conn.execute("INSERT INTO works (id, title, status, started_at, updated_at, ended_at, "
                     "active_seconds, agent, outcome) VALUES ('w-1', 'Old work', 'done', "
                     "'2026-11-29T10:00:00Z', '2026-11-29T10:05:00Z', '2026-11-29T10:05:00Z', 300, "
                     "'claude-code', 'done')")
        conn.close()
        os.chmod(db, 0o600)
        s = self.open(d)
        self.assertEqual(s._conn.execute("PRAGMA user_version").fetchone()[0], store.SCHEMA_VERSION)
        old = s.get("w-1")
        self.assertEqual(old["title"], "Old work")
        self.assertEqual(old["agent"], "Claude Code")  # migration 3: client name -> readable name
        self.assertIsNone(old["billing"])
        self.billing({"claude": {"type": "local"}})
        self.assertEqual(s.start("New", agent="claude")["billing"], "local")

    def test_report_by_billing(self):
        self.billing({"claude": {"type": "subscription", "plan": "Claude Pro"},
                      "codex": {"type": "per_use"}})
        s = self.open()
        s.log("A", "x", agent="claude-code", duration_minutes=60)
        s.log("B", "x", agent="claude-code", duration_minutes=30)
        s.log("C", "x", agent="codex", duration_minutes=10, cost_usd=1.25)
        s.log("D", "x", agent="codex", duration_minutes=5, cost_usd=2.15)
        s.log("E", "x", agent="zed", duration_minutes=1)
        rep = s.report(days=7)
        by = {b["key"]: b for b in rep["by_billing"]}
        self.assertEqual(set(by), {"subscription", "per_use", "unset"})
        self.assertEqual((by["subscription"]["works"], by["subscription"]["active_seconds"]), (2, 5400))
        self.assertIsNone(by["subscription"]["cost_usd"])
        self.assertEqual(by["per_use"]["works"], 2)
        self.assertAlmostEqual(by["per_use"]["cost_usd"], 3.40)
        self.assertEqual(by["unset"]["active_seconds"], 60)
        self.assertEqual(rep["by_billing"][0]["key"], "subscription")  # most time first
        self.assertEqual(rep["items"][0]["billing"] in ("subscription", "per_use", None), True)


class M6ReviewTest(StoreTestCase):
    """Milestone 6 review fixes (each test failed before its fix)."""

    def test_read_config_checks_its_folder(self):
        path = self.write_config({"retention_days": 1})
        folder = os.path.dirname(path)
        os.chmod(folder, 0o770)  # another account could swap the file
        try:
            self.assertIsNone(store._read_config())
        finally:
            os.chmod(folder, 0o700)
        self.assertEqual(store._read_config(), {"retention_days": 1})
        real = os.path.join(self.tmp.name, "real-config")
        os.rename(folder, real)
        os.symlink(real, folder)
        self.assertIsNone(store._read_config())  # symlinked folder
        os.unlink(folder)
        os.rename(real, folder)
        orig_lstat = os.lstat

        def foreign_folder(p, *a, **kw):
            st = orig_lstat(p, *a, **kw)
            if os.path.abspath(p) == os.path.abspath(folder):
                fields = list(st)
                fields[4] = os.geteuid() + 1  # st_uid
                return os.stat_result(fields)
            return st

        with mock.patch.object(store.os, "lstat", side_effect=foreign_folder):
            self.assertIsNone(store._read_config())

    def test_check_db_file_opens_nonblocking_and_wraps_os_errors(self):
        d = os.path.join(self.tmp.name, "dbf")
        os.makedirs(d, mode=0o700)
        path = os.path.join(d, "x.sqlite3")
        with open(path, "w"):
            pass
        os.chmod(path, 0o644)
        seen = []
        orig_open = os.open

        def recording_open(p, flags, *a, **kw):
            seen.append(flags)
            return orig_open(p, flags, *a, **kw)

        with mock.patch.object(store.os, "open", side_effect=recording_open):
            self.assertTrue(store._check_db_file(path, "database"))
        self.assertTrue(seen and seen[-1] & os.O_NONBLOCK)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        os.chmod(path, 0o644)
        with mock.patch.object(store.os, "open", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(StoreError):
                store._check_db_file(path, "database")
        with mock.patch.object(store.os, "fchmod", side_effect=OSError(30, "Read-only file system")):
            with self.assertRaises(StoreError):
                store._check_db_file(path, "database")

    def test_report_without_cutoff(self):
        s = self.open()
        s.log("Very old", "x", started_at=store._iso(T0 - 400 * DAY))
        s.log("Recent", "x")
        self.assertEqual(s.report(days=7)["totals"]["works"], 1)
        self.assertEqual(s.report(days=365)["totals"]["works"], 1)
        rep = s.report(days=None)
        self.assertEqual(rep["totals"]["works"], 2)
        self.assertIsNone(rep["period"]["days"])
        self.assertIsNone(rep["period"]["from"])
        self.assertIn("everything kept", s.report_markdown(rep))
        # list() keeps its default for None.
        self.assertEqual(len(s.list(days=None)), 1)

    def test_report_by_billing_carries_the_plan(self):
        self.write_config(json.dumps({"billing": {"claude": {"type": "subscription", "plan": "Claude Max"},
                                                  "agy": {"type": "subscription"},
                                                  "codex": {"type": "per_use", "plan": "x"}}}))
        s = self.open()
        s.log("A", "x", agent="claude-code", duration_minutes=60)
        s.log("B", "x", agent="agy", duration_minutes=30)
        s.log("C", "x", agent="codex", duration_minutes=10)
        rep = s.report(days=7)
        got = sorted(((b["key"], b["plan"], b["works"]) for b in rep["by_billing"]),
                     key=lambda x: (x[0], x[1] or ""))
        self.assertEqual(got, [("per_use", None, 1), ("subscription", None, 1),
                               ("subscription", "Claude Max", 1)])
        self.assertEqual((rep["by_billing"][0]["key"], rep["by_billing"][0]["plan"]),
                         ("subscription", "Claude Max"))  # most time first

    def test_one_markdown_escaper(self):
        self.assertEqual(store.md_escape("a & b *c* [d] <e> #f | `g` _h_ \\"),
                         "a \\& b \\*c\\* \\[d\\] \\<e\\> \\#f \\| \\`g\\` \\_h\\_ \\\\")
        s = self.open()
        s.log("Tom & Jerry", "x")
        self.assertIn("Tom \\& Jerry", s.report_markdown(s.report()))


class ConcurrencyTest(StoreTestCase):
    def test_two_stores_writing_at_once_lose_nothing(self):
        d = os.path.join(self.tmp.name, "shared")
        a = open_store(d)
        b = open_store(d)
        self.stores += [a, b]
        shared = a.start("Shared work")
        errors = []
        barrier = threading.Barrier(2)

        def agent(s, name):
            try:
                barrier.wait()
                for i in range(25):
                    s.start(f"{name} work {i}", agent=name, owner_pid=1 + (name == "b"))
                    s.update(shared["id"], note=f"{name} note {i}", input_tokens=i)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=agent, args=(a, "a")),
                   threading.Thread(target=agent, args=(b, "b"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(errors, [])
        c = open_store(d)
        self.stores.append(c)
        self.assertEqual(c._conn.execute("SELECT COUNT(*) FROM works").fetchone()[0], 51)
        notes = c.get(shared["id"])["notes"]
        self.assertEqual(len(notes), 50)
        texts = {n["text"] for n in notes if n["kind"] == "note"}
        self.assertEqual(len(texts), 49)  # 50 notes written + start, cap drops the oldest one
        self.assertEqual(len(c.active()), 51)

    def test_concurrent_highlight_merges_are_atomic(self):
        d = os.path.join(self.tmp.name, "shared2")
        a = open_store(d)
        b = open_store(d)
        self.stores += [a, b]
        w = a.start("Merge")
        barrier = threading.Barrier(2)

        def add(s, name):
            barrier.wait()
            for i in range(6):
                s.update(w["id"], add_highlights=[f"{name}{i}"])

        threads = [threading.Thread(target=add, args=(a, "a")),
                   threading.Thread(target=add, args=(b, "b"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(len(a.get(w["id"])["highlights"]), 12)


class WalVanishesTest(unittest.TestCase):
    def test_wal_vanishing_between_lstat_and_open_is_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.sqlite3-wal")
            with open(path, "w") as fh:
                fh.write("")
            os.chmod(path, 0o644)
            real_open = os.open

            def vanish(p, *a, **k):
                if p == path:
                    os.unlink(path)
                    raise FileNotFoundError(2, "No such file or directory")
                return real_open(p, *a, **k)

            with mock.patch.object(store.os, "open", side_effect=vanish):
                self.assertFalse(store._check_db_file(path, "database file"))



class MutedTopicTest(StoreTestCase):
    """config.json "muted_topics": nothing is stored for a topic the user switched off."""

    def mute(self, *topics):
        return self.write_config({"muted_topics": list(topics)})

    def counts(self, s):
        return (s._conn.execute("SELECT COUNT(*) FROM works").fetchone()[0],
                s._conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0])

    def test_muted_topic_stores_nothing(self):
        s = self.open()
        self.mute("website")
        for call in (lambda: s.start("Fix the header", topic="Website"),
                     lambda: s.log("Fix the header", "Done.", topic="Website")):
            with self.assertRaises(store.TopicMuted) as ctx:
                call()
            self.assertIsInstance(ctx.exception, StoreError)
            self.assertEqual(str(ctx.exception), "This topic is not recorded: the user "
                                                 "switched it off in AI Monitor.")
            self.assertNotIn("website", str(ctx.exception).lower())
        self.assertEqual(self.counts(s), (0, 0))
        # Other topics are recorded as before.
        s.start("Plan the route", topic="Holiday trip")
        s.log("Write the newsletter", "Done.", topic="Newsletter")
        self.assertEqual(self.counts(s)[0], 2)

    def test_case_and_space_variants_match(self):
        self.mute("  Holiday   TRIP ")
        s = self.open()
        for topic in ("holiday trip", "HOLIDAY TRIP", " Holiday\ttrip ", "Holiday \n Trip"):
            with self.subTest(topic=topic), self.assertRaises(store.TopicMuted):
                s.start("Book the hotel", topic=topic)
        self.assertEqual(s.muted_topics(), ["holiday trip"])
        self.assertEqual(store.topic_key("  Holiday   TRIP "), "holiday trip")
        self.assertEqual(store.topic_key("STRASSE"), store.topic_key("straße"))
        self.assertEqual(self.counts(s), (0, 0))
        self.assertEqual(s.start("Book the hotel", topic="Holiday trips")["topic"],
                         "Holiday trips")

    def test_the_default_topic_can_be_muted(self):
        self.mute("General")
        s = self.open()
        with self.assertRaises(store.TopicMuted):
            s.start("No topic given")
        with self.assertRaises(store.TopicMuted):
            s.log("No topic given", "Done.", topic="   ")
        self.assertEqual(self.counts(s), (0, 0))

    def test_missing_or_broken_value_mutes_nothing(self):
        s = self.open()
        for i, config in enumerate(({}, {"muted_topics": "website"}, {"muted_topics": None},
                                    {"muted_topics": [1, None, "", ["website"]]},
                                    {"muted_topics": {"website": True}}, "{broken")):
            with self.subTest(config=config):
                self.write_config(config)
                self.assertEqual(s.muted_topics(), [])
                s.start(f"Work {i}", topic="Website")
        self.assertEqual(self.counts(s)[0], 6)

    def test_muted_topics_are_capped(self):
        topics = [f"Topic {i}" for i in range(150)] + ["x" * 200, "topic 3"]
        self.write_config({"muted_topics": topics})
        s = self.open()
        muted = s.muted_topics()
        self.assertEqual(len(muted), store.MAX_MUTED_TOPICS)
        self.assertEqual(muted[:2], ["topic 0", "topic 1"])
        self.assertTrue(all(len(t) <= store.CAPS["topic"] for t in muted))

    def test_update_to_a_muted_topic_deletes_the_work(self):
        s = self.open()
        work = s.start("Fix the header", topic="Design", owner_pid=500)
        s.update(work["id"], note="half way", add_highlights=["new logo"])
        self.mute("website")
        with self.assertRaises(store.TopicMuted):
            s.update(work["id"], topic="WEBSITE")
        self.assertIsNone(s.get(work["id"]))
        self.assertEqual(self.counts(s), (0, 0))

    def test_update_of_a_work_whose_topic_was_muted_later_deletes_it(self):
        s = self.open()
        work = s.start("Fix the header", topic="Website", owner_pid=500)
        self.mute("website")
        with self.assertRaises(store.TopicMuted):
            s.update(owner_pid=500, note="still going")
        self.assertEqual(self.counts(s), (0, 0))

    def test_moving_a_muted_work_to_another_topic_still_deletes_it(self):
        s = self.open()
        s.start("Fix the header", topic="Website", owner_pid=500)
        self.mute("website")
        with self.assertRaises(store.TopicMuted):
            s.update(owner_pid=500, topic="Garden")
        self.assertEqual(self.counts(s), (0, 0))

    def test_topics_with_markup_characters_are_exact_topics(self):
        s = self.open()
        s.log("Taxes", "Done.", topic="Tax & Finance")
        s.log("Quiz", "Done.", topic="QA")
        self.mute("Q&A")
        with self.assertRaises(store.TopicMuted):
            s.log("Questions", "Done.", topic="q&a")
        s.log("More quiz", "Done.", topic="QA")  # a different topic: still recorded
        self.assertEqual(s.delete_topic("Q&A", confirm=True), 0)
        self.assertEqual(s.delete_topic("tax & finance", confirm=True), 1)
        self.assertEqual(sorted(w["title"] for w in s.list(topic="QA", days=7)), ["More quiz", "Quiz"])
        # Markup-only topics are their own topic, not the default one.
        self.assertNotEqual(store.topic_key("<>"), store.topic_key(""))
        self.mute("&")
        s.log("Plain", "Done.")  # default topic still recorded

    def test_history_filter_ignores_markup_the_panel_cannot_show(self):
        s = self.open()
        s.log("A", "Done.", topic="R&D")
        self.assertEqual([w["title"] for w in s.list(topic="RD", days=7)], ["A"])
        self.assertEqual(s.report(days=7, topic="R&D")["filters"]["topic"], "R&D")

    def test_hand_written_muted_entries_are_cleaned(self):
        s = self.open()
        self.mute("\ufeffWebsite\u200b", "tax\ud800", "\x01" * 5)
        self.assertNotIn("\ud800", "".join(store.muted_topics()))
        with self.assertRaises(store.TopicMuted):
            s.log("Header", "Done.", topic="Website")

    def test_topic_keys_are_fixed_points_also_for_secret_shaped_topics(self):
        for topic in ("SK-1234567890123456", "paßword=secret", "a" * 47 + " pwd=secret",
                      "ß" * 60, "Tax & Finance", "<>", ""):
            key = store.topic_key(topic)
            self.assertEqual(store.topic_key(key), key, topic)
            self.assertLessEqual(len(key), store.CAPS["topic"])
        s = self.open()
        topic = "a" * 47 + " pwd=secret"
        self.mute(store.topic_key(topic))
        self.assertEqual(store.muted_topics(), [store.topic_key(topic)])
        with self.assertRaises(store.TopicMuted):
            s.log("Odd", "Done.", topic=topic)

    def test_topic_key_is_idempotent_and_capped(self):
        long_topic = "ß" * 60
        key = store.topic_key(long_topic)
        self.assertLessEqual(len(key), store.CAPS["topic"])
        self.assertEqual(store.topic_key(key), key)
        s = self.open()
        self.mute(long_topic)
        with self.assertRaises(store.TopicMuted):
            s.log("Long", "Done.", topic=long_topic)

    def test_finish_of_a_work_whose_topic_was_muted_later_deletes_it(self):
        s = self.open()
        work = s.start("Plan the route", topic="Holiday trip")
        s.update(work["id"], note="looked at trains")
        kept = s.start("Write the newsletter", topic="Newsletter")
        self.mute("holiday trip")
        with self.assertRaises(store.TopicMuted):
            s.finish(work["id"], summary="Booked the train.")
        self.assertIsNone(s.get(work["id"]))
        self.assertEqual(s.finish(kept["id"], summary="Sent.")["status"], "done")
        self.assertEqual(self.counts(s), (1, 2))  # the kept work: start + finish note

    def test_auto_close_deletes_works_of_a_muted_topic(self):
        s = self.open()
        muted = s.start("Plan the route", topic="Holiday trip", owner_pid=500, owner_starttime=7)
        kept = s.start("Write the newsletter", topic="Newsletter", owner_pid=500,
                       owner_starttime=7)
        self.mute("holiday trip")
        self.assertEqual(s.auto_close_owned(500, 7), 2)
        self.assertIsNone(s.get(muted["id"]))
        self.assertEqual(s.get(kept["id"])["outcome"], "auto_closed")

    def test_delete_topic_needs_confirm_and_matches_variants(self):
        s = self.open()
        s.log("One", "Done.", topic="Website")
        s.log("Two", "Done.", topic="website ")
        s.log("Three", "Done.", topic="WEBSITE")
        s.log("Four", "Done.", topic="Newsletter")
        running = s.start("Five", topic="Website")
        for kwargs in ({}, {"confirm": "yes"}, {"confirm": 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(StoreError):
                s.delete_topic("website", **kwargs)
        with self.assertRaises(StoreError):
            s.delete_topic("   ", confirm=True)
        self.assertEqual(self.counts(s)[0], 5)
        self.assertEqual(s.delete_topic(" WebSite ", confirm=True), 3)
        titles = sorted(r[0] for r in s._conn.execute("SELECT title FROM works"))
        self.assertEqual(titles, ["Five", "Four"])  # the running work stays
        self.assertEqual(s.get(running["id"])["status"], "active")
        self.assertEqual(s.delete_topic("website", confirm=True), 0)

    def test_topic_counts_lists_kept_topics(self):
        s = self.open()
        s.log("One", "Done.", topic="website")
        self.clock.tick(60)
        s.log("Two", "Done.", topic="Website")
        s.log("Three", "Done.", topic="Newsletter")
        s.start("Running", topic="Garden")
        self.assertEqual(s.topic_counts(), [
            {"topic": "Newsletter", "key": "newsletter", "works": 1},
            {"topic": "Website", "key": "website", "works": 2},
        ])


class AgentLabelTest(unittest.TestCase):
    def test_known_client_names_become_readable(self):
        self.assertEqual(store.agent_label("claude-code"), "Claude Code")
        self.assertEqual(store.agent_label("Codex-MCP-Client"), "Codex")
        self.assertEqual(store.agent_label("antigravity-client"), "Antigravity")
        self.assertEqual(store.agent_label("My own agent"), "My own agent")
        self.assertEqual(store.agent_label("claude-desktop"), "claude-desktop")
        self.assertEqual(store.agent_label("Antigravity (agy)"), "Antigravity")
        self.assertEqual(store.agent_label("OpenAI Codex"), "Codex")
        self.assertEqual(store.agent_label("Claude Code CLI"), "Claude Code")

    def test_open_unifies_raw_names_written_by_older_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.join(tmp, "d")
            s = store.open_store(d)
            s.start("A", agent="x")
            s._conn.execute("UPDATE works SET agent = 'Antigravity (agy)'")
            s.close()
            s = store.open_store(d)
            try:
                self.assertEqual(s.list(status="all")[0]["agent"], "Antigravity")
            finally:
                s.close()

    def test_start_and_log_store_the_readable_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = store.open_store(os.path.join(tmp, "d"))
            try:
                self.assertEqual(s.start("A", agent="claude-code")["agent"], "Claude Code")
                self.assertEqual(s.log("B", "done", agent="codex-mcp-client")["agent"], "Codex")
            finally:
                s.close()


class OwnerOnlyWritesTest(StoreTestCase):
    """With owner_pid (the MCP server), update/finish touch only that connection's works,
    and their errors never name another connection's works."""

    def setUp(self):
        super().setUp()
        self.s = self.open()
        self.other = self.s.start("Secret plan of agent A", topic="Private", owner_pid=100,
                                  owner_starttime=11)
        self.s.update(self.other["id"], note="x", add_highlights=["Hidden highlight"])

    def assert_no_leak(self, ctx):
        text = str(ctx.exception)
        self.assertNotIn("Secret plan", text)
        self.assertNotIn("Hidden highlight", text)
        self.assertNotIn("Private", text)

    def test_explicit_id_of_another_connection_is_refused(self):
        for kwargs in ({"owner_pid": 200}, {"owner_pid": 100, "owner_starttime": 12}):
            with self.subTest(**kwargs):
                with self.assertRaises(StoreError) as ctx:
                    self.s.update(self.other["id"], title="Hijacked", **kwargs)
                self.assert_no_leak(ctx)
                self.assertIn("was not started in this connection", str(ctx.exception))
                with self.assertRaises(StoreError) as ctx:
                    self.s.finish(self.other["id"], summary="Closed by B", **kwargs)
                self.assert_no_leak(ctx)
        work = self.s.get(self.other["id"])
        self.assertEqual((work["title"], work["status"]), ("Secret plan of agent A", "active"))

    def test_unknown_and_foreign_ids_read_the_same(self):
        with self.assertRaises(StoreError) as unknown:
            self.s.update("w-20261205-000000-abcdef", note="x", owner_pid=200)
        with self.assertRaises(StoreError) as foreign:
            self.s.update(self.other["id"], note="x", owner_pid=200)
        self.assertEqual(str(unknown.exception).replace("w-20261205-000000-abcdef", "ID"),
                         str(foreign.exception).replace(self.other["id"], "ID"))
        with self.assertRaises(StoreError) as bad:
            self.s.update("'; DROP TABLE works; --", note="x", owner_pid=200)
        self.assertNotIn("work_list", str(bad.exception))

    def test_finished_foreign_work_is_not_named(self):
        self.s.finish(self.other["id"], summary="Done by A", owner_pid=100, owner_starttime=11)
        with self.assertRaises(StoreError) as ctx:
            self.s.finish(self.other["id"], summary="again", owner_pid=200)
        self.assert_no_leak(ctx)
        self.assertNotIn("already finished", str(ctx.exception))

    def test_no_open_work_lists_nothing_of_others(self):
        for call in (lambda: self.s.update(note="x", owner_pid=200),
                     lambda: self.s.finish(summary="x", owner_pid=200),
                     lambda: self.s.update(note="x", owner_pid=100, owner_starttime=99)):
            with self.assertRaises(StoreError) as ctx:
                call()
            self.assert_no_leak(ctx)
            self.assertNotIn(self.other["id"], str(ctx.exception))

    def test_own_work_by_id_and_by_default(self):
        mine = self.s.start("Mine", owner_pid=200, owner_starttime=5)
        self.assertEqual(self.s.update(mine["id"], note="n", owner_pid=200,
                                       owner_starttime=5)["id"], mine["id"])
        self.assertEqual(self.s.update(note="n", owner_pid=200, owner_starttime=5)["id"],
                         mine["id"])
        done = self.s.finish(summary="ok", owner_pid=200, owner_starttime=5)
        self.assertEqual(done["id"], mine["id"])
        with self.assertRaisesRegex(StoreError, "already finished"):
            self.s.finish(mine["id"], summary="again", owner_pid=200, owner_starttime=5)

    def test_muted_topic_cannot_delete_another_connections_work(self):
        self.write_config({"muted_topics": ["private"]})
        with self.assertRaises(StoreError) as ctx:
            self.s.update(self.other["id"], note="x", owner_pid=200)
        self.assertFalse(getattr(ctx.exception, "topic_muted", False))
        self.assertIsNotNone(self.s.get(self.other["id"]))


class AgentsReadHistoryTest(StoreTestCase):
    """config.json "agents_read_history": only a real true switches it on."""

    def test_default_and_values(self):
        self.assertFalse(store.agents_read_history())
        cases = (({}, False), ({"agents_read_history": True}, True),
                 ({"agents_read_history": False}, False), ({"agents_read_history": 1}, False),
                 ({"agents_read_history": "true"}, False), ({"agents_read_history": None}, False),
                 ({"agents_read_history": [True]}, False), ("{broken", False), ("[true]", False))
        for config, expected in cases:
            with self.subTest(config=config):
                self.write_config(config)
                self.assertIs(store.agents_read_history(), expected)
        self.assertIs(store.agents_read_history({"agents_read_history": True}), True)

    def test_unsafe_file_means_off(self):
        path = self.write_config({"agents_read_history": True})
        os.chmod(path, 0o622)
        self.assertFalse(store.agents_read_history())
        os.chmod(path, 0o600)
        self.assertTrue(store.agents_read_history())
        target = path + ".real"
        os.rename(path, target)
        os.symlink(target, path)
        self.assertFalse(store.agents_read_history())


class TopicGroupsTest(StoreTestCase):
    """Task 07: shared fixture docs/topic_groups_cases.json + group filter & reports."""

    def test_shared_fixture_cases(self):
        fixture_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "docs", "topic_groups_cases.json",
        )
        with open(fixture_path, "r", encoding="utf-8") as fh:
            fixture = json.load(fh)
        self.assertGreaterEqual(len(fixture["cases"]), 5)
        for case in fixture["cases"]:
            with self.subTest(case=case["name"]):
                cleaned = store.clean_topic_groups(case["config"])
                self.assertEqual([g["id"] for g in cleaned], case["ids"])
                by_id = {g["id"]: g for g in cleaned}
                for gid, expected_fields in case.get("clean", {}).items():
                    self.assertIn(gid, by_id)
                    for field, expected_val in expected_fields.items():
                        self.assertEqual(by_id[gid][field], expected_val)
                for item in case["items"]:
                    got = store.group_of(item, cleaned)
                    self.assertEqual(got, item["group"], item)

    def test_report_group_by_group_and_group_filter(self):
        s = self.open()
        s.log("Fix plugin", "Fixed bug", topic="Maprisma Settings", agent="Claude Code",
              started_at=store._iso(T0 - 3600), duration_minutes=30,
              input_tokens=1000, output_tokens=500, cost_usd=0.25)
        s.log("Home page", "Tweaked CSS", topic="Website", agent="Antigravity",
              started_at=store._iso(T0 - 1800), duration_minutes=15,
              input_tokens=400, output_tokens=100, cost_usd=0.10)
        s.log("Flights", "Booked flights", topic="Holiday trip", agent="Claude Code",
              started_at=store._iso(T0 - 900), duration_minutes=20)
        s.log("Chat", "General note", topic="General", agent="Gemini CLI",
              started_at=store._iso(T0 - 300), duration_minutes=10)

        rep = s.report(days=7, group_by="group")
        self.assertEqual(rep["group_by"], "group")
        self.assertIsNone(rep["filters"]["group"])
        by_id = {g["id"]: g for g in rep["groups"]}
        self.assertEqual(set(by_id.keys()), {"coding", "personal", "uncategorised"})

        coding = by_id["coding"]
        self.assertEqual(coding["key"], "coding")
        self.assertEqual(coding["name"], "Vibe coding")
        self.assertEqual(coding["color"], "#4dd6c8")
        self.assertEqual(coding["icon"], "code")
        self.assertEqual(coding["works"], 2)
        self.assertEqual(coding["seconds"], 45 * 60)
        self.assertEqual(coding["tokens"], 2000)
        self.assertAlmostEqual(coding["cost_usd"], 0.35, places=6)
        self.assertAlmostEqual(coding["share"], 45 / 75, places=4)
        self.assertEqual([t["topic"] for t in coding["topics"]], ["Maprisma Settings", "Website"])
        self.assertEqual([t["topic_key"] for t in coding["topics"]], ["maprisma settings", "website"])
        self.assertEqual(coding["topics"][0]["seconds"], 30 * 60)
        self.assertAlmostEqual(coding["topics"][0]["cost_usd"], 0.25, places=6)
        self.assertEqual(by_id["personal"]["tokens"], 0)

        md = s.report_markdown(rep)
        self.assertIn("## By group", md)
        self.assertIn("| Group | Works | Active time |", md)
        self.assertIn("| Vibe coding | 2 | 45 min |", md)

        # Group filter on report() and list(), including uncategorised
        only_coding = s.report(days=7, group_by="topic", group="coding")
        self.assertEqual(only_coding["filters"]["group"], "coding")
        self.assertEqual(only_coding["totals"]["works"], 2)
        self.assertEqual(len(s.list(days=7, group="coding")), 2)
        self.assertEqual([w["title"] for w in s.list(days=7, group="uncategorised")], ["Chat"])
        self.assertEqual(s.list(days=7, group="mail"), [])

    def test_report_topic_rows_grouped_by_key_most_recent_spelling(self):
        s = self.open()
        s.log("First", "x", topic="Website", started_at=store._iso(T0 - 7200), duration_minutes=10)
        s.log("Second", "y", topic="  website ", started_at=store._iso(T0 - 1800), duration_minutes=20)
        s.log("Third", "z", topic="WEBSITE", started_at=store._iso(T0 - 3600), duration_minutes=5)

        rep = s.report(days=7, group_by="topic")
        self.assertEqual(len(rep["groups"]), 1)
        row = rep["groups"][0]
        self.assertEqual(row["key"], "website")  # most recent started_at spelling
        self.assertEqual(row["topic_key"], "website")
        self.assertEqual(row["works"], 3)
        self.assertEqual(row["active_seconds"], 35 * 60)
        self.assertEqual(row["group"], "coding")
        self.assertEqual(row["color"], "#4dd6c8")

    def test_group_top_topics_capped_at_ten(self):
        s = self.open()
        for i in range(12):
            s.log(f"Task {i}", "done", topic=f"App {i}",
                  started_at=store._iso(T0 - (i + 1) * 60), duration_minutes=i + 1)
        rep = s.report(days=7, group_by="group")
        self.assertEqual(len(rep["groups"]), 1)
        self.assertEqual(len(rep["groups"][0]["topics"]), 10)
        self.assertEqual(rep["groups"][0]["topics"][0]["topic"], "App 11")

    def test_regex_broken_patterns_say_invalid_not_too_complex(self):
        # Syntax is checked before the §11 limits, like the Dart app.
        for p in ["(a){", "(a){3,2}", "(a)++", "((a)+", "a+b+(", "(a)*)", "(a){0101}"]:
            ok, err = store.validate_group_regex(p)
            self.assertFalse(ok, p)
            self.assertNotEqual(err, store.REGEX_TOO_COMPLEX_ERROR, p)
        for p in ["(ab)+", ".?.?x", "(a|b)(c|d)", ".{100}.{100}"]:
            self.assertEqual(store.validate_group_regex(p), (False, store.REGEX_TOO_COMPLEX_ERROR), p)

    def test_regex_syntax_fixture_and_subject_folding(self):
        fixture_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "docs", "topic_groups_cases.json",
        )
        with open(fixture_path, "r", encoding="utf-8") as fh:
            fixture = json.load(fh)
        syntax_cases = fixture["regex_syntax"]
        self.assertGreaterEqual(len(syntax_cases), 55)
        for entry in syntax_cases:
            with self.subTest(pattern=entry["pattern"]):
                ok, _err = store.validate_group_regex(entry["pattern"])
                self.assertEqual(ok, entry["ok"], entry)

        # Regex text stored exactly (no trim), subject is folded and cut to 200 chars (§8.5/8.7)
        cleaned = store.clean_topic_groups({
            "version": 1,
            "groups": [{
                "id": "rx",
                "name": "RX",
                "topics": [],
                "rules": [
                    {"field": "title", "match": "regex", "text": " alpha "},
                    {"field": "title", "match": "regex", "text": "tailmark"},
                ],
            }],
        })
        self.assertEqual(cleaned[0]["rules"][0]["text"], " alpha ")
        self.assertEqual(store.group_of({"topic": "x", "title": "foo  ALPHA\tbar", "agent": ""}, cleaned), "rx")
        # Beyond 200 chars after folding is cut off for regex matching
        long_title = ("a" * 205) + " tailmark"
        self.assertEqual(store.group_of({"topic": "x", "title": long_title, "agent": ""}, cleaned), "uncategorised")
        short_title = ("a" * 180) + " tailmark"
        self.assertEqual(store.group_of({"topic": "x", "title": short_title, "agent": ""}, cleaned), "rx")

    def test_round2_cleaning_limits_names_colors_and_unknown_version(self):
        # §8.3 unknown version: reads what cleans instead of returning defaults
        v2 = {
            "version": 2,
            "groups": [{"id": "g-12345678", "name": "Future", "topics": ["mars"], "rules": []}],
        }
        self.assertTrue(store.topic_groups_version_unknown(v2))
        self.assertTrue(store.topic_groups_version_unknown({"version": True, "groups": []}))
        self.assertFalse(store.topic_groups_version_unknown({"version": 1, "groups": []}))
        self.assertFalse(store.topic_groups_version_unknown({"groups": []}))
        cleaned_v2 = store.clean_topic_groups(v2)
        self.assertEqual([g["id"] for g in cleaned_v2], ["g-12345678"])

        # §8.4 read only first 32 groups, first 20 rules, first 500 topics (and 1000 total)
        raw_groups = [{"id": "Bad Id", "name": "bad"}] + [
            {"id": f"g-{i:08x}", "name": f"G{i}", "topics": [], "rules": []}
            for i in range(35)
        ]
        cleaned_32 = store.clean_topic_groups({"version": 1, "groups": raw_groups})
        self.assertEqual(len(cleaned_32), 31)  # index 0 was invalid; indices 32..35 ignored

        raw_rules = [{"field": "nope", "match": "contains", "text": "x"}] + [
            {"field": "topic", "match": "contains", "text": f"r{i}"}
            for i in range(25)
        ]
        cleaned_rules = store.clean_topic_groups({
            "version": 1,
            "groups": [{"id": "a", "name": "A", "topics": [], "rules": raw_rules}],
        })
        self.assertEqual(len(cleaned_rules[0]["rules"]), 19)  # index 0 invalid; >=20 ignored

        raw_topics_a = ["   "] + [f"ta-{i}" for i in range(510)]
        raw_topics_b = [f"tb-{i}" for i in range(500)]
        raw_topics_c = [f"tc-{i}" for i in range(50)]
        cleaned_topics = store.clean_topic_groups({
            "version": 1,
            "groups": [
                {"id": "a", "name": "A", "topics": raw_topics_a, "rules": []},
                {"id": "b", "name": "B", "topics": raw_topics_b, "rules": []},
                {"id": "c", "name": "C", "topics": raw_topics_c, "rules": []},
            ],
        })
        self.assertEqual(len(cleaned_topics[0]["topics"]), 499)  # index 0 blank; >=500 ignored
        self.assertEqual(len(cleaned_topics[1]["topics"]), 500)
        self.assertEqual(len(cleaned_topics[2]["topics"]), 1)  # total capped at 1000

        # §8.5 rule text length checked after cleaning + control chars -> space
        padded_ok = "   " + ("x" * 79) + "   "
        ctrl_rule = "hello\x01world"
        cleaned_r = store.clean_topic_groups({
            "version": 1,
            "groups": [{"id": "a", "name": "A", "topics": [], "rules": [
                {"field": "topic", "match": "contains", "text": padded_ok},
                {"field": "topic", "match": "contains", "text": ctrl_rule},
                {"field": "topic", "match": "contains", "text": "z" * 81},
            ]}],
        })
        self.assertEqual([r["text"] for r in cleaned_r[0]["rules"]], ["x" * 79, "hello world"])

        # §8.8 group names: secret redaction and '…' when cut at 40
        self.assertEqual(store.clean_group_name("sk-1234567890abcdef123456"), "[REDACTED]")
        cut_name = store.clean_group_name("a" * 50)
        self.assertEqual(len(cut_name), 40)
        self.assertTrue(cut_name.endswith("…"))

        # §8.9 exact colour/icon (no trim) and defaults have "" color/icon
        for dgrp in store.default_topic_groups():
            self.assertEqual(dgrp["color"], "")
            self.assertEqual(dgrp["icon"], "")

    def test_round2_report_sorting_and_latest_topic_group(self):
        # Set up two groups where rules depend on title so one topic can appear in both groups
        self.write_config({
            "topic_groups": {
                "version": 1,
                "groups": [
                    {"id": "first", "name": "First", "color": "#111111", "icon": "code",
                     "topics": [], "rules": [{"field": "title", "match": "contains", "text": "alpha"}]},
                    {"id": "second", "name": "Second", "color": "#222222", "icon": "star",
                     "topics": [], "rules": [{"field": "title", "match": "contains", "text": "beta"}]},
                ],
            }
        })
        s = self.open()
        # Same total seconds (20 min each), but 'second' has 2 works while 'first' has 1:
        # §8.11 sorts by seconds desc, then group position ('first' before 'second').
        s.log("alpha one", "d", topic="zeta", started_at=store._iso(T0 - 3600), duration_minutes=20)
        s.log("beta one", "d", topic="Shared", started_at=store._iso(T0 - 7200), duration_minutes=10)
        s.log("beta two", "d", topic="Shared", started_at=store._iso(T0 - 1800), duration_minutes=10)
        # Also test topic_key tie-break inside 'first' (two topics with equal seconds)
        s.log("alpha two", "d", topic="apple", started_at=store._iso(T0 - 900), duration_minutes=20)
        s.log("beta three", "d", topic="other", started_at=store._iso(T0 - 600), duration_minutes=20)

        rep = s.report(days=7, group_by="group")
        # Both groups have 40 min -> 'first' must precede 'second' by group position
        self.assertEqual([g["id"] for g in rep["groups"]], ["first", "second"])
        self.assertEqual([g["key"] for g in rep["groups"]], ["first", "second"])
        # Inside 'first', 'apple' and 'zeta' both have 20 min -> sorted by topic_key asc
        self.assertEqual([t["topic_key"] for t in rep["groups"][0]["topics"]], ["apple", "zeta"])

        # Topic row's group = group of the topic's LATEST work (§8.11)
        # Log an older 60m work in 'first' and a newer 5m work in 'second' for topic "Flip"
        s.log("alpha old", "d", topic="Flip", started_at=store._iso(T0 - 5000), duration_minutes=60)
        s.log("beta new", "d", topic="Flip", started_at=store._iso(T0 - 100), duration_minutes=5)
        rep_t = s.report(days=7, group_by="topic")
        flip_row = next(r for r in rep_t["groups"] if r["topic_key"] == "flip")
        self.assertEqual(flip_row["group"], "second")
        self.assertEqual(flip_row["color"], "#222222")

    def test_matcher_cached_per_config_content(self):
        self.write_config({
            "topic_groups": {
                "version": 1,
                "groups": [{"id": "g-aaaaaaaa", "name": "One", "topics": ["x"], "rules": []}],
            }
        })
        _g1, m1 = store._cached_topic_groups_and_matcher()
        _g2, m2 = store._cached_topic_groups_and_matcher()
        self.assertIs(m1, m2)
        self.write_config({
            "topic_groups": {
                "version": 1,
                "groups": [{"id": "g-bbbbbbbb", "name": "Two", "topics": ["x"], "rules": []}],
            }
        })
        _g3, m3 = store._cached_topic_groups_and_matcher()
        self.assertIsNot(m1, m3)
        self.assertEqual(m3.group_of({"topic": "x", "title": "", "agent": ""}), "g-bbbbbbbb")

    def test_round3_runaway_regex_and_control_set(self):
        # §9.1/§11: runaway regexes refused (quantified groups, >1 variable quantifier, >3 brace digits)
        for bad in (
            "(a|a)*b", "(a|aa)*c", "((a|b))+", "(?:a(b|c)){2}", "(a|b)?",
            ".*.*.*.*.*x", ".*x.+", "a{2,}b*", "v\\d+\\.\\d+", "a+b|c+d",
            "a{0005}", "a{1,0100}", "a{0001,2}",
            "^v\\d{1,3}\\.\\d+", r"(a\|b)*",
        ):
            with self.subTest(bad=bad):
                ok, _err = store.validate_group_regex(bad)
                self.assertFalse(ok, f"expected refusal for {bad!r}")

        for good in (
            "(gimp|krita) .*", "^v\\d+", "a{005}", "a{1,100}",
            "[a|b]*", "🚀", "[😀-🙏]", "🚀" * 80,
        ):
            with self.subTest(good=good):
                ok, err = store.validate_group_regex(good)
                self.assertTrue(ok, f"expected acceptance for {good!r}, got {err!r}")

        ok_81, _err = store.validate_group_regex("🚀" * 81)
        self.assertFalse(ok_81)

        # §9.2: exact shared control-character set (refused in regex, folded to space in contains/is & items)
        ctrl_samples = [
            "\x00", "\x1f", "\x7f", "\x9f",
            "\u200b", "\u200e", "\u200f",
            "\u2028", "\u2029", "\u202a", "\u202e",
            "\u2060", "\u2066", "\u2069",
            "\ufeff", "\ufff9", "\ufffb",
            "\ud800", "\udfff",
        ]
        for ch in ctrl_samples:
            with self.subTest(cp=f"U+{ord(ch):04X}"):
                ok, _err = store.validate_group_regex(f"a{ch}b")
                self.assertFalse(ok)
                self.assertEqual(store._clean_rule_text(f"smart{ch}home"), "smart home")
                self.assertEqual(store._fold_text(f"Smart{ch}Home"), "smart home")

        # Item title/agent folding uses the exact same control set (§9.2)
        groups = store.clean_topic_groups({
            "version": 1,
            "groups": [{
                "id": "a", "name": "A", "topics": [],
                "rules": [
                    {"field": "title", "match": "contains", "text": "smart\u200bhome"},
                    {"field": "agent", "match": "is", "text": "claude\u202ecode"},
                    {"field": "topic", "match": "contains", "text": "🚀" * 80},
                    {"field": "topic", "match": "contains", "text": "🚀" * 81},
                ],
            }],
        })
        self.assertEqual(len(groups[0]["rules"]), 3)  # 81-emoji rule dropped, 80-emoji rule kept
        self.assertEqual(store.group_of({"topic": "x", "title": "Smart\u2060Home", "agent": "x"}, groups), "a")
        self.assertEqual(store.group_of({"topic": "x", "title": "smarthome", "agent": "x"}, groups), "uncategorised")
        self.assertEqual(store.group_of({"topic": "x", "title": "x", "agent": "Claude\ufeffCode"}, groups), "a")

    def test_round3_report_and_stats_use_stored_topic_verbatim(self):
        # §9.3: topic/group report rows and stats use the stored topic as it is (no re-sanitizing)
        s = self.open()
        w = s.log("Stored topic check", "Done", topic="Placeholder",
                  started_at=store._iso(T0 - 600), duration_minutes=15)
        raw_stored = "  My\u200b  Topic  "
        with s._lock, s._tx() as conn:
            conn.execute("UPDATE works SET topic = ? WHERE id = ?", (raw_stored, w["id"]))

        rep_topic = s.report(days=7, group_by="topic")
        self.assertEqual(len(rep_topic["groups"]), 1)
        self.assertEqual(rep_topic["groups"][0]["key"], raw_stored)

        rep_group = s.report(days=7, group_by="group")
        self.assertEqual(len(rep_group["groups"]), 1)
        self.assertEqual(rep_group["groups"][0]["topics"][0]["topic"], raw_stored)

        st_data = s.stats_data(period="7d")
        self.assertEqual(st_data["by_topic"][0]["key"], raw_stored)
        self.assertEqual(st_data["by_group"][0]["topics"][0]["topic"], raw_stored)

    def test_round4_regex_safety_final_rule_and_timing(self):
        import re
        import time

        expected_err = (
            "Too complex: use at most one ?, *, + or {n,m}, "
            "and only after a single character or class."
        )
        self.assertEqual(store.REGEX_TOO_COMPLEX_ERROR, expected_err)

        # §11.1–§11.7: group quantifiers, >1 variable quantifier, >1 '|' group, brace total >100, branch budget >200.
        too_complex_cases = [
            "(?:ab)+",
            "((a|aa))+b",
            "(?:(?:a|aa))+b",
            "((a|a)){1,30}b",
            "(ab){2}",
            "(ab){1,1}",
            "(a)?",
            ".?" * 26 + "!",
            "a?" * 24 + "b",
            ".*.{0,100}.{0,100}!",
            "a{0,100}" * 4 + "b",
            r"\D{0,100}" * 4 + "#",
            "a?b?",
            r"^v\d{1,3}\.\d+",
            "a{1,2}b{1,2}",
            "a+|b+",
            "a??b?",
            "(a|b)(c|d)",
            "(?:a|b)x(?:c|d)",
            "((a|b)|c)",
            "(a|a)" * 15 + ".*!",
            ".*.{100}.{100}!",
            r"\d{60}\d{60}",
            "(?:a|b|c).*.{99}!",
            "(?:" + "|".join(["a"] * 32) + ").*.{50}!",
            "a|b|c|(?:d|e).{40}",
        ]
        for pat in too_complex_cases:
            with self.subTest(refused=pat):
                ok, err = store.validate_group_regex(pat)
                self.assertFalse(ok, f"expected refusal for {pat!r}")
                self.assertEqual(err, expected_err, f"unexpected error for {pat!r}: {err!r}")

        # Fixed {n} and {n,n} don't count; lazy '?' belongs to its quantifier; <=1 '|' group; brace total <=100; budget <=200.
        accepted_cases = [
            r"^v\d+",
            "photo|image",
            "photo|image|picture",
            "(gimp|krita) .*",
            "(a|b)x|c|d",
            "x{3}y{2}z*",
            "a{3,3}b{2,2}c+",
            "a{3}?b{2}c?",
            "[a-c]x{2,3}?",
            "a+?",
            "a??",
            "[a-z]{2,5}",
            "fix(ed|es) bug",
            r"a\d{4}-\d{2}",
            "x{100}",
            r"\d{50}\d{50}",
            "[^!]*[a-z]{100}!",
            "(?:a|a).*.{99}!",
        ]
        for pat in accepted_cases:
            with self.subTest(accepted=pat):
                ok, err = store.validate_group_regex(pat)
                self.assertTrue(ok, f"expected acceptance for {pat!r}, got {err!r}")

        # Timing test: worst accepted patterns on a 200-char subject stay well under 50 ms.
        subject = "a" * 200
        worst_patterns = [
            "(?:a|a).*.{99}!",
            "(a|aa).*.{99}!",
            "[^!]*[a-z]{100}!",
            ".*" + ("a" * 77) + "!",
            "a{0,50}a{50}b",
            "(a|aa|aaa|aaaa).*a{49}!",
            "(" + "|".join(["a"] * 20) + ").*a{9}!",
        ]
        for pat in worst_patterns:
            with self.subTest(timed=pat):
                ok, err = store.validate_group_regex(pat)
                self.assertTrue(ok, f"expected acceptance for {pat!r}, got {err!r}")
                compiled = re.compile(pat, re.IGNORECASE)
                t0 = time.perf_counter()
                self.assertIsNone(compiled.search(subject))
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(elapsed_ms, 50.0, f"{pat!r} took {elapsed_ms:.2f} ms")


class SchemaV5AndParityTest(StoreTestCase):
    def test_schema_v5_session_links_and_cache_reasoning_tokens(self):
        s = self.open()
        tables = {
            r["name"]
            for r in s._conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        self.assertIn("session_links", tables)
        w = s.log(
            "Token test",
            "Recorded normalized usage.",
            agent="Claude Code",
            duration_minutes=15,
            input_tokens=1000,
            output_tokens=400,
            cache_read_tokens=2500,
            cache_write_tokens=300,
            reasoning_tokens=150,
            cost_usd=0.05,
        )
        self.assertEqual(w["cache_read_tokens"], 2500)
        self.assertEqual(w["cache_write_tokens"], 300)
        self.assertEqual(w["reasoning_tokens"], 150)

        # ON DELETE CASCADE removes session_links rows when a work is deleted.
        s._conn.execute(
            "INSERT INTO session_links (session_key, agent, work_id, updated_at) VALUES (?, ?, ?, ?)",
            ("a" * 64, "claude", w["id"], store._iso(T0)),
        )
        s._conn.commit()
        self.assertTrue(s.delete_finished_work(w["id"], confirm=True))
        left = s._conn.execute("SELECT COUNT(*) FROM session_links WHERE work_id = ?", (w["id"],)).fetchone()[0]
        self.assertEqual(left, 0)

    def test_token_collection_gating_and_corrupt_config_fails_closed(self):
        self.write_config({"token_collection": {"claude": False, "codex": True}})
        s = self.open()
        w_off = s.log(
            "Opted out",
            "Should drop usage.",
            agent="Claude Code",
            input_tokens=500,
            output_tokens=200,
            cache_read_tokens=100,
            cost_usd=0.02,
        )
        self.assertIsNone(w_off["input_tokens"])
        self.assertIsNone(w_off["output_tokens"])
        self.assertIsNone(w_off["cache_read_tokens"])
        self.assertIsNone(w_off["cost_usd"])

        w_on = s.log(
            "Opted in",
            "Should keep usage.",
            agent="Codex",
            input_tokens=500,
            output_tokens=200,
            cache_read_tokens=100,
            cost_usd=0.02,
        )
        self.assertEqual(w_on["input_tokens"], 500)
        self.assertEqual(w_on["cache_read_tokens"], 100)

        # Corrupt config fails closed (False).
        cfg = store.config_path()
        with open(cfg, "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        os.chmod(cfg, 0o600)
        self.assertFalse(store.token_collection_for("codex"))

    def test_edit_and_delete_finished_work_guards(self):
        s = self.open()
        open_w = s.start("Open task")
        with self.assertRaises(StoreError):
            s.edit_finished_work(open_w["id"], title="X", summary="Y")
        with self.assertRaises(StoreError):
            s.delete_finished_work(open_w["id"], confirm=True)

        done_w = s.log("Done task", "Original summary.", duration_minutes=10)
        with self.assertRaises(StoreError):
            s.edit_finished_work(done_w["id"], title="New", summary="New sum", expected_updated_at="stale")
        edited = s.edit_finished_work(
            done_w["id"], title="Edited title", summary="Edited summary.",
            expected_updated_at=done_w["updated_at"],
        )
        self.assertEqual(edited["title"], "Edited title")
        self.assertEqual(edited["summary"], "Edited summary.")
        with self.assertRaises(StoreError):
            s.delete_finished_work(done_w["id"], confirm=False)
        with self.assertRaises(StoreError):
            s.delete_finished_work(done_w["id"], confirm=True, expected_updated_at="stale")
        self.assertTrue(s.delete_finished_work(done_w["id"], confirm=True, expected_updated_at=edited["updated_at"]))
        self.assertIsNone(s.get(done_w["id"]))

    def test_same_second_edit_increments_revision_and_blocks_stale_write(self):
        s = self.open()
        w = s.log("Initial", "Summary.", duration_minutes=5)
        self.assertEqual(w["revision"], 0)
        edited = s.edit_finished_work(
            w["id"], title="Rev1", summary="New.", expected_revision=w["revision"],
        )
        self.assertEqual(edited["revision"], 1)
        self.assertEqual(edited["updated_at"], w["updated_at"])
        with self.assertRaises(StoreError):
            s.edit_finished_work(w["id"], title="Stale", summary="Old.", expected_revision=0)
        with self.assertRaises(StoreError):
            s.delete_finished_work(w["id"], confirm=True, expected_revision=0)
        self.assertTrue(s.delete_finished_work(w["id"], confirm=True, expected_revision=1))

    def test_exact_day_bounds_use_historical_dst_offset(self):
        import subprocess
        script = (
            "import sys; sys.path.insert(0, '/mnt/Data/Projects/omarchy-ai-monitor/scripts'); "
            "import store; "
            "print(store._parse_local_day_bounds('2026-01-15'))"
        )
        env = dict(os.environ, TZ="America/New_York")
        out = subprocess.check_output([sys.executable, "-c", script], env=env, text=True).strip()
        # In January, New York is EST (UTC-5): midnight local = 05:00:00Z (not 04:00:00Z EDT).
        self.assertIn("2026-01-15T05:00:00Z", out)
        self.assertIn("2026-01-16T05:00:00Z", out)

    def test_token_collection_opt_out_gates_on_canonical_client_not_display_label(self):
        self.write_config({"token_collection": {"claude": False}})
        s = self.open()
        w_log = s.log(
            "Custom label", "Should drop usage.",
            agent="Research assistant", client="claude-code",
            input_tokens=500, output_tokens=200, cache_read_tokens=100, cost_usd=0.05,
        )
        self.assertIsNone(w_log["input_tokens"])
        self.assertIsNone(w_log["cache_read_tokens"])
        self.assertIsNone(w_log["cost_usd"])

        w_open = s.start("Open custom", agent="Research assistant", client="claude-code")
        w_upd = s.update(w_open["id"], input_tokens=400, output_tokens=100, cost_usd=0.04)
        self.assertIsNone(w_upd["input_tokens"])
        w_fin = s.finish(w_open["id"], summary="Done.", input_tokens=400, output_tokens=100, cost_usd=0.04)
        self.assertIsNone(w_fin["input_tokens"])
        self.assertIsNone(w_fin["cost_usd"])

    def test_token_collection_opt_out_matches_versioned_pi_client_with_custom_label(self):
        self.write_config({"token_collection": {"pi": False}})
        s = self.open()
        w_log = s.log(
            "Pi custom", "Should drop usage.",
            agent="Research assistant", client="pi-coding-agent/1.2.3",
            input_tokens=800, output_tokens=200, cache_write_tokens=100, cost_usd=0.08,
        )
        self.assertIsNone(w_log["input_tokens"])
        self.assertIsNone(w_log["cache_write_tokens"])
        self.assertIsNone(w_log["cost_usd"])

        w_open = s.start("Open Pi", agent="Research assistant", client="pi-coding-agent/1.2.3")
        w_upd = s.update(w_open["id"], input_tokens=300, cache_write_tokens=50, cost_usd=0.02)
        self.assertIsNone(w_upd["input_tokens"])
        w_fin = s.finish(w_open["id"], summary="Done.", input_tokens=300, cache_write_tokens=50, cost_usd=0.02)
        self.assertIsNone(w_fin["input_tokens"])
        self.assertIsNone(w_fin["cost_usd"])

    def test_token_collection_opt_out_preserves_slash_label_slug(self):
        self.write_config({"token_collection": {"research-assistant": False}})
        self.assertFalse(store.token_collection_for("Research/Assistant"))
        s = self.open()
        w_log = s.log(
            "Slash label", "Should drop usage.",
            agent="Research/Assistant",
            input_tokens=600, output_tokens=150, cost_usd=0.06,
        )
        self.assertIsNone(w_log["input_tokens"])
        self.assertIsNone(w_log["output_tokens"])
        self.assertIsNone(w_log["cost_usd"])

        w_open = s.start("Open slash", agent="Research/Assistant")
        w_fin = s.finish(w_open["id"], summary="Done.", input_tokens=200, output_tokens=50, cost_usd=0.02)
        self.assertIsNone(w_fin["input_tokens"])
        self.assertIsNone(w_fin["cost_usd"])

    def test_token_collection_opt_out_checks_base_client_before_version_suffix_alias(self):
        self.write_config({"token_collection": {"pi": False}})
        self.assertFalse(store.token_collection_for("pi-coding-agent/1.2.3-claude"))
        s = self.open()
        w_log = s.log(
            "Pi version suffix", "Should drop usage.",
            agent="Research assistant", client="pi-coding-agent/1.2.3-claude",
            input_tokens=700, output_tokens=100, cost_usd=0.07,
        )
        self.assertIsNone(w_log["input_tokens"])
        self.assertIsNone(w_log["cost_usd"])

        w_open = s.start("Open Pi suffix", agent="Research assistant", client="pi-coding-agent/1.2.3-claude")
        w_fin = s.finish(w_open["id"], summary="Done.", input_tokens=250, output_tokens=50, cost_usd=0.03)
        self.assertIsNone(w_fin["input_tokens"])
        self.assertIsNone(w_fin["cost_usd"])

    def test_external_same_second_update_triggers_revision_bump(self):
        s = self.open()
        w = s.log("Orig title", "Compared A & B < C.", duration_minutes=5)
        self.assertEqual(w["revision"], 0)
        # Simulate external shared-DB writer (e.g. Maprisma 0.3.5) updating title without revision.
        s._conn.execute("UPDATE works SET title = ? WHERE id = ?", ("External edit", w["id"]))
        s._conn.commit()
        after_ext = s.get(w["id"])
        self.assertEqual(after_ext["revision"], 1)
        with self.assertRaises(StoreError):
            s.edit_finished_work(w["id"], title="Stale", expected_revision=0)
        with self.assertRaises(StoreError):
            s.delete_finished_work(w["id"], confirm=True, expected_revision=0)
        # Title-only edit preserves untouched summary with &, <, >.
        edited = s.edit_finished_work(w["id"], title="New title", expected_revision=1)
        self.assertEqual(edited["title"], "New title")
        self.assertEqual(edited["summary"], "Compared A & B < C.")

    def test_delete_reports_honest_wal_checkpoint_status_when_reader_busy(self):
        import sqlite3
        s = self.open()
        w = s.log("Secret note", "Temporary sensitive summary.", duration_minutes=5)
        reader = sqlite3.connect(s.db_path, isolation_level=None)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM works").fetchone()
            t0 = time.monotonic()
            self.assertTrue(s.delete_finished_work(w["id"], confirm=True))
            elapsed = time.monotonic() - t0
            self.assertFalse(s.last_delete_wal_truncated)
            self.assertLess(elapsed, 1.0)
        finally:
            reader.execute("ROLLBACK")
            reader.close()
        w2 = s.log("Second", "Cleanup now unblocked.", duration_minutes=5)
        self.assertTrue(s.delete_finished_work(w2["id"], confirm=True))
        self.assertTrue(s.last_delete_wal_truncated)

    def test_exact_day_overlap_cursor_pagination_and_agent_activity(self):
        s = self.open()
        # Local timezone day bounds around T0
        local_dt = store._dt.datetime.fromtimestamp(T0, tz=store._dt.timezone.utc).astimezone()
        d_today = local_dt.date()
        d_prev = d_today - store._dt.timedelta(days=1)
        tz = local_dt.tzinfo
        start_prev_late = int(store._dt.datetime(d_prev.year, d_prev.month, d_prev.day, 23, 30, tzinfo=tz).timestamp())
        # Spans 23:30 prev day -> 00:30 today
        s.log("Midnight span", "Crossed midnight.", agent="Claude Code",
              started_at=store._iso(start_prev_late), duration_minutes=60)
        # Ends at exact 00:00 today -> should NOT overlap today
        start_before_mid = int(store._dt.datetime(d_prev.year, d_prev.month, d_prev.day, 23, 0, tzinfo=tz).timestamp())
        s.log("Ends at midnight", "Stops cleanly.", agent="Codex",
              started_at=store._iso(start_before_mid), duration_minutes=60)
        # Manual note should be excluded from agent_activity_summary
        s.log("Browser note", "Manual.", agent="Claude Code", client=store.MANUAL_ENTRY_CLIENT, duration_minutes=5)

        today_rows = s.list(day=d_today.isoformat(), limit=20)
        titles = [r["title"] for r in today_rows]
        self.assertIn("Midnight span", titles)
        self.assertNotIn("Ends at midnight", titles)
        self.assertEqual(s.count_works(day=d_today.isoformat()), len(today_rows))

        # Cursor pagination returns disjoint pages covering all items.
        all_rows = s.list(days=7, limit=20)
        p1 = s.list(days=7, limit=2)
        self.assertEqual(len(p1), 2)
        p2 = s.list(days=7, limit=2, before_started_at=p1[-1]["started_at"], before_id=p1[-1]["id"])
        self.assertTrue(p2)
        self.assertEqual({r["id"] for r in p1} & {r["id"] for r in p2}, set())
        self.assertEqual(len(all_rows), 3)

        act = s.agent_activity_summary()
        self.assertIn("claude", act)
        self.assertEqual(act["claude"]["last_title"], "Midnight span")
        self.assertEqual(act["claude"]["works"], 1)

    def test_agent_activity_summary_ignores_dead_owner_pid_for_receiving(self):
        import pathlib
        fake_proc = pathlib.Path(self.tmp.name) / "fake_proc_recv"
        (fake_proc / "3001").mkdir(parents=True)
        (fake_proc / "3001" / "stat").write_text(
            "3001 (claude) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 555 0 0\n",
            encoding="utf-8",
        )
        self.proc = str(fake_proc)
        s = self.open()
        s.log("Closed agy", "Done.", agent="Antigravity", owner_pid=3002, owner_starttime=666)
        s.log("Open claude", "Done.", agent="Claude Code", owner_pid=3001, owner_starttime=555)
        act = s.agent_activity_summary()
        self.assertEqual(act["agy"]["works"], 1)
        self.assertTrue(act["agy"]["last_at"])
        self.assertIsNone(act["agy"]["last_receiving_at"])
        self.assertIsNotNone(act["claude"]["last_receiving_at"])

    def test_stats_data_includes_coverage_topic_tokens_and_daily_usage(self):
        s = self.open()
        s.log("With usage", "A", topic="Docs", agent="Claude Code", duration_minutes=10,
              input_tokens=100, output_tokens=50, cache_read_tokens=200,
              cache_write_tokens=40, reasoning_tokens=20, cost_usd=0.03)
        s.log("Without usage", "B", topic="Docs", agent="Codex", duration_minutes=10)
        st = s.stats_data(period="7d")
        self.assertEqual(st["totals"]["works"], 2)
        self.assertEqual(st["totals"]["works_with_tokens"], 1)
        self.assertEqual(st["totals"]["cache_read_tokens"], 200)
        self.assertEqual(st["totals"]["cache_write_tokens"], 40)
        self.assertEqual(st["totals"]["reasoning_tokens"], 20)
        docs = next(t for t in st["by_topic"] if t["topic_key"] == "docs")
        self.assertEqual(docs["input_tokens"], 100)
        self.assertEqual(docs["output_tokens"], 50)
        today_bucket = st["daily"][-1]
        self.assertEqual(today_bucket["tokens"], 150)
        self.assertAlmostEqual(today_bucket["cost_usd"], 0.03, places=6)
        self.assertIn("Claude Code", today_bucket["tokens_by_agent"])
        self.assertIn("Claude Code", today_bucket["cost_by_agent"])


if __name__ == "__main__":
    unittest.main()
