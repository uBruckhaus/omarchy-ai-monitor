"""Unit tests for scripts/analyze.py (read-only Rules/Skills/MCP analyzer)."""

import json
import os
import tempfile
import unittest
from unittest import mock

import scripts.analyze as analyze


class AnalyzeSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        self.xdg = os.path.join(self.home, ".config")
        os.makedirs(self.xdg, exist_ok=True)
        self._path_patch = mock.patch.dict(os.environ, {"PATH": ""}, clear=False)
        self._path_patch.start()

    def tearDown(self):
        self._path_patch.stop()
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

    def test_user_owned_symlink_outside_home_allowed_but_system_paths_refused(self):
        outside = tempfile.NamedTemporaryFile("w", delete=False)
        try:
            outside.write("# External Rule\nUser-owned data drive rule.\n")
            outside.close()
            os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
            os.symlink(outside.name, os.path.join(self.home, ".claude", "CLAUDE.md"))

            if os.path.exists("/etc/hosts"):
                os.makedirs(os.path.join(self.home, ".codex"), exist_ok=True)
                os.symlink("/etc/hosts", os.path.join(self.home, ".codex", "AGENTS.md"))

            res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
            labels = [r["label"] for r in res["rules"]]
            if os.geteuid() > 0:
                self.assertIn("Claude Code", labels)
            else:
                self.assertNotIn("Claude Code", labels)
            self.assertNotIn("Codex", labels)
        finally:
            os.unlink(outside.name)

    def test_parent_dir_symlink_fifo_malformed_url_long_desc_and_same_name_mcps(self):
        # 1. User-owned parent dir symlink outside home (e.g. ~/.claude -> /mnt/Data/...) is followed
        outside_dir = tempfile.mkdtemp()
        try:
            with open(os.path.join(outside_dir, "CLAUDE.md"), "w", encoding="utf-8") as fh:
                fh.write("# External Parent Rule\n")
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
            if os.geteuid() > 0:
                self.assertEqual([r["label"] for r in res["rules"]], ["Claude Code"])
            else:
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


    def test_installed_agents_and_dynamic_addons(self):
        self._write(
            ".agents/skills/shared-skill/SKILL.md",
            "---\nname: shared-skill\ndescription: Shared helper\n---\n# Shared\n",
        )
        os.makedirs(os.path.join(self.home, ".copilot"), exist_ok=True)
        self._write(".config/goose/.goosehints", "# Goose Rules\n")

        addons_root = os.path.join(self.home, ".local", "lib", "maprisma", "addons")
        addon_dir = os.path.join(addons_root, "agent-custom")
        os.makedirs(addon_dir, exist_ok=True)
        os.chmod(addons_root, 0o700)
        os.chmod(addon_dir, 0o700)
        toml_path = os.path.join(addon_dir, "agent.toml")
        with open(toml_path, "w", encoding="utf-8") as fh:
            fh.write(
                'command = "custom-agent"\n'
                'name = "Custom Agent"\n'
                'data = ["~/.custom-agent"]\n\n'
                "[mcp]\n"
                'path = "~/.custom-agent/mcp.json"\n'
                'format = "json"\n'
                'key = "mcpServers"\n'
            )
        os.chmod(toml_path, 0o600)
        self._write(
            ".custom-agent/skills/custom-skill/SKILL.md",
            "---\nname: custom-skill\ndescription: Custom agent skill\n---\n# Custom\n",
        )
        self._write(
            ".custom-agent/mcp.json",
            json.dumps({"mcpServers": {"custom-srv": {"url": "https://mcp.custom.test/sse"}}}),
        )

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        self.assertEqual({s["name"] for s in res["skills"]}, {"shared-skill", "custom-skill"})
        self.assertEqual({m["name"] for m in res["mcps"]}, {"custom-srv"})
        by_name = {a["name"]: a for a in res["assistants"]}
        self.assertIn("Copilot CLI", by_name)
        self.assertEqual(by_name["Copilot CLI"]["skills_count"], 1)
        self.assertIn("Goose", by_name)
        self.assertIn("Custom Agent", by_name)
        self.assertEqual(by_name["Custom Agent"]["skills_count"], 2)
        self.assertEqual(by_name["Custom Agent"]["mcp_count"], 1)

    def test_security_hardening_writable_paths_malformed_json_toml_and_env_redaction(self):
        # 1. Group-writable rule file & non-sticky group-writable external parent dir refused
        gw_rule = self._write(".claude/CLAUDE.md", "# Writable Rule\n")
        os.chmod(gw_rule, 0o664)

        bad_parent = tempfile.mkdtemp()
        try:
            os.chmod(bad_parent, 0o775)
            ext_file = os.path.join(bad_parent, "AGENTS.md")
            with open(ext_file, "w", encoding="utf-8") as fh:
                fh.write("# Bad Parent\n")
            os.chmod(ext_file, 0o600)
            os.makedirs(os.path.join(self.home, ".codex"), exist_ok=True)
            os.symlink(ext_file, os.path.join(self.home, ".codex", "AGENTS.md"))

            # 2. Deeply nested JSON (RecursionError) must not abort scan
            self._write(".claude.json", "[" * 2000 + "]" * 2000)

            # 3. env list with KEY=VALUE, secret-shaped env key, and huge TOML hex int in command/env
            self._write(
                ".pi/agent/mcp.json",
                json.dumps({
                    "mcpServers": {
                        "pi-srv": {
                            "command": "/usr/bin/env",
                            "env": ["MY_TOKEN=super-secret-list-val", "not valid=x"],
                        },
                        "secret-key-srv": {
                            "command": "/usr/bin/env",
                            "env": {
                                "ghp_123456789012345678901234567890123456": "x",
                                "SAFE_KEY": "y",
                            },
                        },
                    }
                }),
            )
            huge_hex = "0x" + ("f" * 5000)
            self._write(
                ".codex/config.toml",
                "[mcp_servers.int-list-srv]\n"
                'command = "/usr/bin/env"\n'
                f'env = [{huge_hex}, "OK_VAR=hidden-val"]\n'
                "[mcp_servers.bad-cmd]\n"
                f"command = [{huge_hex}]\n",
            )

            # 4. TOML add-on with dotted section key a.b & token-shaped add-on label redaction
            addons_root = os.path.join(self.home, ".local", "lib", "maprisma", "addons")
            addon_dir = os.path.join(addons_root, "agent-dotted")
            os.makedirs(addon_dir, exist_ok=True)
            os.chmod(addons_root, 0o700)
            os.chmod(addon_dir, 0o700)
            toml_path = os.path.join(addon_dir, "agent.toml")
            with open(toml_path, "w", encoding="utf-8") as fh:
                fh.write(
                    'command = "dotted"\n'
                    'name = "Dotted ghp_123456789012345678901234567890123456"\n'
                    'data = ["~/.dotted"]\n\n'
                    "[mcp]\n"
                    'path = "~/.dotted/config.toml"\n'
                    'format = "toml"\n'
                    'key = "a.b"\n'
                )
            os.chmod(toml_path, 0o600)
            self._write(".dotted/config.toml", '[a.b.dotted-mcp]\ncommand = "/usr/bin/env"\n')

            res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
            dumped = json.dumps(res)
            self.assertEqual(res["rules"], [])
            self.assertNotIn("super-secret-list-val", dumped)
            self.assertNotIn("ghp_1234567890", dumped)
            self.assertNotIn("hidden-val", dumped)

            by_name = {m["name"]: m for m in res["mcps"]}
            self.assertEqual(by_name["pi-srv"]["env_keys"], ["MY_TOKEN"])
            self.assertEqual(by_name["secret-key-srv"]["env_keys"], ["SAFE_KEY"])
            self.assertEqual(by_name["int-list-srv"]["env_keys"], ["OK_VAR"])
            self.assertEqual(by_name["bad-cmd"]["command"], "")
            self.assertIn("dotted-mcp", by_name)

            # 5. Root UID (0) must refuse external symlinks
            os.chmod(bad_parent, 0o700)
            with mock.patch.object(analyze, "_euid", return_value=0):
                res_root = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
                self.assertEqual(res_root["rules"], [])
        finally:
            os.unlink(os.path.join(bad_parent, "AGENTS.md"))
            os.rmdir(bad_parent)

    def test_shared_rule_merges_agents_and_uses_opaque_id(self):
        rule_path = self._write(".codex/AGENTS.md", "# Shared Rules\nLine 2.\n")
        os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
        os.symlink(rule_path, os.path.join(self.home, ".claude", "CLAUDE.md"))

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        self.assertEqual(len(res["rules"]), 1)
        rule = res["rules"][0]
        self.assertEqual(set(rule["agents"]), {"Claude Code", "Codex"})
        self.assertNotIn(self.home, rule["id"])
        self.assertRegex(rule["id"], r"^[0-9a-f]{16}$")

    def test_writable_symlink_source_dir_and_xdg_etc_denylist(self):
        clean_ext_dir = tempfile.mkdtemp()
        try:
            os.chmod(clean_ext_dir, 0o700)
            clean_target = os.path.join(clean_ext_dir, "private.md")
            with open(clean_target, "w", encoding="utf-8") as fh:
                fh.write("# Private Drive Note\n")
            os.chmod(clean_target, 0o600)

            writable_claude = os.path.join(self.home, ".claude")
            os.makedirs(writable_claude, exist_ok=True)
            os.chmod(writable_claude, 0o775)
            os.symlink(clean_target, os.path.join(writable_claude, "CLAUDE.md"))

            res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
            self.assertEqual(res["rules"], [])
            self.assertNotIn("Private Drive Note", json.dumps(res))

            if os.path.exists("/etc/hosts"):
                os.makedirs(os.path.join(self.home, ".codex"), exist_ok=True)
                os.symlink("/etc/hosts", os.path.join(self.home, ".codex", "AGENTS.md"))
            res_etc = analyze.analyze_setup(home=self.home, xdg_config="/etc")
            self.assertEqual(res_etc["rules"], [])
        finally:
            os.unlink(os.path.join(clean_ext_dir, "private.md"))
            os.rmdir(clean_ext_dir)

    def test_skills_extras_relative_links_frontmatter_linear_headings_and_cap(self):
        # 1. Symlinked scripts -> /etc must not appear in extras
        self._write(".agents/skills/clean-skill/SKILL.md", "---\nname: clean-skill\ndescription: Clean\n---\n# Clean\n")
        if os.path.isdir("/etc"):
            os.symlink("/etc", os.path.join(self.home, ".agents/skills/clean-skill/scripts"))

        # 2. Relative SKILL.md symlink crossing '..' above skill dir is refused
        self._write(".agents/skills/shared.md", "---\nname: escaped\ndescription: nope\n---\n")
        os.makedirs(os.path.join(self.home, ".agents/skills/rel-escape"), exist_ok=True)
        os.symlink("../shared.md", os.path.join(self.home, ".agents/skills/rel-escape/SKILL.md"))

        # 3. Relative skill dir symlink (../../.agents/skills/rel-shared) and alias/../hop
        self._write(
            ".agents/skills/rel-shared/SKILL.md",
            "---   \nname: rel-shared\ndescription: |\n  Line 1.\n  ---\n  Line 2.\n---\t \n# Body\n",
        )
        os.makedirs(os.path.join(self.home, ".claude/skills"), exist_ok=True)
        os.symlink("../../.agents/skills/rel-shared", os.path.join(self.home, ".claude/skills/rel-shared"))

        self._write(".agents/skills/real-target/SKILL.md", "---\nname: real-target\ndescription: Real\n---\n# Real\n")
        os.makedirs(os.path.join(self.home, ".agents/skills/sub"), exist_ok=True)
        os.symlink(os.path.join(self.home, ".agents/skills/sub"), os.path.join(self.home, ".claude/skills/alias"))
        os.symlink("alias/../real-target", os.path.join(self.home, ".claude/skills/hop-link"))

        # 4. Unterminated frontmatter & long-space heading parse in linear time
        self._write(".agents/skills/unterminated/SKILL.md", "---\n" + ("\n" * 60000) + "# After\n")
        self._write(".claude/CLAUDE.md", "# Title" + (" " * 40000) + "End\n")

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        skills_by_name = {s["name"]: s for s in res["skills"]}
        self.assertEqual(skills_by_name["clean-skill"]["extras"], [])
        self.assertNotIn("escaped", skills_by_name)
        self.assertEqual(set(skills_by_name["rel-shared"]["agents"]), {"Shared", "Claude Code"})
        self.assertIn("Line 2.", skills_by_name["rel-shared"]["description"])
        self.assertEqual(set(skills_by_name["real-target"]["agents"]), {"Shared", "Claude Code"})
        self.assertIn("unterminated", skills_by_name)
        self.assertTrue(res["rules"][0]["headings"][0].startswith("Title"))

        # 5. enforce_result_cap preserves partial analysis with truncated=True
        import scripts.monitor as monitor_mod
        big = {
            "v": 1, "type": "result", "id": 1, "cmd": "analyze", "ok": True,
            "analysis": {
                "rules": [], "mcps": [], "assistants": [], "tips": [],
                "skills": [{"id": f"s{i}", "name": f"skill-{i}", "headings": ["H" * 80] * 10} for i in range(60)],
                "totals": {"rules": 0, "skills": 60, "mcps": 0},
            },
        }
        capped = monitor_mod.enforce_result_cap(big, max_bytes=4096)
        self.assertTrue(capped["ok"])
        self.assertTrue(capped["truncated"])
        self.assertTrue(capped["analysis"]["truncated"])

    def test_rejected_anchors_dotdot_and_untrusted_home_isolation(self):
        # 1. HOME/XDG with '..' rejected; OpenCode under ~/.config is not read when XDG is rejected
        self._write(".config/opencode/opencode.json", json.dumps({"mcp": {"oc-srv": {"command": "/usr/bin/env"}}}))
        bad_xdg = os.path.join(self.xdg, "sub", "..")
        res_bad_xdg = analyze.analyze_setup(home=self.home, xdg_config=bad_xdg)
        self.assertNotIn("oc-srv", [m["name"] for m in res_bad_xdg["mcps"]])

        # 2. Rejected XDG still preserves valid HOME-based add-on discovery
        addons_root = os.path.join(self.home, ".local", "lib", "maprisma", "addons")
        addon_dir = os.path.join(addons_root, "agent-homeref")
        os.makedirs(addon_dir, exist_ok=True)
        os.chmod(addons_root, 0o700)
        os.chmod(addon_dir, 0o700)
        toml_path = os.path.join(addon_dir, "agent.toml")
        with open(toml_path, "w", encoding="utf-8") as fh:
            fh.write(
                'command = "homeref"\nname = "HomeRef"\ndata = ["~/.homeref"]\n\n'
                '[mcp]\npath = "~/.homeref/mcp.json"\n'
            )
        os.chmod(toml_path, 0o600)
        self._write(".homeref/mcp.json", json.dumps({"mcpServers": {"home-srv": {"command": "/usr/bin/env"}}}))
        with mock.patch.dict(os.environ, {"HOME": self.home, "XDG_CONFIG_HOME": bad_xdg}, clear=False):
            res_env = analyze.analyze_setup()
        self.assertIn("home-srv", [m["name"] for m in res_env["mcps"]])
        self.assertIn("HomeRef", [a["name"] for a in res_env["assistants"]])

        # 3. Untrusted HOME skips local add-ons even when XDG is trusted
        gw_parent = tempfile.mkdtemp()
        good_xdg = tempfile.mkdtemp()
        try:
            os.chmod(gw_parent, 0o775)
            os.chmod(good_xdg, 0o700)
            bad_home = os.path.join(gw_parent, "h")
            bad_addons = os.path.join(bad_home, ".local", "lib", "maprisma", "addons", "agent-untrusted")
            os.makedirs(bad_addons, exist_ok=True)
            for rel in ("", ".local", ".local/lib", ".local/lib/maprisma", ".local/lib/maprisma/addons", ".local/lib/maprisma/addons/agent-untrusted"):
                os.chmod(os.path.join(bad_home, rel) if rel else bad_home, 0o700)
            tpath = os.path.join(bad_addons, "agent.toml")
            with open(tpath, "w", encoding="utf-8") as fh:
                fh.write('command = "u"\nname = "Untrusted"\ndata = ["~/.config/u"]\n\n[mcp]\npath = "~/.config/u/mcp.json"\n')
            os.chmod(tpath, 0o600)
            os.makedirs(os.path.join(good_xdg, "u"), exist_ok=True)
            with open(os.path.join(good_xdg, "u", "mcp.json"), "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"mcpServers": {"leaked": {"command": "/usr/bin/env"}}}))
            res_u = analyze.analyze_setup(home=bad_home, xdg_config=good_xdg)
            self.assertEqual(res_u["mcps"], [])
        finally:
            import shutil as _shutil
            _shutil.rmtree(gw_parent, ignore_errors=True)
            _shutil.rmtree(good_xdg, ignore_errors=True)

    def test_v0317_pem_redaction_linear_bad_addon_isolated_and_entry_cap(self):
        # 1. Incomplete PEM-like header with many PRIVATE KEY fragments finishes linearly
        import scripts.store as store_mod
        hostile = "-----BEGIN " + ("PRIVATE KEY " * 200) + "UNFINISHED"
        self.assertIsInstance(store_mod.redact_secrets(hostile), str)

        # 2. One malformed add-on (huge hex int in mcp.format) must NOT drop a valid sibling add-on
        addons_root = os.path.join(self.home, ".local", "lib", "maprisma", "addons")
        bad_dir = os.path.join(addons_root, "agent-badfmt")
        good_dir = os.path.join(addons_root, "agent-goodfmt")
        os.makedirs(bad_dir, exist_ok=True)
        os.makedirs(good_dir, exist_ok=True)
        os.chmod(addons_root, 0o700)
        os.chmod(bad_dir, 0o700)
        os.chmod(good_dir, 0o700)
        huge_hex = "0x" + ("f" * 5000)
        bad_toml = os.path.join(bad_dir, "agent.toml")
        with open(bad_toml, "w", encoding="utf-8") as fh:
            fh.write(f'command = "bad"\nname = "Bad"\n\n[mcp]\npath = "~/.bad/mcp.json"\nformat = {huge_hex}\n')
        os.chmod(bad_toml, 0o600)
        good_toml = os.path.join(good_dir, "agent.toml")
        with open(good_toml, "w", encoding="utf-8") as fh:
            fh.write('command = "good"\nname = "Good Addon"\ndata = ["~/.good"]\n\n[mcp]\npath = "~/.good/mcp.json"\n')
        os.chmod(good_toml, 0o600)
        self._write(".good/mcp.json", json.dumps({"mcpServers": {"good-srv": {"command": "/usr/bin/env"}}}))

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        self.assertIn("good-srv", [m["name"] for m in res["mcps"]])

        # 3. enforce_result_cap drops entries when heading trimming alone is insufficient
        import scripts.monitor as monitor_mod
        big = {
            "v": 1, "type": "result", "id": 1, "cmd": "analyze", "ok": True,
            "analysis": {
                "rules": [], "mcps": [], "assistants": [], "tips": [],
                "skills": [{"id": f"s{i}", "name": f"skill-{i}", "description": "D" * 200, "headings": []} for i in range(60)],
                "totals": {"rules": 0, "skills": 60, "mcps": 0},
            },
        }
        capped = monitor_mod.enforce_result_cap(big, max_bytes=2048)
        self.assertTrue(capped["ok"])
        self.assertTrue(capped["analysis"]["truncated"])
        self.assertLess(len(capped["analysis"]["skills"]), 60)
        self.assertGreater(len(capped["analysis"]["skills"]), 0)

    def test_v0319_long_custom_pem_label_and_mcp_scan_truncation(self):
        # 1. Long custom PEM label (>32 chars before PRIVATE KEY) is still redacted linearly
        import scripts.store as store_mod
        pem = (
            "-----BEGIN CLIENT AUTHENTICATION SIGNING RSA PRIVATE KEY-----\n"
            "MIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgwggSkAgEAAoIBAQC\n"
            "-----END CLIENT AUTHENTICATION SIGNING RSA PRIVATE KEY-----"
        )
        redacted = store_mod.redact_secrets(pem)
        self.assertEqual(redacted, "[REDACTED]")
        self.assertNotIn("MIIEvgIBADAN", redacted)

        # 2. >60 MCP entries caps at 60 and sets analysis['truncated'] = True
        servers = {f"srv-{i:03d}": {"url": f"https://mcp{i}.example.test/sse"} for i in range(65)}
        self._write(".claude.json", json.dumps({"mcpServers": servers}))
        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        self.assertEqual(len(res["mcps"]), analyze.MAX_MCPS)
        self.assertTrue(res["truncated"])

    def test_v0320_pem_rfind_dash_resume_and_unicode_ws_redaction(self):
        import scripts.store as store_mod
        # 1. Multiple 'PRIVATE KEY' in label (last occurrence valid) + adjacent dash run
        pem1 = "-----BEGIN PRIVATE KEY 2 PRIVATE KEY-----\nSECRET_BODY\n-----END PRIVATE KEY 2 PRIVATE KEY-----"
        self.assertEqual(store_mod.redact_secrets(pem1), "[REDACTED]")
        pem2 = "-----BEGIN FOO-----BEGIN RSA PRIVATE KEY-----\nSECRET_BODY\n-----END RSA PRIVATE KEY-----"
        self.assertNotIn("SECRET_BODY", store_mod.redact_secrets(pem2))
        # 2. Long run of non-breaking spaces after 'secret' with no token finishes in linear time
        hostile_ws = "secret" + ("\u00a0" * 5000) + "!"
        self.assertEqual(store_mod.redact_secrets(hostile_ws), hostile_ws)
        # 3. Repeated dotless underscore-separated eyJ fragments finish linearly,
        #    while _<JWT>_ IS still redacted.
        hostile_jwt = "_".join(["eyJabcdefghij"] * 400)
        self.assertEqual(store_mod.redact_secrets(hostile_jwt), hostile_jwt)
        wrapped_jwt = "_eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c_"
        self.assertEqual(store_mod.redact_secrets(wrapped_jwt), "_[REDACTED]")
        # 4. NUL byte inside ~user/path MCP command must not crash scan; sibling entry still appears
        self._write(
            ".claude.json",
            json.dumps({
                "mcpServers": {
                    "nul-cmd": {"command": "~root\x00/bin/x"},
                    "ok-cmd": {"command": "/usr/bin/env"},
                }
            }),
        )
        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertIn("ok-cmd", by_name)
        self.assertFalse(by_name["nul-cmd"]["command_found"])

    def test_v0326_dot_config_normalization_opaque_addon_id_and_cursor_collision(self):
        addons_root = os.path.join(self.home, ".local", "lib", "maprisma", "addons")
        # 1. Add-on with token-shaped ID + ~/./.config MCP path + HOME data dir
        tok_id = "ghp_123456789012345678901234567890123456"
        tok_dir = os.path.join(addons_root, "agent-" + tok_id)
        os.makedirs(tok_dir, exist_ok=True)
        os.chmod(addons_root, 0o700)
        os.chmod(tok_dir, 0o700)
        t1 = os.path.join(tok_dir, "agent.toml")
        with open(t1, "w", encoding="utf-8") as fh:
            fh.write(
                f'command = "tok"\nname = "TokAddon"\ndata = ["~/.tokdata"]\n\n'
                '[mcp]\npath = "~/./.config/tok/mcp.json"\n'
            )
        os.chmod(t1, 0o600)
        self._write(".tokdata/AGENTS.md", "# Tok Home Rule\n")
        self._write(".config/tok/mcp.json", json.dumps({"mcpServers": {"tok-xdg": {"command": "/usr/bin/env"}}}))

        # 2. Built-in Cursor + separate agent-cursor add-on stay distinct
        cur_dir = os.path.join(addons_root, "agent-cursor")
        os.makedirs(cur_dir, exist_ok=True)
        os.chmod(cur_dir, 0o700)
        t2 = os.path.join(cur_dir, "agent.toml")
        with open(t2, "w", encoding="utf-8") as fh:
            fh.write('command = "cur"\nname = "Cursor Addon"\ndata = ["~/.cur-addon"]\n\n[mcp]\npath = "~/.cur-addon/mcp.json"\n')
        os.chmod(t2, 0o600)
        self._write(".cursor/mcp.json", json.dumps({"mcpServers": {"builtin-cur": {"command": "/usr/bin/env"}}}))
        self._write(".cur-addon/mcp.json", json.dumps({"mcpServers": {"addon-cur": {"command": "/usr/bin/env"}}}))

        bad_xdg = os.path.join(self.xdg, "sub", "..")
        res = analyze.analyze_setup(home=self.home, xdg_config=bad_xdg)
        dumped = json.dumps(res)
        self.assertNotIn(tok_id, dumped)
        self.assertNotIn("tok-xdg", dumped)
        self.assertIn("TokAddon", [r["label"] for r in res["rules"]])
        names = [a["name"] for a in res["assistants"]]
        self.assertIn("Cursor", names)
        self.assertIn("Cursor Addon", names)

        # 3. Execute-only (0711) ancestor directory above HOME still allows Analyze traversal via O_PATH
        exec_only = tempfile.mkdtemp()
        try:
            sub_home = os.path.join(exec_only, "u")
            os.makedirs(os.path.join(sub_home, ".claude"), exist_ok=True)
            with open(os.path.join(sub_home, ".claude", "CLAUDE.md"), "w", encoding="utf-8") as fh:
                fh.write("# Under 0711 Ancestor\n")
            os.chmod(exec_only, 0o711)
            res_0711 = analyze.analyze_setup(home=sub_home, xdg_config=os.path.join(sub_home, ".config"))
            self.assertEqual([r["label"] for r in res_0711["rules"]], ["Claude Code"])
        finally:
            os.chmod(exec_only, 0o700)
            import shutil as _shutil
            _shutil.rmtree(exec_only, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
