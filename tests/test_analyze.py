"""Unit tests for scripts/analyze.py (read-only Rules/Skills/MCP analyzer)."""

import json
import os
import tempfile
import unittest

import scripts.analyze as analyze


class AnalyzeSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        self.xdg = os.path.join(self.home, ".config")
        os.makedirs(self.xdg, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, rel_path: str, content: str) -> str:
        full = os.path.join(self.home, rel_path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)
        return full

    def test_empty_home_returns_clean_empty_structure(self):
        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        self.assertEqual(res["rules"], [])
        self.assertEqual(res["skills"], [])
        self.assertEqual(res["mcps"], [])
        self.assertEqual(res["assistants"], [])
        self.assertEqual(res["tips"], [])
        self.assertEqual(res["totals"]["skills"], 0)

    def test_scans_rules_skills_and_mcps_with_redaction_and_no_secret_env_values(self):
        # 1. Global rule file with secret and > 200 lines
        rule_lines = ["# My Rules", "## Secret check", "token = ghp_123456789012345678901234567890123456"]
        rule_lines.extend(f"Line {i}" for i in range(210))
        self._write(".claude/CLAUDE.md", "\n".join(rule_lines))

        # 2. Shared skill symlinked into Claude skills (should deduplicate!)
        skill_path = self._write(
            ".agents/skills/my-skill/SKILL.md",
            "---\nname: my-skill\ndescription: Helps write clean emails and summaries.\n---\n"
            "# Email Guide\n\n## Tone\nKeep it friendly.\n",
        )
        os.makedirs(os.path.join(self.home, ".agents/skills/my-skill/scripts"), exist_ok=True)
        os.makedirs(os.path.join(self.home, ".claude/skills"), exist_ok=True)
        os.symlink(
            os.path.dirname(skill_path),
            os.path.join(self.home, ".claude/skills/my-skill"),
        )

        # 3. MCP configs (local missing binary + remote URL with secret query & env secrets)
        self._write(
            ".claude.json",
            json.dumps({
                "mcpServers": {
                    "local-broken": {
                        "command": "/nonexistent/mcp-bin-xyz",
                        "env": {"SECRET_API_KEY": "sk-super-secret-value-12345"},
                    },
                    "remote-docs": {
                        "url": "https://user:pass@mcp.example.com:8443/sse?token=secret123",
                        "headers": {"Authorization": "Bearer topsecret"},
                    },
                }
            }),
        )

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        # Rules
        self.assertEqual(len(res["rules"]), 1)
        self.assertEqual(res["rules"][0]["lines"], 213)
        self.assertIn("My Rules", res["rules"][0]["headings"])
        self.assertNotIn("ghp_12345", json.dumps(res))

        # Skills deduplicated across Shared + Claude Code
        self.assertEqual(len(res["skills"]), 1)
        sk = res["skills"][0]
        self.assertEqual(sk["name"], "my-skill")
        self.assertEqual(sk["agents"], ["Shared", "Claude Code"])
        self.assertEqual(sk["extras"], ["scripts"])
        self.assertIn("Email Guide", sk["headings"])
        self.assertGreater(sk["always_tokens"], 0)
        self.assertGreater(sk["ondemand_tokens"], 0)

        # MCPs: env key names only, never secret values or URL credentials/queries
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertIn("local-broken", by_name)
        self.assertFalse(by_name["local-broken"]["command_found"])
        self.assertEqual(by_name["local-broken"]["env_keys"], ["SECRET_API_KEY"])
        self.assertNotIn("sk-super-secret", json.dumps(res))

        self.assertIn("remote-docs", by_name)
        self.assertEqual(by_name["remote-docs"]["transport"], "remote")
        self.assertEqual(by_name["remote-docs"]["remote_host"], "https://mcp.example.com:8443")
        self.assertNotIn("secret123", json.dumps(res))
        self.assertNotIn("topsecret", json.dumps(res))
        self.assertNotIn("user:pass", json.dumps(res))

        # Tips generated for missing MCP and large rules
        tip_codes = {t["code"] for t in res["tips"]}
        self.assertIn("missing_mcp", tip_codes)
        self.assertIn("large_rules", tip_codes)

    def test_symlink_escaping_home_is_ignored(self):
        outside = tempfile.NamedTemporaryFile("w", delete=False)
        try:
            outside.write("---\nname: evil\ndescription: secret outside home\n---\n# Outside\n")
            outside.close()
            os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
            os.symlink(outside.name, os.path.join(self.home, ".claude", "CLAUDE.md"))
            res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
            self.assertEqual(res["rules"], [])
        finally:
            os.unlink(outside.name)

    def test_parent_dir_symlink_escape_fifo_malformed_url_long_desc_and_same_name_mcps(self):
        # 1. Parent dir symlink escaping home must be ignored
        outside_dir = tempfile.mkdtemp()
        try:
            with open(os.path.join(outside_dir, "CLAUDE.md"), "w", encoding="utf-8") as fh:
                fh.write("# Secret Outside\n")
            os.symlink(outside_dir, os.path.join(self.home, ".claude"))

            # 2. FIFO (named pipe) must not block the scanner
            os.makedirs(os.path.join(self.home, ".gemini"), exist_ok=True)
            fifo_path = os.path.join(self.home, ".gemini", "GEMINI.md")
            os.mkfifo(fifo_path)

            # 3. Long skill description (> 140 tokens = > ~520 chars) triggers long_skill_desc
            long_desc = "Detailed guidance for every single workflow step. " * 15
            self._write(
                ".agents/skills/verbose-skill/SKILL.md",
                f"---\nname: verbose-skill\ndescription: {long_desc}\n---\n# Body\n",
            )

            # 4. Malformed URL port must not crash scan; same-name distinct MCPs must stay separate
            self._write(
                ".gemini/settings.json",
                json.dumps({
                    "mcpServers": {
                        "docs": {"url": "https://example.com:notaport/sse"},
                    }
                }),
            )
            self._write(
                ".pi/agent/mcp.json",
                json.dumps({
                    "mcpServers": {
                        "docs": {"command": "/nonexistent/docs-bin"},
                    }
                }),
            )

            res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
            self.assertEqual(res["rules"], [])
            self.assertEqual(len(res["skills"]), 1)
            self.assertGreater(res["skills"][0]["always_tokens"], 140)
            tip_codes = {t["code"] for t in res["tips"]}
            self.assertIn("long_skill_desc", tip_codes)
            # Both "docs" entries preserved separately with distinct transports
            docs_entries = [m for m in res["mcps"] if m["name"] == "docs"]
            self.assertEqual(len(docs_entries), 2)
            self.assertEqual({m["transport"] for m in docs_entries}, {"remote", "local"})
        finally:
            os.unlink(os.path.join(outside_dir, "CLAUDE.md"))
            os.rmdir(outside_dir)


if __name__ == "__main__":
    unittest.main()
