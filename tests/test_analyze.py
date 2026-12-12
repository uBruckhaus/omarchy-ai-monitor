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

    def test_installed_agents_goose_yaml_and_dynamic_addons(self):
        self._write(
            ".agents/skills/shared-skill/SKILL.md",
            "---\nname: shared-skill\ndescription: Shared helper\n---\n# Shared\n",
        )
        os.makedirs(os.path.join(self.home, ".copilot"), exist_ok=True)
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            "  developer:\n"
            "    enabled: true\n"
            "    type: builtin\n"
            "  goose-mcp:\n"
            "    enabled: true\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n"
            "    envs:\n"
            "      GOOSE_TOKEN: secret-never-leak\n",
        )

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
        self.assertNotIn("secret-never-leak", json.dumps(res))
        self.assertEqual({s["name"] for s in res["skills"]}, {"shared-skill", "custom-skill"})
        self.assertEqual({m["name"] for m in res["mcps"]}, {"goose-mcp", "custom-srv"})
        by_name = {a["name"]: a for a in res["assistants"]}
        self.assertIn("Copilot CLI", by_name)
        self.assertEqual(by_name["Copilot CLI"]["skills_count"], 1)
        self.assertIn("Goose", by_name)
        self.assertIn("Custom Agent", by_name)
        self.assertEqual(by_name["Custom Agent"]["skills_count"], 2)
        self.assertEqual(by_name["Custom Agent"]["mcp_count"], 1)

    def test_security_hardening_writable_paths_malformed_configs_env_values_and_toml_dotted_key(self):
        # 1. Group-writable rule file is refused; non-sticky group-writable external parent dir is refused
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
            deep = "[" * 2000 + "]" * 2000
            self._write(".claude.json", deep)

            # 3. Empty quoted YAML key + multiline env secret + nested command must not crash or leak
            self._write(
                ".config/goose/config.yaml",
                "extensions:\n"
                '  "":\n'
                "    type: stdio\n"
                "    cmd: /usr/bin/env\n"
                "  safe-goose:\n"
                "    type: stdio\n"
                "    cmd: /usr/bin/env\n"
                "    nested:\n"
                "      command: /evil/nested-cmd\n"
                "    envs:\n"
                "      API_KEY: |\n"
                "        leaked_line: secret-multiline-value\n"
                "      GOOD_VAR: secret-inline-value\n",
            )

            # 4. env list with KEY=VALUE must only expose KEY
            self._write(
                ".pi/agent/mcp.json",
                json.dumps({
                    "mcpServers": {
                        "pi-srv": {
                            "command": "/usr/bin/env",
                            "env": ["MY_TOKEN=super-secret-list-val", "not valid=x"],
                        }
                    }
                }),
            )

            # 5. TOML add-on with dotted section key a.b
            addons_root = os.path.join(self.home, ".local", "lib", "maprisma", "addons")
            addon_dir = os.path.join(addons_root, "agent-dotted")
            os.makedirs(addon_dir, exist_ok=True)
            os.chmod(addons_root, 0o700)
            os.chmod(addon_dir, 0o700)
            toml_path = os.path.join(addon_dir, "agent.toml")
            with open(toml_path, "w", encoding="utf-8") as fh:
                fh.write(
                    'command = "dotted"\n'
                    'name = "Dotted Agent"\n'
                    'data = ["~/.dotted"]\n\n'
                    "[mcp]\n"
                    'path = "~/.dotted/config.toml"\n'
                    'format = "toml"\n'
                    'key = "a.b"\n'
                )
            os.chmod(toml_path, 0o600)
            self._write(
                ".dotted/config.toml",
                '[a.b.dotted-mcp]\ncommand = "/usr/bin/env"\n',
            )

            res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
            dumped = json.dumps(res)
            self.assertEqual(res["rules"], [])
            self.assertNotIn("secret-multiline-value", dumped)
            self.assertNotIn("secret-inline-value", dumped)
            self.assertNotIn("super-secret-list-val", dumped)
            self.assertNotIn("/evil/nested-cmd", dumped)

            by_name = {m["name"]: m for m in res["mcps"]}
            self.assertIn("safe-goose", by_name)
            self.assertEqual(by_name["safe-goose"]["command"], "/usr/bin/env")
            self.assertEqual(by_name["safe-goose"]["env_keys"], ["API_KEY", "GOOD_VAR"])
            self.assertIn("pi-srv", by_name)
            self.assertEqual(by_name["pi-srv"]["env_keys"], ["MY_TOKEN"])
            self.assertIn("dotted-mcp", by_name)

            # 6. Root UID (0) must refuse external symlinks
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

    def test_writable_symlink_source_dir_u2028_yaml_and_secret_env_keys(self):
        # 1. Symlink placed inside a group-writable ~/.claude dir must NOT be followed
        #    even if its external target is cleanly 0600 inside a 0700 dir.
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

            # 2. YAML env value containing U+2028 line separator must NOT break out into a field
            self._write(
                ".config/goose/config.yaml",
                "extensions:\n"
                "  u2028-srv:\n"
                "    type: stdio\n"
                "    cmd: /usr/bin/env\n"
                "    envs:\n"
                '      SECRET_ENV: "before\u2028    command: /evil/u2028-secret"\n',
            )

            # 3. Secret-shaped env key (ghp_...) must be dropped; huge int in env list must not crash
            self._write(
                ".pi/agent/mcp.json",
                json.dumps({
                    "mcpServers": {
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
                '[mcp_servers.int-list-srv]\n'
                'command = "/usr/bin/env"\n'
                f'env = [{huge_hex}, "OK_VAR=hidden-val"]\n',
            )

            res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
            dumped = json.dumps(res)
            self.assertEqual(res["rules"], [])
            self.assertNotIn("Private Drive Note", dumped)
            self.assertNotIn("u2028-secret", dumped)
            self.assertNotIn("ghp_1234567890", dumped)
            self.assertNotIn("hidden-val", dumped)

            by_name = {m["name"]: m for m in res["mcps"]}
            self.assertEqual(by_name["u2028-srv"]["command"], "/usr/bin/env")
            self.assertEqual(by_name["secret-key-srv"]["env_keys"], ["SAFE_KEY"])
            self.assertEqual(by_name["int-list-srv"]["env_keys"], ["OK_VAR"])
        finally:
            os.unlink(os.path.join(clean_ext_dir, "private.md"))
            os.rmdir(clean_ext_dir)

    def test_xdg_etc_denylist_yaml_comments_nbsp_and_addon_label_redaction(self):
        # 1. XDG_CONFIG_HOME=/etc must still refuse /etc files via denylist
        if os.path.exists("/etc/hosts"):
            os.makedirs(os.path.join(self.home, ".codex"), exist_ok=True)
            os.symlink("/etc/hosts", os.path.join(self.home, ".codex", "AGENTS.md"))
        res_etc = analyze.analyze_setup(home=self.home, xdg_config="/etc")
        self.assertEqual(res_etc["rules"], [])

        # 2. YAML inline comments + NBSP indentation must not leak scalar text or keep disabled servers
        self._write(
            ".config/goose/config.yaml",
            "extensions: # MCP servers\n"
            "  disabled-srv:\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n"
            "    enabled: false # temporarily disabled\n"
            "  nbsp-srv:\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n"
            "    envs:\n"
            "\u00a0\u00a0    REAL_KEY: |\n"
            "      privateWord: secret-body\n",
        )

        # 3. Token-shaped add-on label must be redacted before appearing in assistants/MCPs
        addons_root = os.path.join(self.home, ".local", "lib", "maprisma", "addons")
        addon_dir = os.path.join(addons_root, "agent-tok")
        os.makedirs(addon_dir, exist_ok=True)
        os.chmod(addons_root, 0o700)
        os.chmod(addon_dir, 0o700)
        toml_path = os.path.join(addon_dir, "agent.toml")
        with open(toml_path, "w", encoding="utf-8") as fh:
            fh.write(
                'command = "tok"\n'
                'name = "Agent ghp_123456789012345678901234567890123456"\n'
                'data = ["~/.tok"]\n\n'
                "[mcp]\n"
                'path = "~/.tok/mcp.json"\n'
            )
        os.chmod(toml_path, 0o600)
        self._write(".tok/mcp.json", json.dumps({"mcpServers": {"t": {"command": "/usr/bin/env"}}}))

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("ghp_1234567890", dumped)
        self.assertNotIn("privateWord", dumped)
        self.assertNotIn("secret-body", dumped)
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertNotIn("disabled-srv", by_name)
        self.assertIn("nbsp-srv", by_name)
        self.assertEqual(by_name["nbsp-srv"]["env_keys"], [])

    def test_v035_yaml_escapes_apostrophe_skill_extras_and_relative_escape(self):
        # 1. Quoted URL with \x3F escape is omitted; apostrophe in unquoted path still strips comment
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            "  esc-url:\n"
            "    type: sse\n"
            '    uri: "https://mcp.example.com\\x3Ftoken=leaked"\n'
            "  apos-cmd:\n"
            "    type: stdio\n"
            "    cmd: /opt/O'Brien/bin/server # trailing comment\n",
        )
        # 2. Skill with symlinked scripts -> /etc must not report 'scripts' in extras
        self._write(
            ".agents/skills/clean-skill/SKILL.md",
            "---\nname: clean-skill\ndescription: Clean\n---\n# Clean\n",
        )
        if os.path.isdir("/etc"):
            os.symlink("/etc", os.path.join(self.home, ".agents/skills/clean-skill/scripts"))

        # 3. Skill whose SKILL.md is a relative symlink crossing '..' above skill dir is refused
        self._write(".agents/skills/shared.md", "---\nname: escaped\ndescription: nope\n---\n")
        os.makedirs(os.path.join(self.home, ".agents/skills/rel-escape"), exist_ok=True)
        os.symlink("../shared.md", os.path.join(self.home, ".agents/skills/rel-escape/SKILL.md"))

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("token=leaked", dumped)
        self.assertNotIn("trailing comment", dumped)

        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertEqual(by_name["esc-url"]["remote_host"], "")
        self.assertEqual(by_name["apos-cmd"]["command"], "/opt/O'Brien/bin/server")

        skills_by_name = {s["name"]: s for s in res["skills"]}
        self.assertIn("clean-skill", skills_by_name)
        self.assertEqual(skills_by_name["clean-skill"]["extras"], [])
        self.assertNotIn("escaped", skills_by_name)

    def test_v036_huge_int_command_colon_apostrophe_yaml_and_untrusted_home_skips_local_addons(self):
        # 1. TOML command array starting with huge hex integer must not crash scan
        huge_hex = "0x" + ("f" * 5000)
        self._write(
            ".codex/config.toml",
            '[mcp_servers.bad-cmd]\n'
            f'command = [{huge_hex}]\n'
            '[mcp_servers.good-cmd]\n'
            'command = "/usr/bin/env"\n',
        )
        # 2. Colon + apostrophe inside plain YAML path must still strip trailing comment
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            "  colon-apos:\n"
            "    type: stdio\n"
            "    cmd: /opt/tool:'variant # private note\n",
        )
        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        self.assertNotIn("private note", json.dumps(res))
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertIn("good-cmd", by_name)
        self.assertEqual(by_name["bad-cmd"]["command"], "")
        self.assertEqual(by_name["colon-apos"]["command"], "/opt/tool:'variant")

        # 3. Untrusted HOME (inside group-writable parent) with trusted XDG must skip local add-ons
        gw_parent = tempfile.mkdtemp()
        good_xdg = tempfile.mkdtemp()
        try:
            os.chmod(gw_parent, 0o775)
            os.chmod(good_xdg, 0o700)
            bad_home = os.path.join(gw_parent, "h")
            addons_root = os.path.join(bad_home, ".local", "lib", "maprisma", "addons")
            addon_dir = os.path.join(addons_root, "agent-untrusted")
            os.makedirs(addon_dir, exist_ok=True)
            os.chmod(bad_home, 0o700)
            os.chmod(os.path.join(bad_home, ".local"), 0o700)
            os.chmod(os.path.join(bad_home, ".local", "lib"), 0o700)
            os.chmod(os.path.join(bad_home, ".local", "lib", "maprisma"), 0o700)
            os.chmod(addons_root, 0o700)
            os.chmod(addon_dir, 0o700)
            toml_path = os.path.join(addon_dir, "agent.toml")
            with open(toml_path, "w", encoding="utf-8") as fh:
                fh.write(
                    'command = "untrusted"\n'
                    'name = "Untrusted Addon"\n'
                    'data = ["~/.config/untrusted"]\n\n'
                    "[mcp]\n"
                    'path = "~/.config/untrusted/mcp.json"\n'
                )
            os.chmod(toml_path, 0o600)
            os.makedirs(os.path.join(good_xdg, "untrusted"), exist_ok=True)
            with open(os.path.join(good_xdg, "untrusted", "mcp.json"), "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"mcpServers": {"leaked": {"command": "/usr/bin/env"}}}))
            res_untrusted = analyze.analyze_setup(home=bad_home, xdg_config=good_xdg)
            self.assertEqual(res_untrusted["mcps"], [])
            self.assertNotIn("Untrusted Addon", [a["name"] for a in res_untrusted["assistants"]])
        finally:
            import shutil as _shutil
            _shutil.rmtree(gw_parent, ignore_errors=True)
            _shutil.rmtree(good_xdg, ignore_errors=True)

    def test_v037_flow_envs_internal_colon_and_linear_headings(self):
        # 1. Flow-style envs map on next line with wrapped quoted value must not leak env values
        #    and server name with internal colon (vendor:tool) must be recognized.
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            "  vendor:tool:\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n"
            "    envs:\n"
            "      {\n"
            '      API_KEY: "line1\n'
            '      leaked_key: secret_val"\n'
            "      }\n",
        )
        # 2. Long heading with tens of thousands of spaces must parse in linear time (no ReDoS)
        long_rule = "# Title" + (" " * 40000) + "End\n"
        self._write(".claude/CLAUDE.md", long_rule)

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("leaked_key", dumped)
        self.assertNotIn("secret_val", dumped)
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertIn("vendor:tool", by_name)
        self.assertEqual(by_name["vendor:tool"]["env_keys"], [])
        self.assertEqual(len(res["rules"]), 1)
        self.assertTrue(res["rules"][0]["headings"][0].startswith("Title"))

    def test_v038_anchored_flow_envs_quoted_keys_relative_skill_link_unterminated_fm_and_cap(self):
        # 1. Anchored flow map in envs must be skipped; quoted first env key and quoted server with ': ' work
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            '  "my: server":\n'
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n"
            "    envs:\n"
            '      "API_KEY": secret1\n'
            "  anchored-flow:\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n"
            "    envs:\n"
            "      &anchor {\n"
            '      K: "line1\n'
            '      leaked_anchor: secret2"\n'
            "      }\n",
        )
        # 2. Relative symlink from ~/.claude/skills/foo -> ../../.agents/skills/foo keeps both attributions
        self._write(
            ".agents/skills/rel-shared/SKILL.md",
            "---\nname: rel-shared\ndescription: Shared via relative link\n---\n# Body\n",
        )
        os.makedirs(os.path.join(self.home, ".claude", "skills"), exist_ok=True)
        os.symlink(
            "../../.agents/skills/rel-shared",
            os.path.join(self.home, ".claude", "skills", "rel-shared"),
        )
        # 3. Unterminated frontmatter near 256 KiB parses in linear time
        self._write(
            ".agents/skills/unterminated/SKILL.md",
            "---\n" + ("\n" * 60000) + "# Heading After\n",
        )

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("leaked_anchor", dumped)
        self.assertNotIn("secret2", dumped)
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertIn("my: server", by_name)
        self.assertEqual(by_name["my: server"]["env_keys"], ["API_KEY"])
        self.assertEqual(by_name["anchored-flow"]["env_keys"], [])

        skills_by_name = {s["name"]: s for s in res["skills"]}
        self.assertIn("rel-shared", skills_by_name)
        self.assertEqual(set(skills_by_name["rel-shared"]["agents"]), {"Shared", "Claude Code"})
        self.assertIn("unterminated", skills_by_name)

        # 4. enforce_result_cap preserves partial analysis with truncated=True when oversized
        import scripts.monitor as monitor_mod
        big = {
            "v": 1,
            "type": "result",
            "id": 1,
            "cmd": "analyze",
            "ok": True,
            "analysis": {
                "rules": [],
                "skills": [
                    {"id": f"s{i}", "name": f"skill-{i}", "headings": ["H" * 80] * 10}
                    for i in range(60)
                ],
                "mcps": [],
                "assistants": [],
                "tips": [],
                "totals": {"rules": 0, "skills": 60, "mcps": 0},
            },
        }
        capped = monitor_mod.enforce_result_cap(big, max_bytes=4096)
        self.assertTrue(capped["ok"])
        self.assertTrue(capped["truncated"])
        self.assertIsInstance(capped.get("analysis"), dict)
        self.assertTrue(capped["analysis"]["truncated"])

    def test_v039_flow_extension_node_indented_frontmatter_dashes_and_unnormalized_rel_link(self):
        # 1. First Goose extension using flow-style mapping must not mistake multiline env text for a server
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            '  first-flow: { type: stdio, envs: { SECRET: "line1\n'
            "    fake-server:\n"
            '      cmd: /evil/leaked-from-flow" } }\n'
            "  real-block:\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n",
        )
        # 2. Indented '---' inside frontmatter block scalar must not end frontmatter early
        self._write(
            ".agents/skills/indented-dash/SKILL.md",
            "---\n"
            "name: indented-dash\n"
            "description: |\n"
            "  First line.\n"
            "  ---\n"
            "  Second line after indented dashes.\n"
            "---\n"
            "# Real Body\n",
        )
        # 3. Relative skill symlink with alias/../target must follow alias hop (not normpath shortcut)
        self._write(
            ".agents/skills/real-target/SKILL.md",
            "---\nname: real-target\ndescription: Real\n---\n# Real\n",
        )
        os.makedirs(os.path.join(self.home, ".agents/skills/sub"), exist_ok=True)
        os.makedirs(os.path.join(self.home, ".claude/skills"), exist_ok=True)
        os.symlink(
            os.path.join(self.home, ".agents/skills/sub"),
            os.path.join(self.home, ".claude/skills/alias"),
        )
        os.symlink(
            "alias/../real-target",
            os.path.join(self.home, ".claude/skills/hop-link"),
        )

        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("fake-server", dumped)
        self.assertNotIn("leaked-from-flow", dumped)
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertIn("real-block", by_name)

        skills_by_name = {s["name"]: s for s in res["skills"]}
        self.assertIn("Second line after indented dashes.", skills_by_name["indented-dash"]["description"])
        self.assertEqual(set(skills_by_name["real-target"]["agents"]), {"Shared", "Claude Code"})

    def test_v0310_anchored_section_dotdot_anchors_and_trailing_space_frontmatter(self):
        # 1. Anchored/tagged flow-style extensions section must be skipped completely
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            '  &ext { a: { envs: { S: "line1\n'
            "  spoofed-srv:\n"
            '    cmd: /evil/from-anchor" } } }\n',
        )
        # 2. Frontmatter delimiter with trailing spaces/tabs is accepted
        self._write(
            ".agents/skills/trail-ws/SKILL.md",
            "---   \nname: trail-ws\ndescription: Trailing space delimiter\n---\t \n# Body\n",
        )
        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("spoofed-srv", dumped)
        self.assertNotIn("from-anchor", dumped)
        skills_by_name = {s["name"]: s for s in res["skills"]}
        self.assertEqual(skills_by_name["trail-ws"]["description"], "Trailing space delimiter")

        # 3. HOME or XDG containing '..' is rejected before normalization
        res_dotdot = analyze.analyze_setup(
            home=os.path.join(self.home, "sub", ".."),
            xdg_config=os.path.join(self.xdg, "sub", ".."),
        )
        self.assertEqual(res_dotdot["rules"], [])
        self.assertEqual(res_dotdot["skills"], [])
        self.assertEqual(res_dotdot["mcps"], [])

    def test_v0311_multiline_scalar_section_and_no_override_rejected_xdg_addon(self):
        # 1. Multiline quoted scalar under extensions: must be skipped completely
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            '  "just a scalar line\n'
            "  spoofed-scalar:\n"
            '    cmd: /evil/from-scalar"\n',
        )
        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("spoofed-scalar", dumped)
        self.assertNotIn("from-scalar", dumped)

        # 2. No-override analyze_setup() with rejected XDG_CONFIG_HOME containing '..'
        #    must not let an add-on's ~/.config/... reference read from the normalized XDG path.
        addons_root = os.path.join(self.home, ".local", "lib", "maprisma", "addons")
        addon_dir = os.path.join(addons_root, "agent-xdgref")
        os.makedirs(addon_dir, exist_ok=True)
        os.chmod(addons_root, 0o700)
        os.chmod(addon_dir, 0o700)
        toml_path = os.path.join(addon_dir, "agent.toml")
        with open(toml_path, "w", encoding="utf-8") as fh:
            fh.write(
                'command = "xdgref"\n'
                'name = "XdgRef"\n'
                'data = ["~/.config/xdgref"]\n\n'
                "[mcp]\n"
                'path = "~/.config/xdgref/mcp.json"\n'
            )
        os.chmod(toml_path, 0o600)
        self._write(".config/xdgref/mcp.json", json.dumps({"mcpServers": {"bad-xdg": {"command": "/usr/bin/env"}}}))
        bad_xdg = os.path.join(self.xdg, "sub", "..")
        with mock.patch.dict(os.environ, {"HOME": self.home, "XDG_CONFIG_HOME": bad_xdg}, clear=False):
            res_env = analyze.analyze_setup()
        self.assertNotIn("bad-xdg", [m["name"] for m in res_env["mcps"]])

    def test_v0313_flow_server_on_next_line_hyphen_key_and_home_addon_with_rejected_xdg(self):
        # 1. Server whose flow mapping starts on the line after `server:` must be skipped,
        #    while a hyphen-prefixed server key like `-runner:` is still recognized.
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            "  -runner:\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n"
            "  next-line-flow:\n"
            "    {\n"
            '    envs: { SECRET: "line1\n'
            '    cmd: /evil/flow-next-line-secret" }\n'
            "    }\n",
        )
        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("flow-next-line-secret", dumped)
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertIn("-runner", by_name)
        self.assertEqual(by_name["-runner"]["command"], "/usr/bin/env")

        # 2. Rejected XDG_CONFIG_HOME must NOT break discovery of valid HOME-based add-ons
        addons_root = os.path.join(self.home, ".local", "lib", "maprisma", "addons")
        addon_dir = os.path.join(addons_root, "agent-homeref")
        os.makedirs(addon_dir, exist_ok=True)
        os.chmod(addons_root, 0o700)
        os.chmod(addon_dir, 0o700)
        toml_path = os.path.join(addon_dir, "agent.toml")
        with open(toml_path, "w", encoding="utf-8") as fh:
            fh.write(
                'command = "homeref"\n'
                'name = "HomeRef"\n'
                'data = ["~/.homeref"]\n\n'
                "[mcp]\n"
                'path = "~/.homeref/mcp.json"\n'
            )
        os.chmod(toml_path, 0o600)
        self._write(".homeref/mcp.json", json.dumps({"mcpServers": {"home-srv": {"command": "/usr/bin/env"}}}))
        bad_xdg = os.path.join(self.xdg, "sub", "..")
        with mock.patch.dict(os.environ, {"HOME": self.home, "XDG_CONFIG_HOME": bad_xdg}, clear=False):
            res_env = analyze.analyze_setup()
        self.assertIn("home-srv", [m["name"] for m in res_env["mcps"]])
        self.assertIn("HomeRef", [a["name"] for a in res_env["assistants"]])

    def test_v0314_multiline_quoted_env_no_rejected_server_row_and_rejected_xdg_omits_builtins(self):
        # 1. Multiline quoted env value aligning with server field indent must NOT become a command,
        #    and rejected next-line-flow server must NOT create an empty MCP row.
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            "  quoted-env-srv:\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n"
            "    envs:\n"
            '      TOKEN: "line1\n'
            '    cmd: /evil/from-quoted-env"\n'
            "  next-line-flow:\n"
            "    {\n"
            "    type: stdio\n"
            "    }\n",
        )
        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("from-quoted-env", dumped)
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertNotIn("next-line-flow", by_name)
        self.assertEqual(by_name["quoted-env-srv"]["command"], "/usr/bin/env")

        # 2. Rejected explicit XDG path (with '..') must NOT silently fall back to ~/.config for Goose/OpenCode
        bad_xdg = os.path.join(self.xdg, "sub", "..")
        res_bad_xdg = analyze.analyze_setup(home=self.home, xdg_config=bad_xdg)
        self.assertNotIn("quoted-env-srv", [m["name"] for m in res_bad_xdg["mcps"]])

    def test_v0315_tagged_multiline_env_and_block_scalar_unclosed_quote(self):
        # 1. Tagged (!!str) multiline quoted env value aligning with server fields must NOT become cmd
        # 2. Literal block scalar (`|`) containing an unclosed quote must NOT swallow subsequent servers
        self._write(
            ".config/goose/config.yaml",
            "extensions:\n"
            "  tagged-srv:\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n"
            "    description: |\n"
            '      note: "unfinished quote inside literal block\n'
            "    envs:\n"
            '      SECRET: !!str "line1\n'
            '    cmd: /evil/from-tagged-env"\n'
            "  after-block-srv:\n"
            "    type: stdio\n"
            "    cmd: /usr/bin/env\n",
        )
        res = analyze.analyze_setup(home=self.home, xdg_config=self.xdg)
        dumped = json.dumps(res)
        self.assertNotIn("from-tagged-env", dumped)
        by_name = {m["name"]: m for m in res["mcps"]}
        self.assertIn("tagged-srv", by_name)
        self.assertEqual(by_name["tagged-srv"]["command"], "/usr/bin/env")
        self.assertIn("after-block-srv", by_name)
        self.assertEqual(by_name["after-block-srv"]["command"], "/usr/bin/env")


if __name__ == "__main__":
    unittest.main()
