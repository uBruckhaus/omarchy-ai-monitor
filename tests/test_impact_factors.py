"""Tests for scripts/impact_factors.py (validation, diff, safe storage, estimates)."""

from __future__ import annotations

import copy
import json
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import impact_factors  # noqa: E402


class TestImpactFactors(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg_dir = os.path.join(self.tmp.name, "ai-monitor")
        os.mkdir(self.cfg_dir, 0o700)

    def _valid_candidate(self, **overrides):
        table = impact_factors.default_factor_table()
        table["version"] = "2026.12-test"
        table["updated_at"] = "2026-12-20"
        table.update(overrides)
        return table

    def test_parse_rejects_bad_schema_units_ranges_urls_and_utf8(self):
        # Bad UTF-8 / invalid JSON
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(b"\xff\xfe".decode("latin-1"))
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json("{bad json")
        # Oversized
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(" " * (impact_factors.MAX_BYTES + 10))
        # Wrong schema version
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(json.dumps(self._valid_candidate(schema_version=99)))
        # Wrong unit
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(json.dumps(self._valid_candidate(energy_unit="kWh/prompt")))
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(json.dumps(self._valid_candidate(water_unit="L/prompt")))
        # Unordered range (low > mid)
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(
                json.dumps(self._valid_candidate(energy_wh_per_1k_tokens={"low": 2.0, "mid": 1.0, "high": 3.0}))
            )
        # Non-HTTPS source URL
        bad_src = [{"name": "Bad", "url": "http://example.com/a", "published_date": "2026-01", "scope_note": "ok"}]
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(json.dumps(self._valid_candidate(sources=bad_src)))
        # cache_read_weight > 1
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(json.dumps(self._valid_candidate(cache_read_weight=1.5)))

    def test_estimate_impact_weighted_tokens_no_reasoning_double_count(self):
        table = impact_factors.default_factor_table()
        # input=1000, output=500, cache_write=500, cache_read=10000 (weight 0.1 => 1000), reasoning=4000 (ignored!)
        est = impact_factors.estimate_impact(
            {
                "works": 3,
                "works_with_tokens": 2,
                "input_tokens": 1000,
                "output_tokens": 500,
                "cache_read_tokens": 10000,
                "cache_write_tokens": 500,
                "reasoning_tokens": 4000,
            },
            table,
        )
        self.assertTrue(est["has_estimate"])
        self.assertEqual(est["active_tokens"], 3000)
        # 3.0k weighted tokens * 1.0 Wh/1k = 3.0 Wh mid
        self.assertAlmostEqual(est["energy_wh"]["mid"], 3.0, places=4)
        self.assertAlmostEqual(est["direct_water_ml"]["mid"], 1.8, places=4)
        self.assertAlmostEqual(est["indirect_water_ml"]["mid"], 8.4, places=4)

        # No tokens -> has_estimate is False
        self.assertFalse(impact_factors.estimate_impact({}, table)["has_estimate"])

    def test_diff_precision_detects_small_changes(self):
        base = impact_factors.default_factor_table()
        tweaked = copy.deepcopy(base)
        tweaked["energy_wh_per_1k_tokens"]["low"] = 0.304
        diffs = impact_factors.diff_factor_tables(base, tweaked)
        self.assertTrue(diffs)
        self.assertTrue(any("energy" in d and "0.304" in d for d in diffs))

    def test_apply_noop_rollback_preserved_on_failure_and_reset(self):
        base = impact_factors.default_factor_table()
        # No-op identical apply writes nothing.
        impact_factors.apply_factors(base, config_dir=self.cfg_dir)
        self.assertFalse(os.path.exists(os.path.join(self.cfg_dir, impact_factors.FACTORS_FILE)))

        # Apply custom v1
        cand1 = self._valid_candidate(version="2026.12-v1")
        impact_factors.apply_factors(cand1, config_dir=self.cfg_dir)
        active_path = os.path.join(self.cfg_dir, impact_factors.FACTORS_FILE)
        self.assertEqual(stat.S_IMODE(os.lstat(active_path).st_mode), 0o600)
        snap1 = impact_factors.read_factors(config_dir=self.cfg_dir)
        self.assertTrue(snap1["is_custom"])
        self.assertTrue(snap1["can_rollback"])
        self.assertEqual(snap1["table"]["version"], "2026.12-v1")

        # Simulated failure before active write preserves existing prev backup & active table.
        cand2 = self._valid_candidate(version="2026.12-v2")
        def _boom():
            raise OSError("disk full")
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.apply_factors(cand2, config_dir=self.cfg_dir, _before_active_write=_boom)
        snap_after_fail = impact_factors.read_factors(config_dir=self.cfg_dir)
        self.assertEqual(snap_after_fail["table"]["version"], "2026.12-v1")
        self.assertTrue(snap_after_fail["can_rollback"])

        # Apply v2 cleanly, then rollback to v1.
        impact_factors.apply_factors(cand2, config_dir=self.cfg_dir)
        restored = impact_factors.rollback_factors(config_dir=self.cfg_dir)
        self.assertEqual(restored["version"], "2026.12-v1")

        # Reset returns defaults and backs up custom table.
        default_tbl = impact_factors.reset_factors(config_dir=self.cfg_dir)
        self.assertEqual(default_tbl["version"], "2026.12-default")
        snap_reset = impact_factors.read_factors(config_dir=self.cfg_dir)
        self.assertFalse(snap_reset["is_custom"])
        self.assertTrue(snap_reset["can_rollback"])

    def test_symlink_active_file_falls_back_safely(self):
        target = os.path.join(self.tmp.name, "target.json")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(self._valid_candidate()))
        active_path = os.path.join(self.cfg_dir, impact_factors.FACTORS_FILE)
        os.symlink(target, active_path)
        snap = impact_factors.read_factors(config_dir=self.cfg_dir)
        self.assertFalse(snap["is_custom"])
        self.assertEqual(snap["table"]["version"], "2026.12-default")
        self.assertTrue(snap["problem"])

    def test_malformed_ipv6_url_raises_impact_error_and_falls_back_safely(self):
        bad_src = [{"name": "Broken", "url": "https://[not-valid-ipv6/a", "published_date": "2026-01", "scope_note": "ok"}]
        bad_table = self._valid_candidate(sources=bad_src)
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(json.dumps(bad_table))

        active_path = os.path.join(self.cfg_dir, impact_factors.FACTORS_FILE)
        with open(active_path, "w", encoding="utf-8") as fh:
            json.dump(bad_table, fh)
        os.chmod(active_path, 0o600)
        snap = impact_factors.read_factors(config_dir=self.cfg_dir)
        self.assertFalse(snap["is_custom"])
        self.assertEqual(snap["table"]["version"], "2026.12-default")
        self.assertTrue(snap["problem"])

    def test_apply_restores_original_prev_on_active_write_failure(self):
        cand1 = self._valid_candidate(version="2026.12-v1")
        cand2 = self._valid_candidate(version="2026.12-v2")
        impact_factors.apply_factors(cand1, config_dir=self.cfg_dir)
        # First apply backed up built-in default into prev_path.
        prev_before = impact_factors._read_safe_table_file(
            os.path.join(self.cfg_dir, impact_factors.PREV_FILE), os.getuid()
        )
        self.assertEqual(prev_before["version"], "2026.12-default")

        def _boom():
            raise OSError("active write failed")

        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.apply_factors(cand2, config_dir=self.cfg_dir, _before_active_write=_boom)

        # Active stays v1 AND prev is restored to default (not clobbered with v1!).
        snap = impact_factors.read_factors(config_dir=self.cfg_dir)
        self.assertEqual(snap["table"]["version"], "2026.12-v1")
        prev_after = impact_factors._read_safe_table_file(
            os.path.join(self.cfg_dir, impact_factors.PREV_FILE), os.getuid()
        )
        self.assertEqual(prev_after["version"], "2026.12-default")

        # Failure at backup-write boundary leaves both active and prev untouched.
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.apply_factors(cand2, config_dir=self.cfg_dir, _before_prev_write=_boom)
        snap2 = impact_factors.read_factors(config_dir=self.cfg_dir)
        self.assertEqual(snap2["table"]["version"], "2026.12-v1")
        prev_after2 = impact_factors._read_safe_table_file(
            os.path.join(self.cfg_dir, impact_factors.PREV_FILE), os.getuid()
        )
        self.assertEqual(prev_after2["version"], "2026.12-default")

    def test_huge_integer_and_deep_nesting_return_impact_error(self):
        huge = self._valid_candidate()
        huge["energy_wh_per_1k_tokens"]["low"] = 10 ** 400
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(json.dumps(huge))

        huge_w = self._valid_candidate()
        huge_w["cache_read_weight"] = 10 ** 400
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(json.dumps(huge_w))

        deep = "[" * 2000 + "]" * 2000
        with self.assertRaises(impact_factors.ImpactFactorError):
            impact_factors.parse_factor_json(deep)

        est = impact_factors.estimate_impact(
            {"works": 1, "works_with_tokens": 1, "input_tokens": 500, "cache_read_tokens": 200},
            impact_factors.default_factor_table(),
        )
        self.assertTrue(est["cache_overlap_uncertain"])
        est_cw = impact_factors.estimate_impact(
            {"works": 1, "works_with_tokens": 1, "input_tokens": 500, "cache_write_tokens": 300},
            impact_factors.default_factor_table(),
        )
        self.assertTrue(est_cw["cache_overlap_uncertain"])


if __name__ == "__main__":
    unittest.main()
