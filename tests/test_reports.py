"""Tests for scripts/reports.py (milestone 4).

Run: python3 -m unittest tests.test_reports tests.test_monitor -v
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import reports  # noqa: E402
import store as store_module  # noqa: E402

# Fixed reference time: 2026-12-05 14:00:00 UTC
T0 = 1_796_479_200
HOUR = 3600
DAY = 86400


class FakeClock:
    def __init__(self, t: int = T0):
        self.t = int(t)

    def __call__(self) -> int:
        return self.t

    def tick(self, seconds: int) -> None:
        self.t += int(seconds)


def _iso(ts: int) -> str:
    return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_day(ts: int) -> str:
    return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).astimezone().date().isoformat()


class ReportsTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.home = os.path.join(self.root, "home")
        self.data_home = os.path.join(self.root, "data")
        self.config_home = os.path.join(self.root, "config")
        os.makedirs(self.home, mode=0o700)
        os.makedirs(self.data_home, mode=0o700)
        os.makedirs(self.config_home, mode=0o700)
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "HOME": self.home,
                "XDG_DATA_HOME": self.data_home,
                "XDG_CONFIG_HOME": self.config_home,
            },
        )
        self.env_patch.start()
        self.clock = FakeClock(T0)
        self.st = store_module.open_store(clock=self.clock)

    def tearDown(self):
        self.st.close()
        self.env_patch.stop()
        self.tmp.cleanup()


class TestEmptyDatabase(ReportsTestBase):
    def test_today_empty(self):
        res = reports.today(self.st)
        self.assertEqual(res["day"], _local_day(T0))
        self.assertEqual(res["live"], [])
        self.assertEqual(res["done"], [])

    def test_history_empty(self):
        self.assertEqual(reports.history(self.st), [])

    def test_stats_empty(self):
        for period, expected_days in (("7d", 7), ("30d", 30), ("all", 30)):
            res = reports.stats(self.st, period=period)
            self.assertEqual(res["period"], period)
            self.assertEqual(
                res["totals"],
                {
                    "works": 0,
                    "active_seconds": 0,
                    "input_tokens": None,
                    "output_tokens": None,
                    "cache_read_tokens": None,
                    "cache_write_tokens": None,
                    "reasoning_tokens": None,
                    "works_with_tokens": 0,
                    "cost_usd": None,
                },
            )
            self.assertEqual(res["by_agent"], [])
            self.assertEqual(res["by_topic"], [])
            self.assertEqual(len(res["daily"]), expected_days)
            self.assertEqual(res["daily"][-1]["day"], _local_day(T0))
            for entry in res["daily"]:
                self.assertEqual(entry["active_seconds"], 0)
                self.assertEqual(entry["by_agent"], {})

    def test_export_empty_markdown(self):
        md_path = reports.export(self.st, fmt="markdown")
        with open(md_path, "r", encoding="utf-8") as fh:
            md_text = fh.read()
        self.assertIn("No work entries recorded", md_text)

    def test_json_export_is_gone(self):
        with self.assertRaises(reports.ReportError):
            reports.export(self.st, fmt="json")
        self.assertEqual(reports.VALID_FORMATS, ("markdown", "csv"))


class TestTodayAndLive(ReportsTestBase):
    def test_today_separates_live_done_and_yesterday(self):
        # Finished yesterday
        self.st.log(
            "Yesterday task",
            "Finished yesterday.",
            topic="Docs",
            agent="Claude Code",
            started_at=_iso(T0 - DAY - 600),
            duration_minutes=10,
        )
        # Earlier today (finished)
        w_old = self.st.log(
            "Morning cleanup",
            "Tidied stylesheets.",
            topic="Website",
            agent="Claude Code",
            started_at=_iso(T0 - 2 * HOUR),
            duration_minutes=15,
        )
        # Later today (finished)
        w_new = self.st.log(
            "Afternoon review",
            "Reviewed release notes.",
            topic="Docs",
            agent="Gemini CLI",
            started_at=_iso(T0 - 1800),
            duration_minutes=20,
        )
        # Active right now
        w_active = self.st.start("Live coding", topic="Plugin", agent="Antigravity")
        self.clock.tick(90)
        # Paused right now
        w_paused = self.st.start("Paused draft", topic="Docs", agent="Claude Code")
        self.clock.tick(30)
        self.st.update(w_paused["id"], status="paused")
        self.clock.tick(45)

        res = reports.today(self.st)
        self.assertEqual(res["day"], _local_day(self.clock()))

        live_by_id = {w["id"]: w for w in res["live"]}
        self.assertEqual(set(live_by_id.keys()), {w_active["id"], w_paused["id"]})
        # Active work kept ticking (90 + 30 + 45 = 165s); paused stayed at 30s.
        self.assertEqual(live_by_id[w_active["id"]]["active_seconds"], 165)
        self.assertEqual(live_by_id[w_paused["id"]]["active_seconds"], 30)
        self.assertIsInstance(live_by_id[w_active["id"]]["active_seconds"], int)

        # Done contains only today's finished works, newest first.
        done_ids = [w["id"] for w in res["done"]]
        self.assertEqual(done_ids, [w_new["id"], w_old["id"]])


class TestHistoryGrouping(ReportsTestBase):
    def test_groups_by_local_day_and_filters(self):
        # Day T0 (today): two works
        self.st.log(
            "Today A",
            "First today.",
            topic="Website",
            agent="Claude Code",
            started_at=_iso(T0 - 7200),
            duration_minutes=10,
        )
        self.st.log(
            "Today B",
            "Second today.",
            topic="Taxes",
            agent="Gemini CLI",
            started_at=_iso(T0 - 3600),
            duration_minutes=20,
        )
        # Day T0 - 2 days: one work
        self.st.log(
            "Two days ago",
            "Earlier task.",
            topic="Website",
            agent="Claude Code",
            started_at=_iso(T0 - 2 * DAY),
            duration_minutes=30,
        )

        grouped = reports.history(self.st, days=10)
        self.assertEqual(len(grouped), 2)
        self.assertEqual(grouped[0]["day"], _local_day(T0 - 3600))
        self.assertEqual([w["title"] for w in grouped[0]["works"]], ["Today B", "Today A"])
        self.assertEqual(grouped[1]["day"], _local_day(T0 - 2 * DAY))
        self.assertEqual([w["title"] for w in grouped[1]["works"]], ["Two days ago"])

        # Topic filter (case-insensitive via store.list)
        web_only = reports.history(self.st, days=10, topic="website")
        self.assertEqual(sum(len(d["works"]) for d in web_only), 2)

        # Agent filter
        gem_only = reports.history(self.st, days=10, agent="Gemini CLI")
        self.assertEqual(len(gem_only), 1)
        self.assertEqual(gem_only[0]["works"][0]["title"], "Today B")

    def test_invalid_days_raises_report_error(self):
        with self.assertRaises(reports.ReportError):
            reports.history(self.st, days="nope")
        with self.assertRaises(reports.ReportError):
            reports.history(self.st, days=True)

    def test_local_day_boundary_differs_from_utc_date(self):
        # 2026-12-05T23:30:00Z is 2026-12-06 in UTC+1 and 2026-12-05 in UTC.
        late_utc = 1_796_513_400  # 2026-12-05T23:30:00Z
        clock = FakeClock(late_utc + 600)
        alt_dir = os.path.join(self.root, "tz-store")
        with store_module.open_store(alt_dir, clock=clock) as st:
            st.log(
                "Late evening work",
                "Logged near UTC midnight.",
                topic="Ops",
                agent="Claude Code",
                started_at=_iso(late_utc),
                duration_minutes=5,
            )
            grouped = reports.history(st, days=7)
            self.assertEqual(len(grouped), 1)
            self.assertEqual(grouped[0]["day"], _local_day(late_utc))


class TestStatsSharesAndNullTokens(ReportsTestBase):
    def test_shares_and_null_tokens_rule(self):
        # Log works WITHOUT tokens or cost
        self.st.log(
            "Task 1",
            "Done 1.",
            topic="Website",
            agent="Claude Code",
            started_at=_iso(T0 - 3 * HOUR),
            duration_minutes=30,  # 1800s
        )
        self.st.log(
            "Task 2",
            "Done 2.",
            topic="Docs",
            agent="Gemini CLI",
            started_at=_iso(T0 - 2 * HOUR),
            duration_minutes=10,  # 600s
        )

        st = reports.stats(self.st, period="7d")
        self.assertEqual(st["totals"]["works"], 2)
        self.assertEqual(st["totals"]["active_seconds"], 2400)
        self.assertIsInstance(st["totals"]["active_seconds"], int)
        # Critical rule: tokens/cost MUST be null when no work reported them.
        self.assertIsNone(st["totals"]["input_tokens"])
        self.assertIsNone(st["totals"]["output_tokens"])
        self.assertIsNone(st["totals"]["cost_usd"])

        agents = {a["key"]: a for a in st["by_agent"]}
        self.assertAlmostEqual(agents["Claude Code"]["share"], 0.75, places=4)
        self.assertAlmostEqual(agents["Gemini CLI"]["share"], 0.25, places=4)
        for entry in st["by_agent"] + st["by_topic"]:
            self.assertGreaterEqual(entry["share"], 0.0)
            self.assertLessEqual(entry["share"], 1.0)
            self.assertIsInstance(entry["active_seconds"], int)

        # Daily series has 7 entries ending today with per-agent seconds.
        self.assertEqual(len(st["daily"]), 7)
        today_entry = st["daily"][-1]
        self.assertEqual(today_entry["day"], _local_day(T0))
        self.assertEqual(today_entry["active_seconds"], 2400)
        self.assertEqual(
            today_entry["by_agent"],
            {"Claude Code": 1800, "Gemini CLI": 600},
        )

        # Now add one work that reports tokens (but NOT cost).
        self.st.log(
            "Task 3",
            "Done 3.",
            topic="Website",
            agent="Claude Code",
            started_at=_iso(T0 - DAY),
            duration_minutes=20,
            input_tokens=1200,
            output_tokens=400,
        )
        st2 = reports.stats(self.st, period="7d")
        self.assertEqual(st2["totals"]["input_tokens"], 1200)
        self.assertEqual(st2["totals"]["output_tokens"], 400)
        self.assertIsNone(st2["totals"]["cost_usd"])

        # Add one work reporting cost as well.
        self.st.log(
            "Task 4",
            "Done 4.",
            topic="Website",
            agent="Claude Code",
            started_at=_iso(T0 - 15 * DAY),
            duration_minutes=10,
            cost_usd=0.05,
        )
        # 7d excludes the 15-day-old work; 30d and all include it.
        st7 = reports.stats(self.st, period="7d")
        self.assertIsNone(st7["totals"]["cost_usd"])
        st30 = reports.stats(self.st, period="30d")
        self.assertAlmostEqual(st30["totals"]["cost_usd"], 0.05, places=6)
        self.assertEqual(len(st30["daily"]), 30)
        st_all = reports.stats(self.st, period="all")
        self.assertEqual(st_all["totals"]["works"], 4)
        self.assertEqual(len(st_all["daily"]), 30)

    def test_invalid_period(self):
        with self.assertRaises(reports.ReportError):
            reports.stats(self.st, period="90d")

    def test_many_works_over_100_daily_and_totals_accurate(self):
        # Insert 120 works across 3 days so store.report().items is truncated (>100).
        for i in range(120):
            day_offset = i % 3
            agent = "Claude Code" if i % 2 == 0 else "Gemini CLI"
            self.st.log(
                f"Batch task {i}",
                f"Summary for task {i}.",
                topic="Batch",
                agent=agent,
                started_at=_iso(T0 - day_offset * DAY - (i + 1) * 10),
                duration_minutes=1,  # 60s each
            )
        st = reports.stats(self.st, period="7d")
        self.assertEqual(st["totals"]["works"], 120)
        self.assertEqual(st["totals"]["active_seconds"], 120 * 60)
        # Each of the 3 days has 40 works (20 Claude, 20 Gemini) = 2400s total.
        recent_three = st["daily"][-3:]
        for entry in recent_three:
            self.assertEqual(entry["active_seconds"], 40 * 60)
            self.assertEqual(entry["by_agent"]["Claude Code"], 20 * 60)
            self.assertEqual(entry["by_agent"]["Gemini CLI"], 20 * 60)

        # history() respects store.list's 100-item bound.
        hist = reports.history(self.st, days=7)
        self.assertEqual(sum(len(d["works"]) for d in hist), 100)


class TestExport(ReportsTestBase):
    def test_default_path_modes_and_markdown_content(self):
        self.st.log(
            "Design landing header",
            "Reworked navigation and improved contrast for readers.",
            topic="Website",
            agent="Claude Code",
            highlights=["Cleaner top links", "Higher text contrast"],
            started_at=_iso(T0 - 1800),
            duration_minutes=25,
        )

        out_path = reports.export(self.st, days=30, fmt="markdown")
        expected_dir = os.path.join(self.home, "Documents", "AI Monitor")
        expected_name = f"ai-monitor-{_local_day(T0)}.md"
        self.assertEqual(out_path, os.path.join(expected_dir, expected_name))

        # Check folder mode 0700 and file mode 0600.
        dir_mode = stat.S_IMODE(os.lstat(expected_dir).st_mode)
        file_mode = stat.S_IMODE(os.lstat(out_path).st_mode)
        self.assertEqual(dir_mode, 0o700)
        self.assertEqual(file_mode, 0o600)

        # No temporary files left behind.
        entries = os.listdir(expected_dir)
        self.assertEqual(entries, [expected_name])

        with open(out_path, "r", encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn(f"## {_local_day(T0)}", text)
        self.assertIn("### Design landing header", text)
        self.assertIn("Claude Code", text)
        self.assertIn("25 min", text)
        self.assertIn("Reworked navigation", text)
        self.assertIn("- Cleaner top links", text)
        self.assertIn("- Higher text contrast", text)
        # Tokens/cost omitted when not reported.
        self.assertNotIn("Tokens:", text)
        self.assertNotIn("Cost:", text)

    def test_custom_target_dir(self):
        self.st.log("Budget review", "Checked monthly totals.", topic="Finance",
                    agent="Antigravity", started_at=_iso(T0 - 600), duration_minutes=10)
        custom_dir = os.path.join(self.root, "exports")
        out_path = reports.export(self.st, days=7, target_dir=custom_dir)
        self.assertTrue(out_path.endswith(f"ai-monitor-{_local_day(T0)}.md"))
        self.assertEqual(stat.S_IMODE(os.lstat(custom_dir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.lstat(out_path).st_mode), 0o600)
        with open(out_path, "r", encoding="utf-8") as fh:
            self.assertIn("Budget review", fh.read())

    def test_refuses_symlinked_folder(self):
        real_dir = os.path.join(self.root, "real")
        os.makedirs(real_dir, mode=0o700)
        link_dir = os.path.join(self.root, "link")
        os.symlink(real_dir, link_dir)

        with self.assertRaises(reports.ReportError) as ctx:
            reports.export(self.st, target_dir=link_dir)
        self.assertIn("symbolic link", str(ctx.exception))

    def test_refuses_symlinked_default_folder(self):
        docs = os.path.join(self.home, "Documents")
        os.makedirs(docs, mode=0o700)
        real_dir = os.path.join(self.root, "real-default")
        os.makedirs(real_dir, mode=0o700)
        os.symlink(real_dir, os.path.join(docs, "AI Monitor"))

        with self.assertRaises(reports.ReportError):
            reports.export(self.st)

    def test_refuses_foreign_owned_folder(self):
        custom_dir = os.path.join(self.root, "foreign")
        os.makedirs(custom_dir, mode=0o700)
        with mock.patch.object(reports, "_euid", return_value=os.geteuid() + 1):
            with self.assertRaises(reports.ReportError) as ctx:
                reports.export(self.st, target_dir=custom_dir)
        self.assertIn("another user", str(ctx.exception))

    def test_refuses_group_or_world_writable_folder(self):
        custom_dir = os.path.join(self.root, "writable")
        os.makedirs(custom_dir, mode=0o700)
        os.chmod(custom_dir, 0o775)
        with self.assertRaises(reports.ReportError) as ctx:
            reports.export(self.st, target_dir=custom_dir)
        self.assertIn("other users can write", str(ctx.exception))

    def test_refuses_symlinked_destination_file(self):
        custom_dir = os.path.join(self.root, "dest-link")
        os.makedirs(custom_dir, mode=0o700)
        victim = os.path.join(self.root, "victim.md")
        with open(victim, "w", encoding="utf-8") as fh:
            fh.write("untouched")
        dest = os.path.join(custom_dir, f"ai-monitor-{_local_day(T0)}.md")
        os.symlink(victim, dest)

        with self.assertRaises(reports.ReportError):
            reports.export(self.st, target_dir=custom_dir)
        with open(victim, "r", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "untouched")

    def test_invalid_format_raises(self):
        with self.assertRaises(reports.ReportError):
            reports.export(self.st, fmt="html")


class ExportDirChmodFailureTest(unittest.TestCase):
    def test_chmod_failure_becomes_report_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "exports")
            os.mkdir(target, 0o755)
            os.chmod(target, 0o755)
            with mock.patch.object(reports.os, "fchmod", side_effect=PermissionError(1, "Operation not permitted")):
                with self.assertRaises(reports.ReportError):
                    reports._prepare_export_dir(target)


class TestM6ReviewFixes(ReportsTestBase):
    """Milestone 6 review fixes (each test failed before its fix)."""

    def test_stats_all_has_no_cutoff(self):
        self.st.log("Two years ago", "x", started_at=_iso(T0 - 730 * DAY), duration_minutes=60)
        self.st.log("Last week", "x", started_at=_iso(T0 - 3 * DAY), duration_minutes=30)
        self.assertEqual(reports.stats(self.st, period="30d")["totals"]["works"], 1)
        res = reports.stats(self.st, period="all")
        self.assertEqual(res["totals"]["works"], 2)
        self.assertEqual(res["totals"]["active_seconds"], 5400)
        self.assertEqual(len(res["daily"]), 30)  # the chart stays at 30 days

    def test_stats_by_billing_carries_the_plan(self):
        folder = os.path.join(self.config_home, "ai-monitor")
        os.makedirs(folder, mode=0o700)
        with open(os.path.join(folder, "config.json"), "w", encoding="utf-8") as fh:
            json.dump({"billing": {"claude": {"type": "subscription", "plan": "Claude Max"}}}, fh)
        os.chmod(os.path.join(folder, "config.json"), 0o600)
        self.st.log("A", "x", agent="claude-code", started_at=_iso(T0 - 600), duration_minutes=5)
        res = reports.stats(self.st, period="7d")
        self.assertEqual([(b["key"], b["plan"]) for b in res["by_billing"]],
                         [("subscription", "Claude Max")])

    def test_markdown_uses_the_store_escaper(self):
        self.assertIs(reports.md_escape, store_module.md_escape)
        self.assertEqual(reports._md_inline("Tom & *Jerry*"), "Tom \\& \\*Jerry\\*")


class TestTopicGroupReportsAndCsv(ReportsTestBase):
    """Task 07: group-filtered stats, weekly/agent/trend series, Markdown By group, CSV export."""

    def test_stats_group_series_and_group_filter(self):
        # Current 7d period
        self.st.log("App feature", "Done", topic="Maprisma App", agent="Claude Code",
                    started_at=_iso(T0 - 1 * DAY), duration_minutes=40, cost_usd=0.40)
        self.st.log("Site tweaks", "Done", topic="Website", agent="Antigravity",
                    started_at=_iso(T0 - 2 * DAY), duration_minutes=20, cost_usd=0.10)
        self.st.log("Reply email", "Done", topic="Email", agent="Claude Code",
                    started_at=_iso(T0 - 1 * DAY), duration_minutes=15)
        # Previous 7d period (8-14 days ago)
        self.st.log("Old code", "Done", topic="Script", agent="Claude Code",
                    started_at=_iso(T0 - 10 * DAY), duration_minutes=25)
        self.st.log("Old trip", "Done", topic="Holiday trip", agent="Claude Code",
                    started_at=_iso(T0 - 9 * DAY), duration_minutes=30)

        st7 = reports.stats(self.st, period="7d")
        by_group = {g["id"]: g for g in st7["by_group"]}
        self.assertEqual(set(by_group.keys()), {"coding", "mail"})
        self.assertEqual(by_group["coding"]["seconds"], 60 * 60)
        self.assertAlmostEqual(by_group["coding"]["cost_usd"], 0.50, places=6)
        self.assertEqual(len(by_group["coding"]["topics"]), 2)

        # Daily carries by_group alongside by_agent
        daily_group_sum = sum(sum(d["by_group"].values()) for d in st7["daily"])
        self.assertEqual(daily_group_sum, 75 * 60)

        # Weekly ISO weeks
        self.assertGreaterEqual(len(st7["group_weekly"]), 1)
        self.assertEqual(sum(w["active_seconds"] for w in st7["group_weekly"]), 75 * 60)
        for w in st7["group_weekly"]:
            self.assertRegex(w["week"], r"^\d{4}-W\d{2}$")

        # Group x agent matrix
        ga = {(r["group"], r["agent"]): r for r in st7["group_agent"]}
        self.assertEqual(ga[("coding", "Claude Code")]["seconds"], 40 * 60)
        self.assertAlmostEqual(ga[("coding", "Claude Code")]["cost_usd"], 0.40, places=6)
        self.assertEqual(ga[("coding", "Antigravity")]["seconds"], 20 * 60)
        self.assertEqual(ga[("mail", "Claude Code")]["seconds"], 15 * 60)

        # Trend: this 7d vs previous 7d
        trend = {t["id"]: t for t in st7["group_trend"]}
        self.assertEqual(trend["coding"]["current_seconds"], 60 * 60)
        self.assertEqual(trend["coding"]["previous_seconds"], 25 * 60)
        self.assertEqual(trend["coding"]["delta_seconds"], 35 * 60)
        self.assertEqual(trend["mail"]["delta_seconds"], 15 * 60)
        self.assertEqual(trend["personal"]["current_seconds"], 0)
        self.assertEqual(trend["personal"]["previous_seconds"], 30 * 60)
        self.assertEqual(trend["personal"]["delta_seconds"], -30 * 60)

        # Group filter narrows every stat to that group
        only_mail = reports.stats(self.st, period="7d", group="mail")
        self.assertEqual(only_mail["group"], "mail")
        self.assertEqual(only_mail["totals"]["works"], 1)
        self.assertEqual(only_mail["totals"]["active_seconds"], 15 * 60)
        self.assertEqual([g["id"] for g in only_mail["by_group"]], ["mail"])
        self.assertEqual([r["group"] for r in only_mail["group_agent"]], ["mail"])
        self.assertEqual([t["id"] for t in only_mail["group_trend"]], ["mail"])

        # "all" period compares the last 30 days vs the 30 days before (§10), matching "30d"
        st_30 = reports.stats(self.st, period="30d")
        st_all = reports.stats(self.st, period="all")
        self.assertEqual(st_all["group_trend"], st_30["group_trend"])
        self.assertGreater(len(st_all["group_trend"]), 0)

    def test_markdown_by_group_and_csv_export_with_formula_guard(self):
        import csv
        self.st.log(
            '=HYPERLINK("http://evil")', "Checked formula",
            topic="Website", agent="Claude Code", model="claude-sonnet",
            started_at=_iso(T0 - 3600), duration_minutes=15,
            input_tokens=120, output_tokens=80, cost_usd=0.05,
        )
        self.st.log(
            '+sum, "quoted" title', "Handled quotes",
            topic="-Admin", agent="@bot",
            started_at=_iso(T0 - 1800), duration_minutes=10,
        )

        # Markdown export includes By group
        md_path = reports.export(self.st, days=7, fmt="markdown")
        with open(md_path, "r", encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("## By group", md)
        self.assertIn("Vibe coding", md)
        self.assertIn("Uncategorised", md)

        # CSV export: RFC 4180, UTF-8, 0600, formula injection prefixed with '
        csv_path = reports.export(self.st, days=7, fmt="csv")
        self.assertTrue(csv_path.endswith(f"ai-monitor-{_local_day(T0)}.csv"))
        self.assertEqual(stat.S_IMODE(os.lstat(csv_path).st_mode), 0o600)
        with open(csv_path, "rb") as raw_fh:
            raw_bytes = raw_fh.read()
        self.assertIn(b"\r\n", raw_bytes)
        rows = list(csv.DictReader(raw_bytes.decode("utf-8").splitlines()))
        self.assertEqual(
            list(rows[0].keys()),
            ["started_at", "ended_at", "title", "topic", "group", "agent", "model",
             "active_seconds", "input_tokens", "output_tokens", "cost_usd", "outcome",
             "cache_read_tokens", "cache_write_tokens", "reasoning_tokens"],
        )
        self.assertEqual(len(rows), 2)
        # Oldest first (§8.12): '=HYPERLINK(...)' then '+sum, "quoted" title'
        self.assertEqual(rows[0]["title"], '\'=HYPERLINK("http://evil")')
        self.assertEqual(rows[0]["group"], "Vibe coding")
        self.assertEqual(rows[0]["model"], "claude-sonnet")
        self.assertEqual(rows[0]["active_seconds"], "900")
        self.assertEqual(rows[0]["input_tokens"], "120")
        self.assertEqual(rows[0]["output_tokens"], "80")
        self.assertEqual(rows[0]["cost_usd"], "0.05")
        self.assertEqual(rows[0]["outcome"], "done")
        self.assertEqual(rows[1]["title"], '\'+sum, "quoted" title')
        self.assertEqual(rows[1]["topic"], "'-Admin")
        self.assertEqual(rows[1]["agent"], "'@bot")
        self.assertEqual(rows[1]["group"], "Uncategorised")

        # CSV export respects group filter
        csv_coding = reports.export(self.st, days=7, fmt="csv", group="coding",
                                    target_dir=os.path.join(self.root, "only-coding"))
        with open(csv_coding, "r", encoding="utf-8", newline="") as fh:
            filtered_rows = list(csv.DictReader(fh))
        self.assertEqual(len(filtered_rows), 1)
        self.assertEqual(filtered_rows[0]["group"], "Vibe coding")

    def test_csv_export_over_100_rows_oldest_first_and_cells(self):
        import csv
        for i in range(125):
            self.st.log(
                f"Row {i:03d}", "Done",
                topic="Website", agent="Claude Code",
                started_at=_iso(T0 - (125 - i) * 60),
                duration_minutes=1,
                cost_usd=1e-05 if i == 0 else (2.0 if i == 1 else (0.0 if i == 2 else None)),
            )
        # Open work must have empty outcome (no status fallback)
        open_w = self.st.start("Still running", topic="General", agent="Claude Code")

        csv_path = reports.export(
            self.st, days=7, fmt="csv",
            group_names={"coding": "Programmieren", "uncategorised": "Ohne Gruppe"},
            target_dir=os.path.join(self.root, "csv-all"),
        )
        with open(csv_path, "r", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 126)  # > 100 works exported
        self.assertEqual(rows[0]["title"], "Row 000")  # oldest first
        self.assertEqual(rows[124]["title"], "Row 124")
        self.assertEqual(rows[125]["title"], "Still running")
        # Plain decimal cost formatting (no exponent, no trailing zeros)
        self.assertEqual(rows[0]["cost_usd"], "0.00001")
        self.assertEqual(rows[1]["cost_usd"], "2")
        self.assertEqual(rows[2]["cost_usd"], "0")
        self.assertEqual(rows[3]["cost_usd"], "")
        # Open work outcome is empty (no 'active' fallback)
        self.assertEqual(rows[125]["outcome"], "")
        self.assertEqual(open_w["status"], "active")
        # Shown/translated group names
        self.assertEqual(rows[0]["group"], "Programmieren")
        self.assertEqual(rows[125]["group"], "Ohne Gruppe")

        # Newlines preserved inside RFC 4180 quoted CSV cells
        rendered = reports._render_csv(
            [{
                "started_at": "2026-12-06T10:00:00Z",
                "ended_at": "2026-12-06T10:05:00Z",
                "title": "Line one\nLine two",
                "topic": "Notes",
                "group": "uncategorised",
                "agent": "Claude Code",
                "model": None,
                "active_seconds": 300,
                "input_tokens": None,
                "output_tokens": None,
                "cost_usd": 0.00001,
                "outcome": None,
            }],
            reports._group_meta_map()[0],
        )
        parsed = list(csv.DictReader(rendered.splitlines(keepends=True)))
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["title"], "Line one\nLine two")
        self.assertEqual(parsed[0]["cost_usd"], "0.00001")
        self.assertEqual(parsed[0]["outcome"], "")

        # Markdown export also follows topic/agent/group filters
        md_only = reports.export(
            self.st, days=7, fmt="markdown", group="uncategorised",
            target_dir=os.path.join(self.root, "md-filtered"),
        )
        with open(md_only, "r", encoding="utf-8") as fh:
            md_text = fh.read()
        self.assertIn("Still running", md_text)
        self.assertNotIn("Row 000", md_text)

    def test_stats_one_pass_single_query(self):
        for i in range(110):
            self.st.log(
                f"Task {i}", "Done",
                topic="Website" if i % 2 == 0 else "Email",
                agent="Claude Code" if i % 3 == 0 else "Antigravity",
                started_at=_iso(T0 - (i % 12) * DAY - i * 10),
                duration_minutes=5,
                cost_usd=0.01,
            )
        calls = []
        orig_read = self.st._read

        def counting_read(sql, params=()):
            calls.append(sql)
            return orig_read(sql, params)

        with mock.patch.object(self.st, "_read", side_effect=counting_read):
            res = reports.stats(self.st, period="7d")
        self.assertEqual(len(calls), 1)  # single SQL query, single pass!
        self.assertGreater(res["totals"]["works"], 50)
        self.assertGreaterEqual(len(res["by_group"]), 2)
        self.assertGreaterEqual(len(res["group_weekly"]), 1)
        self.assertGreaterEqual(len(res["group_agent"]), 2)
        self.assertGreaterEqual(len(res["group_trend"]), 2)

    def test_round3_csv_cells_keep_stored_values_verbatim(self):
        import csv
        import io
        # §9.3: CSV cells keep stored values as they are (no format-char stripping, no \r -> \n),
        # applying only the formula guard and RFC 4180 quoting.
        raw_title = "Line1\rLine2\r\nLine3\nzw\u200bsp\u202erlo\ufeffbom"
        raw_topic = "=smart\u200bhome\rtopic"
        raw_agent = "+agent\r\u2060bot"
        rendered = reports._render_csv(
            [{
                "started_at": "2026-12-06T10:00:00Z",
                "ended_at": "2026-12-06T10:05:00Z",
                "title": raw_title,
                "topic": raw_topic,
                "group": "uncategorised",
                "agent": raw_agent,
                "model": None,
                "active_seconds": 300,
                "input_tokens": None,
                "output_tokens": None,
                "cost_usd": 0.05,
                "outcome": "done",
            }],
            reports._group_meta_map()[0],
        )
        parsed = list(csv.DictReader(io.StringIO(rendered, newline="")))
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["title"], raw_title)
        self.assertEqual(parsed[0]["topic"], "'" + raw_topic)
        self.assertEqual(parsed[0]["agent"], "'" + raw_agent)

    def test_round4_stats_all_group_trend_last_30_vs_prev_30(self):
        # §10: for range "all", group_trend compares the last 30 days (same boundaries as 30d)
        # with the 30 days before that, with the same fields/sorting and group filter applied.
        # Within last 30 days:
        self.st.log("Recent app", "Done", topic="Maprisma App", agent="Claude Code",
                    started_at=_iso(T0 - 5 * DAY), duration_minutes=40)
        self.st.log("Recent mail", "Done", topic="Email", agent="Claude Code",
                    started_at=_iso(T0 - 20 * DAY), duration_minutes=15)
        # Active work (counted in current 30d window):
        self.st.start("Active site", topic="Website", agent="Claude Code")
        # Previous 30 days (31..60 days ago):
        self.st.log("Prev code", "Done", topic="Script", agent="Claude Code",
                    started_at=_iso(T0 - 35 * DAY), duration_minutes=25)
        self.st.log("Prev trip", "Done", topic="Holiday trip", agent="Claude Code",
                    started_at=_iso(T0 - 50 * DAY), duration_minutes=30)
        # Older than 60 days (included in all-time totals/by_group, excluded from 30d trend):
        self.st.log("Old lights", "Done", topic="Home Assistant", agent="Claude Code",
                    started_at=_iso(T0 - 90 * DAY), duration_minutes=50)
        self.st.log("Very old code", "Done", topic="Website", agent="Claude Code",
                    started_at=_iso(T0 - 95 * DAY), duration_minutes=60)

        # Single SQL query still holds for period="all"
        calls = []
        orig_read = self.st._read
        def counting_read(sql, params=()):
            calls.append(sql)
            return orig_read(sql, params)
        with mock.patch.object(self.st, "_read", side_effect=counting_read):
            st_all = reports.stats(self.st, period="all")
        self.assertEqual(len(calls), 1)

        st_30 = reports.stats(self.st, period="30d")
        # All-time totals/by_group include the 90+ day old works
        all_groups = {g["id"]: g for g in st_all["by_group"]}
        self.assertIn("home", all_groups)
        self.assertEqual(all_groups["home"]["seconds"], 50 * 60)
        self.assertEqual(all_groups["coding"]["seconds"], (40 + 25 + 60) * 60)

        # Trend for "all" matches "30d" identically (same boundaries, fields, sorting)
        self.assertEqual(st_all["group_trend"], st_30["group_trend"])
        trend = {t["id"]: t for t in st_all["group_trend"]}
        self.assertEqual(set(trend.keys()), {"coding", "mail", "personal"})
        self.assertNotIn("home", trend)
        self.assertEqual(trend["coding"]["current_seconds"], 40 * 60)
        self.assertEqual(trend["coding"]["previous_seconds"], 25 * 60)
        self.assertEqual(trend["coding"]["delta_seconds"], 15 * 60)
        self.assertEqual(trend["mail"]["current_seconds"], 15 * 60)
        self.assertEqual(trend["mail"]["previous_seconds"], 0)
        self.assertEqual(trend["mail"]["delta_seconds"], 15 * 60)
        self.assertEqual(trend["personal"]["current_seconds"], 0)
        self.assertEqual(trend["personal"]["previous_seconds"], 30 * 60)
        self.assertEqual(trend["personal"]["delta_seconds"], -30 * 60)
        # Sorting: max(curr, prev) desc -> coding (40m), personal (30m), mail (15m)
        self.assertEqual([t["id"] for t in st_all["group_trend"]], ["coding", "personal", "mail"])

        # Group filter applies to "all" trend too
        all_personal = reports.stats(self.st, period="all", group="personal")
        thirty_personal = reports.stats(self.st, period="30d", group="personal")
        self.assertEqual(all_personal["group_trend"], thirty_personal["group_trend"])
        self.assertEqual([t["id"] for t in all_personal["group_trend"]], ["personal"])

        # Group with works only >60 days ago has empty trend when filtered
        all_home = reports.stats(self.st, period="all", group="home")
        self.assertEqual(all_home["totals"]["works"], 1)
        self.assertEqual(all_home["group_trend"], [])

        # Fallback path without stats_data (_build_group_trend) also computes 30d vs prev 30d for "all"
        class _ReportOnlyStore:
            def __init__(self, inner):
                self._inner = inner
            def report(self, **kw):
                return self._inner.report(**kw)
            def list(self, **kw):
                return self._inner.list(**kw)

        fallback_all = reports.stats(_ReportOnlyStore(self.st), period="all")
        self.assertEqual(fallback_all["group_trend"], st_all["group_trend"])
        fallback_personal = reports.stats(_ReportOnlyStore(self.st), period="all", group="personal")
        self.assertEqual(fallback_personal["group_trend"], all_personal["group_trend"])

    def test_export_respects_query_filter_for_markdown_and_csv(self):
        self.st.log("Italian train trip", "Booked Munich to Rome night train.", topic="Travel", duration_minutes=15)
        self.st.log("Private tax note", "Reviewed receipts.", topic="Finance", duration_minutes=45)
        export_dir = os.path.join(self.tmp.name, "q_export")
        md_path = reports.export(self.st, days=7, fmt="markdown", target_dir=export_dir, query="Rome")
        with open(md_path, encoding="utf-8") as fh:
            md_text = fh.read()
        self.assertIn("Italian train trip", md_text)
        self.assertNotIn("Private tax note", md_text)
        self.assertIn("15 min", md_text)
        self.assertNotIn("1 h 00 min", md_text)

        csv_path = reports.export(self.st, days=7, fmt="csv", target_dir=export_dir, query="Rome")
        with open(csv_path, encoding="utf-8") as fh:
            csv_text = fh.read()
        self.assertIn("Italian train trip", csv_text)
        self.assertNotIn("Private tax note", csv_text)

    def test_everyday_markdown_hides_usage_and_exact_day_export(self):
        self.st.log(
            "Usage work", "Did work.", topic="Dev", agent="Claude Code",
            duration_minutes=20, input_tokens=1000, output_tokens=500, cost_usd=0.25,
        )
        export_dir = os.path.join(self.tmp.name, "usage_export")
        day_str = _local_day(T0)
        md_everyday = reports.export(
            self.st, day=day_str, fmt="markdown", target_dir=export_dir, include_usage=False,
        )
        self.assertTrue(md_everyday.endswith(f"ai-monitor-{day_str}.md"))
        with open(md_everyday, encoding="utf-8") as fh:
            text_ev = fh.read()
        self.assertIn(f"Day: {day_str}", text_ev)
        self.assertNotIn("Tokens:", text_ev)
        self.assertNotIn("Cost:", text_ev)

        md_dev = reports.export(
            self.st, day=day_str, fmt="markdown", target_dir=export_dir, include_usage=True,
        )
        with open(md_dev, encoding="utf-8") as fh:
            text_dev = fh.read()
        self.assertIn("Tokens: 1,000 in, 500 out", text_dev)
        self.assertIn("Cost: $0.25", text_dev)

    def test_markdown_export_paginates_over_100_works(self):
        for i in range(115):
            self.st.log(f"Paged item {i:03d}", "ok", started_at=_iso(T0 - (115 - i) * 60), duration_minutes=1)
        export_dir = os.path.join(self.tmp.name, "paged_export")
        md_path = reports.export(self.st, days=7, fmt="markdown", target_dir=export_dir)
        with open(md_path, encoding="utf-8") as fh:
            md_text = fh.read()
        self.assertIn("Paged item 000", md_text)
        self.assertIn("Paged item 114", md_text)

    def test_group_history_carries_midnight_span_into_timeline_without_duplicating_cards(self):
        local_dt = _dt.datetime.fromtimestamp(T0, tz=_dt.timezone.utc).astimezone()
        d_today = local_dt.date()
        d_prev = d_today - _dt.timedelta(days=1)
        tz = local_dt.tzinfo
        start_prev = int(_dt.datetime(d_prev.year, d_prev.month, d_prev.day, 23, 30, tzinfo=tz).timestamp())
        end_today = int(_dt.datetime(d_today.year, d_today.month, d_today.day, 1, 0, tzinfo=tz).timestamp())
        start_today = int(_dt.datetime(d_today.year, d_today.month, d_today.day, 2, 0, tzinfo=tz).timestamp())
        works = [
            {"id": "w-span", "title": "Span", "started_at": _iso(start_prev), "ended_at": _iso(end_today), "status": "done"},
            {"id": "w-today", "title": "Today", "started_at": _iso(start_today), "ended_at": _iso(start_today + 600), "status": "done"},
        ]
        grouped = reports.group_history_works_by_day(works, now_ts=T0)
        by_day = {g["day"]: g for g in grouped}
        self.assertEqual([w["id"] for w in by_day[d_today.isoformat()]["works"]], ["w-today"])
        self.assertEqual({w["id"] for w in by_day[d_today.isoformat()]["timeline_works"]}, {"w-today", "w-span"})
        self.assertEqual([w["id"] for w in by_day[d_prev.isoformat()]["works"]], ["w-span"])


if __name__ == "__main__":
    unittest.main()
