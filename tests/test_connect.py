"""Tests for scripts/connect.py (milestone 3).

Everything runs in a temporary HOME passed as home=; HOME/XDG_* and PATH point
into the temporary folder and os.path.expanduser is patched, so the real ~ is
never read or written.  A guard records every file operation outside it.
"""

import errno
import json
import os
import stat
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import connect  # noqa: E402
from connect import ConnectError  # noqa: E402

AUTO = ("claude", "agy", "gemini", "opencode", "copilot", "lmstudio", "codex", "goose", "pi")
MANUAL = ()
BUILTINS = ("claude", "agy", "gemini", "opencode", "copilot", "lmstudio", "codex", "goose", "pi")
KEYS = {"id", "label", "mode", "installed", "connected", "rule", "config_path", "rule_path", "problem"}
CMD = connect.server_command()

_real = {name: getattr(os, name) for name in ("open", "replace", "unlink", "mkdir", "rename", "rmdir")}


class ConnectTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.home = os.path.join(self.root, "home")
        self.bin = os.path.join(self.root, "bin")
        os.makedirs(self.home, mode=0o700)
        os.makedirs(self.bin, mode=0o700)
        os.chmod(self.root, 0o700)
        self.violations = []
        home = self.home
        patches = [
            mock.patch.dict(os.environ, {
                "HOME": home, "PATH": self.bin,
                "XDG_CONFIG_HOME": os.path.join(home, ".config"),
                "XDG_DATA_HOME": os.path.join(home, ".local", "share"),
            }),
            mock.patch("os.path.expanduser",
                       lambda p: home + p[1:] if isinstance(p, str) and p.startswith("~") else p),
        ]
        for name, real in _real.items():
            patches.append(mock.patch(f"os.{name}", self._guarded(name, real)))
        self.patches = patches
        for p in patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()
        self.assertEqual(self.violations, [], "file access outside the temporary HOME")

    def _guarded(self, name, real):
        def wrapper(*args, **kwargs):
            dir_fd = kwargs.get("dir_fd")
            for arg in args[:2]:
                if isinstance(arg, (str, bytes, os.PathLike)) and not isinstance(arg, int):
                    raw = os.fsdecode(arg)
                    if dir_fd is not None and not os.path.isabs(raw):
                        base = os.readlink(f"/proc/self/fd/{dir_fd}")
                        path = os.path.abspath(os.path.join(base, raw))
                    else:
                        path = os.path.abspath(raw)
                    if not (path == self.root or path.startswith(self.root + os.sep)):
                        self.violations.append((name, path))
                    break
            return real(*args, **kwargs)
        return wrapper

    # -- helpers ----------------------------------------------------------

    def p(self, rel):
        return os.path.join(self.home, rel)

    def install(self, *ids):
        dirs = {"claude": ".claude", "agy": ".gemini/antigravity-cli", "opencode": ".config/opencode",
                "copilot": ".copilot", "lmstudio": ".lmstudio", "codex": ".codex", "goose": ".config/goose",
                "pi": ".pi/agent"}
        for agent in ids:
            if agent == "gemini":
                exe = os.path.join(self.bin, "gemini")
                with open(exe, "w") as fh:
                    fh.write("#!/bin/sh\nexit 0\n")
                os.chmod(exe, 0o700)
            else:
                os.makedirs(self.p(dirs[agent]), mode=0o700, exist_ok=True)

    def write(self, rel, data, mode=0o600):
        path = self.p(rel)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data.encode("utf-8") if isinstance(data, str) else data)
        os.chmod(path, mode)
        return path

    def read(self, rel):
        with open(self.p(rel), "rb") as fh:
            return fh.read()

    def entry(self, agent_id):
        return next(a for a in connect.detect(home=self.home) if a["id"] == agent_id)

    def config_rel(self, agent_id):
        return os.path.relpath(self.entry(agent_id)["config_path"], self.home)

    def rule_rel(self, agent_id):
        rule = self.entry(agent_id)["rule_path"]
        return None if rule is None else os.path.relpath(rule, self.home)

    def servers(self, agent_id):
        key = "mcp" if agent_id == "opencode" else "mcpServers"
        return json.loads(self.read(self.config_rel(agent_id)))[key]

    def all_files(self):
        out = []
        for base, _dirs, files in os.walk(self.home):
            out += [os.path.relpath(os.path.join(base, f), self.home) for f in files]
        return sorted(out)


# --------------------------------------------------------------------------

class DetectTest(ConnectTestCase):
    def test_shape_and_order(self):
        result = connect.detect(home=self.home)
        self.assertEqual([a["id"] for a in result], list(BUILTINS))
        for a in result:
            self.assertEqual(set(a), KEYS)
            self.assertEqual(a["mode"], "manual" if a["id"] in MANUAL else "auto")
            self.assertIsInstance(a["label"], str)
            self.assertFalse(a["installed"])
            self.assertFalse(a["connected"])
            self.assertFalse(a["rule"])
            self.assertIsNone(a["problem"])
            self.assertTrue(a["config_path"].startswith(self.home + os.sep))
            if a["id"] == "lmstudio":
                self.assertIsNone(a["rule_path"])
            else:
                self.assertTrue(a["rule_path"].startswith(self.home + os.sep))
        json.dumps(result)

    def test_verified_paths(self):
        expected = {
            "claude": (".claude.json", ".claude/CLAUDE.md"),
            "agy": (".gemini/config/mcp_config.json", ".gemini/GEMINI.md"),
            "gemini": (".gemini/settings.json", ".gemini/GEMINI.md"),
            "opencode": (".config/opencode/opencode.json", ".config/opencode/AGENTS.md"),
            "copilot": (".copilot/mcp-config.json", ".copilot/copilot-instructions.md"),
            "lmstudio": (".lmstudio/mcp.json", None),
            "codex": (".codex/config.toml", ".codex/AGENTS.md"),
            "goose": (".config/goose/config.yaml", ".config/goose/.goosehints"),
            "pi": (".pi/agent/mcp.json", ".pi/agent/AGENTS.md"),
        }
        for a in connect.detect(home=self.home):
            cfg, rule = expected[a["id"]]
            self.assertEqual(a["config_path"], self.p(cfg))
            self.assertEqual(a["rule_path"], rule and self.p(rule))

    def test_installed_by_dir_or_binary_and_read_only(self):
        self.install(*AUTO, *MANUAL)
        before = self.all_files()
        for a in connect.detect(home=self.home):
            self.assertTrue(a["installed"], a["id"])
        self.assertEqual(self.all_files(), before)  # detect never writes
        self.assertFalse(os.path.exists(self.p(".local")))

    def test_gemini_needs_its_binary(self):
        self.install("agy")  # creates ~/.gemini, which Gemini CLI shares
        self.assertTrue(self.entry("agy")["installed"])
        self.assertFalse(self.entry("gemini")["installed"])

    def test_default_home_uses_patched_home(self):
        self.install("claude")
        result = connect.detect()
        self.assertTrue(all(a["config_path"].startswith(self.home + os.sep) for a in result))
        self.assertTrue(result[0]["installed"])

    def test_structured_agents_connect_disconnect_undo(self):
        for agent, rel, original in (
            ("codex", ".codex/config.toml", '# user settings\n[mcp_servers.other]\ncommand = "other"\n'),
            ("goose", ".config/goose/config.yaml", "# user settings\nextensions:\n  other:\n    enabled: true\n"),
        ):
            with self.subTest(agent=agent):
                self.install(agent)
                self.write(rel, original)
                self.assertEqual(self.entry(agent)["mode"], "auto")
                connect.connect(agent, home=self.home)
                self.assertTrue(self.entry(agent)["connected"])
                self.assertTrue(self.entry(agent)["rule"])
                self.assertEqual(self.read(rel + ".ai-monitor.bak").decode("utf-8"), original)
                saved = self.read(rel)
                connect.connect(agent, home=self.home)
                self.assertEqual(self.read(rel), saved)
                connect.disconnect(agent, home=self.home)
                self.assertEqual(self.read(rel).decode("utf-8"), original)
                self.assertFalse(self.entry(agent)["connected"])
                connect.undo(home=self.home)
                self.assertTrue(self.entry(agent)["connected"])
                connect.disconnect(agent, home=self.home)
                os.unlink(self.p(rel))
                connect.connect(agent, home=self.home)
                self.assertTrue(self.entry(agent)["connected"])
                connect.undo(home=self.home)
                self.assertFalse(os.path.exists(self.p(rel)))
                self.write(rel, "invalid: [")
                with self.assertRaises(ConnectError):
                    connect.connect(agent, home=self.home)
                self.assertEqual(self.read(rel).decode("utf-8"), "invalid: [")
        # Flow-mapping YAML, indented YAML root, and malformed YAML with extensions: {} are rejected.
        for bad_yaml in (
            "{GOOSE_MODEL: example}\n",
            "  GOOSE_MODEL: example\n  extensions: {}\n",
            "GOOSE_MODEL: [broken\nextensions: {}\n",
            "extensions:\n  other:\n    args: [broken\n",
            'GOOSE_MODEL: "unfinished\n',
            "extensions:\n  - name: other\n",
            "extensions:\n  ai-monitor:\n    cmd: /bin/true\n    cmd: " + json.dumps(CMD[0]) + "\n",
            "extensions: {}\n  other:\n    enabled: true\n",
            "GOOSE_MODEL: a\nGOOSE_MODEL: b\n",
            "GOOSE_MODEL: example: broken\n",
            "GOOSE_MODEL:example\n",
            "extensions:\n  other:\n    enabled: true\n      unexpected: value\n",
            "extensions:\n  other:\n    enabled: true\n    - broken\n",
        ):
            self.write(".config/goose/config.yaml", bad_yaml)
            with self.assertRaises(ConnectError):
                connect.connect("goose", home=self.home)
            self.assertEqual(self.read(".config/goose/config.yaml").decode("utf-8"), bad_yaml)
        # UTF-8 BOM + comment on extensions: {} are preserved.
        bom_goose = "\ufeffextensions: {} # keep comment\n"
        self.write(".config/goose/config.yaml", bom_goose)
        connect.connect("goose", home=self.home)
        self.assertTrue(self.entry("goose")["connected"])
        connect.disconnect("goose", home=self.home)
        self.assertEqual(self.read(".config/goose/config.yaml").decode("utf-8"), bom_goose)
        # Unquoted URL with '&' in unrelated extension and inner comment in ai-monitor survive disconnect.
        self.write(".config/goose/config.yaml", "extensions:\n  other:\n    url: https://example.com?a=1&b=2\n  ai-monitor:\n    enabled: true\n    type: stdio\n    name: ai-monitor\n    # inner goose comment\n    cmd: " + json.dumps(CMD[0]) + "\n    args: []\n    envs: {}\n    timeout: 300\n")
        self.assertTrue(self.entry("goose")["connected"])
        connect.disconnect("goose", home=self.home)
        self.assertIn("# inner goose comment", self.read(".config/goose/config.yaml").decode("utf-8"))
        # Leading ---, quoted '&'/'*' in other extensions, and enabled: False are handled cleanly.
        self.write(".config/goose/config.yaml", '---\nextensions:\n  other:\n    url: "https://example.com?a=1&b=*"\n  ai-monitor:\n    enabled: False\n    type: stdio\n    name: ai-monitor\n    cmd: ' + json.dumps(CMD[0]) + '\n    args: []\n    envs: {}\n    timeout: 300\n')
        self.assertFalse(self.entry("goose")["connected"])
        connect.connect("goose", home=self.home)
        self.assertTrue(self.entry("goose")["connected"])
        connect.undo(home=self.home)
        self.assertFalse(self.entry("goose")["connected"])
        # Block scalar in unrelated Goose extension is allowed, and non-boolean enabled in Codex is flagged.
        self.write(".config/goose/config.yaml", "extensions:\n  other:\n    description: |\n      my extension\n")
        connect.connect("goose", home=self.home)
        self.assertTrue(self.entry("goose")["connected"])
        self.write(".codex/config.toml", f'[mcp_servers.ai-monitor]\ncommand = {json.dumps(CMD[0])}\nargs = []\nenabled = "false"\n')
        self.assertFalse(self.entry("codex")["connected"])
        self.assertIsNotNone(self.entry("codex")["problem"])
        # Disabled foreign Codex entry reports conflict problem.
        self.write(".codex/config.toml", '[mcp_servers.ai-monitor]\ncommand = "/bin/true"\nargs = []\nenabled = false\n')
        self.assertFalse(self.entry("codex")["connected"])
        self.assertIsNotNone(self.entry("codex")["problem"])
        # Non-boolean enabled in Codex is rejected before journaling.
        self.write(".codex/config.toml", f'[mcp_servers.ai-monitor]\ncommand = {json.dumps(CMD[0])}\nargs = []\nenabled = 2026-01-01\n')
        with self.assertRaises(ConnectError):
            connect.disconnect("codex", home=self.home)
        # Quoted Codex parent table ["mcp_servers"] survives Disconnect.
        self.write(".codex/config.toml", '["mcp_servers"]\n')
        connect.connect("codex", home=self.home)
        connect.disconnect("codex", home=self.home)
        self.assertEqual(self.read(".codex/config.toml").decode("utf-8"), '["mcp_servers"]\n')
        # Multiline TOML args array disconnects cleanly.
        self.write(".codex/config.toml", f'[mcp_servers.ai-monitor]\ncommand = {json.dumps(CMD[0])}\nargs = [\n]\n')
        connect.disconnect("codex", home=self.home)
        self.assertFalse(self.entry("codex")["connected"])
        # Quoted Codex table header and inner comment survive Disconnect.
        quoted_codex = f'[mcp_servers."ai-monitor"]\ncommand = {json.dumps(CMD[0])}\n# inner comment\nargs = []\n'
        self.write(".codex/config.toml", quoted_codex)
        connect.disconnect("codex", home=self.home)
        self.assertFalse(self.entry("codex")["connected"])
        self.assertEqual(self.read(".codex/config.toml").decode("utf-8"), "# inner comment\n")
        # Flow lists in unrelated Goose extensions are allowed.
        self.write(".config/goose/config.yaml", 'extensions:\n  other:\n    args: ["--port", "8080"]\n')
        connect.connect("goose", home=self.home)
        self.assertTrue(self.entry("goose")["connected"])
        connect.disconnect("goose", home=self.home)
        self.assertEqual(self.read(".config/goose/config.yaml").decode("utf-8"), 'extensions:\n  other:\n    args: ["--port", "8080"]\n')
        # Partial Codex entry (omitted args) disconnects and undoes cleanly, even with CRLF explicit [mcp_servers].
        partial_codex = f"[mcp_servers]\r\n[mcp_servers.ai-monitor]\r\ncommand = {json.dumps(CMD[0])}\r\n"
        self.write(".codex/config.toml", partial_codex)
        connect.disconnect("codex", home=self.home)
        self.assertFalse(self.entry("codex")["connected"])
        connect.undo(home=self.home)
        self.assertTrue(self.entry("codex")["connected"])
        # Comment above existing Goose extension and no-trailing-newline Goose file survive round-trip.
        goose_with_comment = "extensions:\n  # keep me\n  other:\n    enabled: true\n"
        self.write(".config/goose/config.yaml", goose_with_comment)
        connect.connect("goose", home=self.home)
        connect.disconnect("goose", home=self.home)
        self.assertEqual(self.read(".config/goose/config.yaml").decode("utf-8"), goose_with_comment)
        goose_no_nl = "GOOSE_MODEL: example"
        self.write(".config/goose/config.yaml", goose_no_nl)
        connect.connect("goose", home=self.home)
        connect.disconnect("goose", home=self.home)
        self.assertEqual(self.read(".config/goose/config.yaml").decode("utf-8"), goose_no_nl)
        # Manually configured Codex server without created_container disconnects cleanly and preserves trailing comments.
        manual_codex = f"[mcp_servers.ai-monitor]\ncommand = {json.dumps(CMD[0])}\nargs = []\n\n# Project settings\n[projects.example]\n"
        self.write(".codex/config.toml", manual_codex)
        connect.disconnect("codex", home=self.home)
        self.assertFalse(self.entry("codex")["connected"])
        self.assertEqual(self.read(".codex/config.toml").decode("utf-8"), "\n# Project settings\n[projects.example]\n")
        # Reconnecting a disabled Goose entry with custom timeout preserves timeout and Undo restores disabled state.
        disabled_goose = "extensions:\n  ai-monitor:\n    enabled: false\n    type: stdio\n    name: ai-monitor\n    cmd: " + json.dumps(CMD[0]) + "\n    args: []\n    envs: {}\n    timeout: 600\n"
        self.write(".config/goose/config.yaml", disabled_goose)
        connect.connect("goose", home=self.home)
        self.assertTrue(self.entry("goose")["connected"])
        self.assertIn("timeout: 600", self.read(".config/goose/config.yaml").decode("utf-8"))
        connect.undo(home=self.home)
        self.assertFalse(self.entry("goose")["connected"])
        self.assertIn("enabled: false", self.read(".config/goose/config.yaml").decode("utf-8"))
        # Comment-only extensions: with ai-monitor disconnects to extensions: {} cleanly.
        self.write(".config/goose/config.yaml", "extensions:\n  # my comment\n  ai-monitor:\n    enabled: true\n    type: stdio\n    name: ai-monitor\n    cmd: " + json.dumps(CMD[0]) + "\n    args: []\n    envs: {}\n    timeout: 300\n")
        connect.disconnect("goose", home=self.home)
        self.assertIn("extensions: {}", self.read(".config/goose/config.yaml").decode("utf-8"))

    def test_structured_agents_protect_foreign_and_custom_entries(self):
        self.install("codex", "goose")
        self.write(".codex/config.toml", 'model = "x"\n\n[mcp_servers.ai-monitor]\ncommand = "/bin/true"\nargs = []\n')
        self.write(".config/goose/config.yaml",
                   "extensions:\n  developer:\n    enabled: true\n  ai-monitor:\n    cmd: /bin/true\n    args: []\n")
        codex, goose = self.entry("codex"), self.entry("goose")
        self.assertFalse(codex["connected"])
        self.assertIsNotNone(codex["problem"])
        self.assertFalse(goose["connected"])
        self.assertIsNotNone(goose["problem"])
        for agent in ("codex", "goose"):
            with self.assertRaises(ConnectError):
                connect.connect(agent, home=self.home)
            with self.assertRaises(ConnectError):
                connect.disconnect(agent, home=self.home)
        self.write(".config/goose/config.yaml", "ai-monitor:\n  x: 1\nextensions:\n  other: {}\n")
        self.assertFalse(self.entry("goose")["connected"])
        self.write(".codex/config.toml", "this is = = not toml")
        self.assertIn("TOML", self.entry("codex")["problem"])

    def test_unknown_and_not_installed(self):
        with self.assertRaises(ConnectError):
            connect.connect("nope", home=self.home)
        with self.assertRaisesRegex(ConnectError, "not installed"):
            connect.connect("claude", home=self.home)
        self.assertEqual(self.all_files(), [])


# --------------------------------------------------------------------------

EXISTING = {
    # 2-space, like Claude Code / JSON.stringify(x, null, 2); keys before and after.
    "claude": ('{\n  "numStartups": 3,\n  "tiny": 1e-07,\n  "big": 1.0E5,\n  "name": "Üwe \\u00e9",\n'
               '  "mcpServers": {\n    "cadcraft": {\n      "type": "stdio",\n      "command": "/c",\n'
               '      "args": []\n    }\n  },\n  "projects": {}\n}\n'),
    # Tabs, no trailing newline, container missing.
    "agy": '{\n\t"other": [1, 2, {"a": null}],\n\t"z": true\n}',
    # 4 spaces with an empty container.
    "gemini": '{\n    "security": {\n        "auth": {}\n    },\n    "mcpServers": {}\n}\n',
    # One line.
    "opencode": '{"$schema": "https://opencode.ai/config.json", "mcp": {"x": {"type": "local", "command": ["x"]}}, "theme": "t"}',
    # Odd spacing kept as is.
    "copilot": '{ "mcpServers" : { "gh" : { "type" : "local" , "command" : "gh" } } , "k":1 }\n',
    "lmstudio": '{\n  "mcpServers": {}\n}',
    "codex": 'model = "x"\n\n[mcp_servers.other]\ncommand = "other"\n',
    "goose": "extensions:\n  other:\n    enabled: true\n",
    "pi": '{\n  "mcpServers": {}\n}\n',
}
RULES = {
    "claude": "# My rules\n\nBe nice.\n",
    "agy": "No newline at the end",
    "opencode": "",
    "copilot": "Line 1\n\n\n",
}


class RoundTripTest(ConnectTestCase):
    def test_existing_files_are_byte_identical_after_disconnect(self):
        self.install(*AUTO)
        originals = {}
        for agent in AUTO:
            originals[self.config_rel(agent)] = self.write(self.config_rel(agent), EXISTING[agent])
            if agent in RULES:
                self.write(self.rule_rel(agent), RULES[agent])
        snapshot = {rel: self.read(rel) for rel in self.all_files()}
        for agent in AUTO:
            with self.subTest(agent=agent):
                result = connect.connect(agent, home=self.home)
                self.assertTrue(result["connected"])
                self.assertEqual(result["rule"], agent != "lmstudio")
                self.assertIsNone(result["problem"])
                content = self.read(self.config_rel(agent)).decode("utf-8")
                if agent == "codex":
                    tomllib.loads(content)
                elif agent == "goose":
                    connect._read_yaml_structured(content, "extensions")
                else:
                    json.loads(content)  # still valid JSON
        for agent in AUTO:
            connect.disconnect(agent, home=self.home)
        for rel, data in snapshot.items():
            with self.subTest(file=rel):
                self.assertEqual(self.read(rel), data)
        for a in connect.detect(home=self.home):
            self.assertFalse(a["connected"])
            self.assertFalse(a["rule"])

    def test_missing_files_are_removed_again(self):
        self.install(*AUTO)
        before = self.all_files()
        for agent in AUTO:
            connect.connect(agent, home=self.home)
            path = self.p(self.config_rel(agent))
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertFalse(os.path.exists(path + connect.BAK_SUFFIX))
        self.assertTrue(os.path.exists(self.p(".claude/CLAUDE.md")))
        for agent in AUTO:
            connect.disconnect(agent, home=self.home)
        after = [f for f in self.all_files() if not f.startswith(".local/")]
        self.assertEqual(after, before)

    def test_unrelated_keys_order_and_rules_are_kept(self):
        self.install("claude")
        self.write(".claude.json", EXISTING["claude"])
        self.write(".claude/CLAUDE.md", RULES["claude"])
        connect.connect("claude", home=self.home)
        root = json.loads(self.read(".claude.json"))
        self.assertEqual(list(root), ["numStartups", "tiny", "big", "name", "mcpServers", "projects"])
        self.assertEqual(list(root["mcpServers"]), ["cadcraft", "ai-monitor"])
        self.assertEqual(root["mcpServers"]["cadcraft"], {"type": "stdio", "command": "/c", "args": []})
        self.assertEqual(root["mcpServers"]["ai-monitor"],
                         {"type": "stdio", "command": CMD[0], "args": [], "env": {}})
        text = self.read(".claude.json").decode()
        self.assertIn('"tiny": 1e-07', text)  # untouched bytes, not re-serialized
        self.assertIn('    "ai-monitor": {\n      "type": "stdio",', text)  # file's own indent
        rule = self.read(".claude/CLAUDE.md").decode()
        self.assertTrue(rule.startswith(RULES["claude"]))
        self.assertEqual(rule.count(connect.RULE_START), 1)

    def test_entry_shapes(self):
        self.install(*AUTO)
        for agent in AUTO:
            connect.connect(agent, home=self.home)
        self.assertEqual(self.servers("opencode")["ai-monitor"],
                         {"type": "local", "command": CMD, "enabled": True})
        self.assertEqual(self.servers("copilot")["ai-monitor"],
                         {"type": "local", "command": CMD[0], "args": [], "tools": ["*"]})
        for agent in ("agy", "gemini", "lmstudio"):
            self.assertEqual(self.servers(agent)["ai-monitor"], {"command": CMD[0], "args": []})

    def test_connect_twice_changes_nothing(self):
        self.install("claude")
        connect.connect("claude", home=self.home)
        first = (self.read(".claude.json"), self.read(".claude/CLAUDE.md"))
        connect.connect("claude", home=self.home)
        self.assertEqual((self.read(".claude.json"), self.read(".claude/CLAUDE.md")), first)
        self.assertEqual(len(self._journal()), 1)

    def test_without_rule(self):
        self.install("claude")
        result = connect.connect("claude", with_rule=False, home=self.home)
        self.assertTrue(result["connected"])
        self.assertFalse(result["rule"])
        self.assertFalse(os.path.exists(self.p(".claude/CLAUDE.md")))

    def test_shared_gemini_rule(self):
        self.install("agy", "gemini")
        self.write(".gemini/GEMINI.md", "Gemini notes\n")
        connect.connect("agy", home=self.home)
        connect.connect("gemini", home=self.home)
        text = self.read(".gemini/GEMINI.md").decode()
        self.assertEqual(text.count(connect.RULE_START), 1)
        self.assertTrue(self.entry("gemini")["rule"])
        connect.disconnect("agy", home=self.home)
        self.assertFalse(self.entry("agy")["connected"])
        self.assertTrue(self.entry("agy")["rule"])  # Gemini CLI still uses it
        self.assertTrue(self.entry("gemini")["connected"])
        connect.disconnect("gemini", home=self.home)
        self.assertEqual(self.read(".gemini/GEMINI.md"), b"Gemini notes\n")

    def test_older_own_path_is_updated(self):
        self.install("agy")
        old = "/somewhere/old/ubruckhaus.ai-monitor/scripts/ai-monitor-mcp"
        self.write(".gemini/config/mcp_config.json",
                   json.dumps({"mcpServers": {"ai-monitor": {"command": old, "args": []}}}, indent=2))
        self.assertTrue(self.entry("agy")["connected"])
        connect.connect("agy", home=self.home)
        self.assertEqual(self.servers("agy")["ai-monitor"]["command"], CMD[0])
        connect.disconnect("agy", home=self.home)
        self.assertEqual(self.servers("agy"), {})


# --------------------------------------------------------------------------

class RefusalTest(ConnectTestCase):
    def assert_refused(self, agent, pattern):
        before = {rel: self.read(rel) for rel in self.all_files()}
        self.assertRegex(self.entry(agent)["problem"] or "", pattern)
        with self.assertRaisesRegex(ConnectError, pattern):
            connect.connect(agent, home=self.home)
        self.assertEqual({rel: self.read(rel) for rel in self.all_files()}, before)

    def test_symlinked_config(self):
        self.install("lmstudio")
        target = os.path.join(self.root, "elsewhere.json")
        with open(target, "w") as fh:
            fh.write("{}")
        os.symlink(target, self.p(".lmstudio/mcp.json"))
        self.assert_refused("lmstudio", "symbolic link")
        with open(target) as fh:
            self.assertEqual(fh.read(), "{}")

    def test_symlinked_rule_file_stops_before_any_change(self):
        self.install("claude")
        self.write(".claude.json", "{}\n")
        target = os.path.join(self.root, "rules.md")
        with open(target, "w") as fh:
            fh.write("x")
        os.symlink(target, self.p(".claude/CLAUDE.md"))
        self.assert_refused("claude", "symbolic link")

    def test_foreign_owner(self):
        self.install("copilot")
        self.write(".copilot/mcp-config.json", '{"mcpServers": {}}')
        with mock.patch.object(connect, "_euid", return_value=os.geteuid() + 1):
            self.assert_refused("copilot", "another user")

    def test_group_writable(self):
        self.install("copilot")
        self.write(".copilot/mcp-config.json", '{"mcpServers": {}}', mode=0o620)
        self.assert_refused("copilot", "other users")

    def test_oversized(self):
        self.install("agy", "claude")
        self.write(".gemini/config/mcp_config.json", '{"a": "' + "x" * connect.MAX_BYTES + '"}')
        self.assert_refused("agy", "too big")
        # Claude Code's file may be bigger, up to 8 MiB.
        self.write(".claude.json", '{"a": "' + "x" * (2 * 1024 * 1024) + '"}')
        connect.connect("claude", with_rule=False, home=self.home)
        connect.disconnect("claude", home=self.home)
        with mock.patch.object(connect, "CLAUDE_MAX_BYTES", 1024):
            for spec in connect._AGENTS:
                if spec["id"] == "claude":
                    with mock.patch.dict(spec, {"max": 1024}):
                        self.assert_refused("claude", "too big")

    def test_bad_json_and_wrong_types(self):
        self.install("gemini")
        for content, pattern in (("{ // comment\n}", "not plain JSON"),
                                 ("[1, 2]", "JSON object"),
                                 ('{"mcpServers": []}', "not a JSON object"),
                                 ('{"mcpServers": {}, "mcpServers": {}}', "more than once"),
                                 ('{"mcpServers": {"ai-monitor": {"command": "/a"}, '
                                  '"ai-monitor": {"command": "/b"}}}', "more than once")):
            with self.subTest(content=content):
                self.write(".gemini/settings.json", content)
                self.assert_refused("gemini", pattern)

    def test_foreign_entry(self):
        self.install("lmstudio")
        self.write(".lmstudio/mcp.json",
                   '{"mcpServers": {"ai-monitor": {"command": "/usr/bin/other-tool", "args": ["x"]}}}')
        self.assert_refused("lmstudio", "different")
        self.assertFalse(self.entry("lmstudio")["connected"])
        connect.disconnect("lmstudio", home=self.home)  # never removes a foreign entry
        self.assertIn("ai-monitor", self.servers("lmstudio"))

    def test_damaged_rule_block(self):
        self.install("copilot")
        self.write(".copilot/copilot-instructions.md", "x\n" + connect.RULE_START + "\nno end\n")
        self.assert_refused("copilot", "damaged")

    def test_opencode_jsonc(self):
        self.install("opencode")
        self.write(".config/opencode/opencode.jsonc", "{ // mine\n}")
        self.assert_refused("opencode", "opencode.jsonc")


# --------------------------------------------------------------------------

class BusyAndBackupTest(ConnectTestCase):
    def test_busy_once_then_retry_succeeds(self):
        self.install("claude")
        self.write(".claude.json", '{\n  "a": 1\n}\n')
        calls = []

        def other_app_writes(path):
            if path.endswith(".claude.json") and not calls:
                calls.append(path)
                with _real_open_write(path) as fh:
                    fh.write(b'{\n  "a": 2,\n  "b": 3\n}\n')

        with mock.patch.object(connect, "_before_replace", other_app_writes):
            connect.connect("claude", with_rule=False, home=self.home)
        root = json.loads(self.read(".claude.json"))
        self.assertEqual((root["a"], root["b"]), (2, 3))  # the other app's change survived
        self.assertIn("ai-monitor", root["mcpServers"])

    def test_busy_twice_gives_up(self):
        self.install("claude")
        self.write(".claude.json", '{"a": 1}')
        counter = [0]

        def keeps_writing(path):
            if path.endswith(".claude.json"):
                counter[0] += 1
                with _real_open_write(path) as fh:
                    fh.write(b'{"a": %d}' % counter[0])

        with mock.patch.object(connect, "_before_replace", keeps_writing):
            with self.assertRaisesRegex(ConnectError, "is busy, try again"):
                connect.connect("claude", with_rule=False, home=self.home)
        self.assertEqual(self.read(".claude.json"), b'{"a": 2}')
        self.assertEqual([f for f in self.all_files() if "tmp" in f], [])
        self.assertEqual(self._journal(), [])

    def test_mtime_change_alone_counts_as_busy(self):
        self.install("lmstudio")
        path = self.write(".lmstudio/mcp.json", '{"mcpServers": {}}')

        def touch(p):
            st = os.stat(path)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

        with mock.patch.object(connect, "_before_replace", touch):
            with self.assertRaisesRegex(ConnectError, "busy"):
                connect.connect("lmstudio", home=self.home)
        self.assertEqual(self.read(".lmstudio/mcp.json"), b'{"mcpServers": {}}')

    def test_backup_only_once_and_mode_kept(self):
        self.install("copilot")
        path = self.write(".copilot/mcp-config.json", '{"mcpServers": {}}\n', mode=0o644)
        connect.connect("copilot", with_rule=False, home=self.home)
        bak = path + connect.BAK_SUFFIX
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(os.stat(bak).st_mode), 0o600)
        with open(bak, "rb") as fh:
            self.assertEqual(fh.read(), b'{"mcpServers": {}}\n')
        connect.disconnect("copilot", home=self.home)
        self.write(".copilot/mcp-config.json", '{"mcpServers": {}, "changed": true}\n', mode=0o644)
        connect.connect("copilot", with_rule=False, home=self.home)
        with open(bak, "rb") as fh:
            self.assertEqual(fh.read(), b'{"mcpServers": {}}\n')

    def _journal(self):
        path = self.p(".local/share/ai-monitor/connect-undo.json")
        if not os.path.exists(path):
            return []
        with open(path) as fh:
            return json.load(fh)["actions"]


def _real_open_write(path):
    fd = _real["open"](path, os.O_WRONLY | os.O_TRUNC)
    return os.fdopen(fd, "wb")


ConnectTestCase._journal = BusyAndBackupTest._journal


# --------------------------------------------------------------------------

class UndoTest(ConnectTestCase):
    def test_undo_order_and_inverse(self):
        self.install("claude", "agy")
        self.write(".claude.json", EXISTING["claude"])
        self.write(".claude/CLAUDE.md", RULES["claude"])
        snapshot = {rel: self.read(rel) for rel in self.all_files()}
        self.assertIsNone(connect.undo(home=self.home))

        connect.connect("claude", home=self.home)
        connect.connect("agy", home=self.home)
        connect.disconnect("claude", home=self.home)
        self.assertEqual([a["action"] for a in self._journal()], ["connect", "connect", "disconnect"])

        r = connect.undo(home=self.home)  # reconnects Claude Code
        self.assertEqual((r["id"], r["undone"], r["connected"], r["rule"]), ("claude", "disconnect", True, True))
        r = connect.undo(home=self.home)  # disconnects Antigravity
        self.assertEqual((r["id"], r["undone"], r["connected"], r["rule"]), ("agy", "connect", False, False))
        r = connect.undo(home=self.home)  # disconnects Claude Code
        self.assertEqual((r["id"], r["undone"], r["connected"]), ("claude", "connect", False))
        self.assertIsNone(connect.undo(home=self.home))
        self.assertEqual(self._journal(), [])
        left = {rel: self.read(rel) for rel in self.all_files()
                if not rel.startswith(".local/") and not rel.endswith(connect.BAK_SUFFIX)}
        self.assertEqual(left, snapshot)

    def test_undo_connect_keeps_rule_it_did_not_add(self):
        self.install("agy", "gemini")
        connect.connect("agy", home=self.home)
        connect.connect("gemini", home=self.home)  # rule already there: not added by this step
        self.assertEqual(self._journal()[-1], {**self._journal()[-1], "entry": True, "rule": False})
        connect.undo(home=self.home)
        self.assertTrue(self.entry("agy")["rule"])
        self.assertFalse(self.entry("gemini")["connected"])

    def test_journal_is_private_and_capped(self):
        self.install("lmstudio")
        for _ in range(13):
            connect.connect("lmstudio", home=self.home)
            connect.disconnect("lmstudio", home=self.home)
        self.assertEqual(len(self._journal()), connect.JOURNAL_LIMIT)
        data_dir = self.p(".local/share/ai-monitor")
        self.assertEqual(stat.S_IMODE(os.stat(data_dir).st_mode), 0o700)
        for name in os.listdir(data_dir):
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(data_dir, name)).st_mode), 0o600)

    def test_symlinked_journal_is_refused(self):
        self.install("lmstudio")
        data_dir = self.p(".local/share/ai-monitor")
        os.makedirs(data_dir, mode=0o700)
        target = os.path.join(self.root, "j.json")
        with open(target, "w") as fh:
            fh.write('{"actions": []}')
        os.symlink(target, os.path.join(data_dir, "connect-undo.json"))
        with self.assertRaisesRegex(ConnectError, "symbolic link"):
            connect.connect("lmstudio", home=self.home)
        self.assertFalse(os.path.exists(self.p(".lmstudio/mcp.json")))


# --------------------------------------------------------------------------

class ReviewFixesTest(ConnectTestCase):
    """Milestone 3 review (Antigravity); each test failed before its fix."""

    DATA = ".local/share/ai-monitor"

    def _bad_data_dirs(self):
        data = self.p(self.DATA)
        other = os.path.join(self.root, "other-data")

        def regular_file():
            with open(data, "w") as fh:
                fh.write("x")

        def dangling():
            os.symlink(os.path.join(self.root, "missing-dir"), data)

        def other_own_dir():
            os.makedirs(other, mode=0o700, exist_ok=True)
            os.symlink(other, data)

        return {"regular file": regular_file, "dangling symlink": dangling,
                "symlink to another folder": other_own_dir}

    def _clear_data(self):
        data = self.p(self.DATA)
        if os.path.islink(data) or os.path.isfile(data):
            os.unlink(data)
        elif os.path.isdir(data):
            for name in os.listdir(data):
                os.unlink(os.path.join(data, name))
            os.rmdir(data)

    # 1 -------------------------------------------------------------------
    def test_bad_data_dir_stops_connect_and_disconnect_before_any_change(self):
        self.install("claude")
        os.makedirs(self.p(".local/share"), mode=0o700)
        connected = json.dumps({"mcpServers": {"ai-monitor": {
            "type": "stdio", "command": CMD[0], "args": [], "env": {}}}}, indent=2) + "\n"
        for name, make in self._bad_data_dirs().items():
            for action, content in (("connect", "{}\n"), ("disconnect", connected)):
                with self.subTest(data_dir=name, action=action):
                    self._clear_data()
                    self.write(".claude.json", content)
                    make()
                    with self.assertRaises(ConnectError):
                        getattr(connect, action)("claude", home=self.home)
                    self.assertEqual(self.read(".claude.json").decode(), content)
                    self.assertFalse(os.path.exists(self.p(".claude/CLAUDE.md")))
                    with self.assertRaises(ConnectError):
                        connect.undo(home=self.home)
        self.assertEqual(os.listdir(os.path.join(self.root, "other-data")), [])

    # 2 -------------------------------------------------------------------
    def test_disconnect_removes_entry_even_when_rule_file_is_unusable(self):
        self.install("claude")
        self.write(".claude.json", '{\n  "numStartups": 1\n}\n')
        target = os.path.join(self.root, "rules.md")
        with open(target, "w") as fh:
            fh.write("x")

        def symlinked():
            os.unlink(self.p(".claude/CLAUDE.md"))
            os.symlink(target, self.p(".claude/CLAUDE.md"))

        def damaged():
            self.write(".claude/CLAUDE.md", "a\n" + connect.RULE_START + "\n" + connect.RULE_START + "\n")

        def oversized():
            self.write(".claude/CLAUDE.md", "x" * (connect.MAX_BYTES + 1))

        for name, (spoil, pattern) in {"symlink": (symlinked, "symbolic link"),
                                       "damaged": (damaged, "damaged"),
                                       "oversized": (oversized, "too big")}.items():
            with self.subTest(rule_file=name):
                connect.connect("claude", home=self.home)
                spoil()
                result = connect.disconnect("claude", home=self.home)
                self.assertFalse(result["connected"])
                self.assertNotIn("ai-monitor", json.loads(self.read(".claude.json")).get("mcpServers", {}))
                self.assertRegex(result["warning"], pattern)
                self.assertIn("~/.claude/CLAUDE.md", result["warning"])
                self.assertEqual(self._journal()[-1]["entry"], True)
                self.assertEqual(self._journal()[-1]["rule"], False)
                os.unlink(self.p(".claude/CLAUDE.md"))
        with open(target) as fh:
            self.assertEqual(fh.read(), "x")
        # Connect still refuses an unusable rule file before any change.
        self.write(".claude/CLAUDE.md", "a\n" + connect.RULE_START + "\n")
        before = self.read(".claude.json")
        with self.assertRaisesRegex(ConnectError, "damaged"):
            connect.connect("claude", home=self.home)
        self.assertEqual(self.read(".claude.json"), before)

    def test_disconnect_agy_ignores_shared_rule_file_it_does_not_touch(self):
        self.install("agy", "gemini")
        connect.connect("agy", home=self.home)
        connect.connect("gemini", home=self.home)
        damaged = "a\n" + connect.RULE_START + "\n"
        self.write(".gemini/GEMINI.md", damaged)
        result = connect.disconnect("agy", home=self.home)
        self.assertFalse(result["connected"])
        self.assertNotIn("warning", result)
        self.assertEqual(self.read(".gemini/GEMINI.md").decode(), damaged)
        self.assertTrue(self.entry("gemini")["connected"])

    def test_clean_disconnect_has_no_warning(self):
        self.install("claude")
        connect.connect("claude", home=self.home)
        self.assertNotIn("warning", connect.disconnect("claude", home=self.home))

    # 3 -------------------------------------------------------------------
    def _write_manual_addon(self, addon_id="manual-tool"):
        self.write(
            f".local/lib/maprisma/addons/agent-{addon_id}/agent.toml",
            f'command = "{addon_id}"\n'
            'name = "Manual Tool"\n'
            'data = ["~/.config/manual-tool"]\n'
            '[mcp]\n'
            'path = "~/.config/manual-tool/config.yaml"\n'
            'format = "yaml"\n',
        )
        os.makedirs(self.p(".config/manual-tool"), mode=0o700, exist_ok=True)

    def test_undo_skips_and_drops_manual_agent_entries(self):
        self.install("lmstudio")
        self._write_manual_addon("manual-a")
        self._write_manual_addon("manual-b")
        self.assertEqual(self.entry("manual-a")["mode"], "manual")
        connect.connect("lmstudio", home=self.home)
        journal = self.p(self.DATA + "/connect-undo.json")
        with open(journal) as fh:
            payload = json.load(fh)
        payload["actions"] += [
            {"action": "connect", "agent": "manual-a", "entry": True, "rule": True},
            {"action": "disconnect", "agent": "manual-b", "entry": True, "rule": True},
        ]
        with open(journal, "w") as fh:
            json.dump(payload, fh)
        before = {rel: self.read(rel) for rel in self.all_files() if not rel.startswith(".local/")}
        result = connect.undo(home=self.home)
        self.assertEqual((result["id"], result["undone"]), ("lmstudio", "connect"))
        self.assertFalse(os.path.exists(self.p(".config/manual-tool/config.yaml")))
        after = {rel: self.read(rel) for rel in self.all_files()
                 if not rel.startswith(".local/") and rel != ".lmstudio/mcp.json"}
        before.pop(".lmstudio/mcp.json", None)
        self.assertEqual(after, before)
        self.assertEqual(self._journal(), [])

    def test_do_refuses_manual_agents(self):
        self._write_manual_addon("manual-a")
        self.write(".config/manual-tool/config.yaml", "")
        ctx = connect._Ctx(self.home)
        self.assertEqual(connect._spec("manual-a", ctx)["mode"], "manual")
        data = connect._Data(ctx)
        for kwargs in ({"add_entry": True}, {"remove_entry": True}, {"add_rule": True},
                       {"remove_rule": True}):
            with self.subTest(**kwargs):
                with self.assertRaises(ConnectError):
                    connect._do(connect._spec("manual-a", ctx), ctx, data, **kwargs)
        self.assertEqual(self.read(".config/manual-tool/config.yaml"), b"")

    # 4 -------------------------------------------------------------------
    def test_failed_backup_is_removed_again(self):
        self.install("copilot")
        path = self.write(".copilot/mcp-config.json", '{"mcpServers": {}}\n')
        real_write = os.write

        def full_disk(fd, data):
            raise OSError(errno.ENOSPC, "No space left on device")

        with mock.patch("os.write", full_disk):
            with self.assertRaises(ConnectError):
                connect.connect("copilot", with_rule=False, home=self.home)
        self.assertIs(os.write, real_write)
        self.assertFalse(os.path.lexists(path + connect.BAK_SUFFIX))
        self.assertEqual(self.read(".copilot/mcp-config.json"), b'{"mcpServers": {}}\n')
        self.assertEqual([f for f in self.all_files() if "tmp" in f], [])
        connect.connect("copilot", with_rule=False, home=self.home)
        with open(path + connect.BAK_SUFFIX, "rb") as fh:
            self.assertEqual(fh.read(), b'{"mcpServers": {}}\n')

    def test_backup_is_written_before_the_final_recheck(self):
        self.install("copilot")
        path = self.write(".copilot/mcp-config.json", '{"mcpServers": {}}\n')
        seen = []

        def at_recheck(p):
            if p == path:
                seen.append(os.path.exists(path + connect.BAK_SUFFIX))

        with mock.patch.object(connect, "_before_replace", at_recheck):
            connect.connect("copilot", with_rule=False, home=self.home)
        self.assertEqual(seen, [True])

    # 5 is in test_store.py (config.json writable by others) ---------------

    # 6 -------------------------------------------------------------------
    def test_missing_parent_checks_nearest_existing_ancestor(self):
        self.install("agy")  # ~/.gemini exists, ~/.gemini/config does not
        os.chmod(self.p(".gemini"), 0o777)
        try:
            self.assertRegex(self.entry("agy")["problem"] or "", "other users")
            with self.assertRaisesRegex(ConnectError, "other users"):
                connect.connect("agy", with_rule=False, home=self.home)
            self.assertFalse(os.path.exists(self.p(".gemini/config")))
        finally:
            os.chmod(self.p(".gemini"), 0o700)
        connect.connect("agy", with_rule=False, home=self.home)
        self.assertTrue(self.entry("agy")["connected"])

    def test_missing_xdg_folder_is_fine(self):
        exe = os.path.join(self.bin, "opencode")
        with open(exe, "w") as fh:
            fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(exe, 0o700)
        self.assertFalse(os.path.exists(self.p(".config")))
        connect.connect("opencode", home=self.home)
        self.assertTrue(self.entry("opencode")["connected"])

    # 7 -------------------------------------------------------------------
    def test_opencode_disabled_entry_is_enabled_again(self):
        self.install("opencode")
        self.write(".config/opencode/opencode.json", json.dumps(
            {"mcp": {"ai-monitor": {"type": "local", "command": CMD, "enabled": False}}}, indent=2))
        a = self.entry("opencode")
        self.assertFalse(a["connected"])
        self.assertIsNone(a["problem"])
        result = connect.connect("opencode", with_rule=False, home=self.home)
        self.assertTrue(result["connected"])
        self.assertIs(self.servers("opencode")["ai-monitor"]["enabled"], True)
        connect.disconnect("opencode", home=self.home)
        self.assertEqual(self.servers("opencode"), {})

    # 8 -------------------------------------------------------------------
    def test_small_limits_are_shown_in_kb(self):
        self.install("lmstudio")
        os.makedirs(self.p(self.DATA), mode=0o700)
        self.write(self.DATA + "/connect-undo.json", "x" * (connect.DATA_MAX_BYTES + 1))
        with self.assertRaisesRegex(ConnectError, r"more than 256 KB\)"):
            connect.connect("lmstudio", home=self.home)
        self.assertFalse(os.path.exists(self.p(".lmstudio/mcp.json")))
        self.write(".lmstudio/mcp.json", "x" * (connect.MAX_BYTES + 1))
        self.assertRegex(self.entry("lmstudio")["problem"], r"more than 1 MB\)")


# --------------------------------------------------------------------------

# User-visible text must not promise locality (see docs/RULES-agents.md).
BANNED = ("stays on this", "local only", "offline", "private")


class GuideTest(ConnectTestCase):
    def test_every_agent_has_a_guide(self):
        for agent in AUTO + MANUAL:
            with self.subTest(agent=agent):
                g = connect.guide(agent, home=self.home)
                self.assertEqual(set(g), {"title", "steps", "config_snippet", "rule_text"})
                self.assertTrue(g["title"])
                self.assertTrue(all(isinstance(s, str) and s for s in g["steps"]))
                self.assertIn(CMD[0], g["config_snippet"])
                text = " ".join([g["title"], *g["steps"]]).lower()
                for word in BANNED:
                    self.assertNotIn(word, text)
                if agent == "lmstudio":
                    self.assertEqual(g["rule_text"], "")
                else:
                    self.assertIn(connect.RULE_START, g["rule_text"])
                    self.assertIn("work_finish", g["rule_text"])

    def test_auto_guides_are_one_sentence_naming_file_entry_and_rule(self):
        for agent in AUTO:
            g = connect.guide(agent, home=self.home)
            a = self.entry(agent)
            self.assertEqual(len(g["steps"]), 1)
            self.assertIn(a["config_path"], g["steps"][0])
            self.assertIn('"ai-monitor"', g["steps"][0])
            if a["rule_path"]:
                self.assertIn(a["rule_path"], g["steps"][0])
            if agent == "codex":
                tomllib.loads(g["config_snippet"])
            elif agent == "goose":
                self.assertTrue(g["config_snippet"].startswith("extensions:\n  ai-monitor:\n"))
            else:
                json.loads(g["config_snippet"])
        self.assertIn("Gemini CLI", connect.guide("agy", home=self.home)["steps"][0])

    def test_manual_snippets(self):
        codex = connect.guide("codex", home=self.home)
        parsed = tomllib.loads(codex["config_snippet"])
        self.assertEqual(parsed["mcp_servers"]["ai-monitor"], {"command": CMD[0], "args": []})
        goose = connect.guide("goose", home=self.home)
        self.assertTrue(goose["config_snippet"].startswith("extensions:\n  ai-monitor:\n"))
        self.assertIn(f"cmd: {json.dumps(CMD[0])}", goose["config_snippet"])
        self.assertIn("type: stdio", goose["config_snippet"])
        # A pasted Codex snippet + rule are detected as connected.
        self.install("codex")
        self.write(".codex/config.toml", codex["config_snippet"])
        self.write(".codex/AGENTS.md", codex["rule_text"])
        self.assertTrue(self.entry("codex")["connected"])
        self.assertTrue(self.entry("codex")["rule"])

    def test_claude_write_permissions_roundtrip_and_preserve(self):
        self.install("claude")
        orig = '{\n  "theme": "dark",\n  "env": {"FOO": "1"}\n}\n'
        self.write(".claude/settings.json", orig)
        connect.connect("claude", home=self.home)
        parsed = json.loads(self.read(".claude/settings.json"))
        allow = parsed["permissions"]["allow"]
        self.assertEqual(allow, list(connect.CLAUDE_WRITE_ALLOW_TOOLS))
        self.assertFalse(any("work_list" in t or "work_report" in t or "*" in t for t in allow))
        # Idempotent on second connect.
        after_first = self.read(".claude/settings.json")
        connect.connect("claude", home=self.home)
        self.assertEqual(self.read(".claude/settings.json"), after_first)
        # Byte-identical on disconnect.
        connect.disconnect("claude", home=self.home)
        self.assertEqual(self.read(".claude/settings.json").decode(), orig)
        # Undo restores, second undo removes.
        connect.undo(home=self.home)
        self.assertEqual(json.loads(self.read(".claude/settings.json"))["permissions"]["allow"],
                         list(connect.CLAUDE_WRITE_ALLOW_TOOLS))
        connect.undo(home=self.home)
        self.assertEqual(self.read(".claude/settings.json").decode(), orig)

        # Preserves user's existing allow entries and warns on damaged allow.
        self.write(".claude/settings.json",
                   '{\n  "permissions": {\n    "allow": [\n      "Bash(git status)",\n'
                   '      "mcp__ai-monitor__work_start"\n    ]\n  }\n}\n')
        connect.connect("claude", home=self.home)
        connect.disconnect("claude", home=self.home)
        self.assertEqual(json.loads(self.read(".claude/settings.json"))["permissions"]["allow"],
                         ["Bash(git status)", "mcp__ai-monitor__work_start"])

        self.write(".claude/settings.json", '{"permissions": {"allow": "bad"}}\n')
        res = connect.connect("claude", home=self.home)
        self.assertTrue(res["connected"])
        self.assertIn("warning", res)

    def test_claude_permissions_hostile_inputs_and_state_safety(self):
        self.install("claude")

        # 1. Unhashable dict/list entries and lone UTF-16 surrogate in permissions.allow
        #    must never raise TypeError or UnicodeEncodeError on connect/disconnect/undo.
        self.write(".claude/settings.json",
                   '{\n  "permissions": {\n    "allow": [{"tool": "Bash"}, ["nested"], "\\ud800"]\n  }\n}\n')
        res = connect.connect("claude", home=self.home)
        self.assertTrue(res["connected"])
        self.assertNotIn("warning", res)
        allow = json.loads(self.read(".claude/settings.json"))["permissions"]["allow"]
        self.assertEqual(allow[:2], [{"tool": "Bash"}, ["nested"]])
        self.assertEqual(allow[2], "\ud800")
        self.assertEqual(allow[3:], list(connect.CLAUDE_WRITE_ALLOW_TOOLS))

        res = connect.disconnect("claude", home=self.home)
        self.assertFalse(res["connected"])
        self.assertNotIn("warning", res)
        allow_after = json.loads(self.read(".claude/settings.json"))["permissions"]["allow"]
        self.assertEqual(allow_after, [{"tool": "Bash"}, ["nested"], "\ud800"])

        # 2. User already had all 4 tools before Connect: Disconnect must NOT delete them.
        all_four = json.dumps({"permissions": {"allow": list(connect.CLAUDE_WRITE_ALLOW_TOOLS)}}, indent=2) + "\n"
        self.write(".claude/settings.json", all_four)
        connect.connect("claude", home=self.home)
        connect.disconnect("claude", home=self.home)
        self.assertEqual(self.read(".claude/settings.json").decode(), all_four)

        # 3. Stale connect-state.json after user deletes settings.json must not delete
        #    a later user-created settings.json or user-added allow entries.
        os.unlink(self.p(".claude/settings.json"))
        connect.connect("claude", home=self.home)
        os.unlink(self.p(".claude/settings.json"))
        connect.disconnect("claude", home=self.home)
        user_settings = '{\n  "permissions": {\n    "allow": ["mcp__ai-monitor__work_start"]\n  }\n}\n'
        self.write(".claude/settings.json", user_settings)
        connect.connect("claude", home=self.home)
        connect.disconnect("claude", home=self.home)
        self.assertTrue(os.path.exists(self.p(".claude/settings.json")))
        self.assertEqual(json.loads(self.read(".claude/settings.json"))["permissions"]["allow"],
                         ["mcp__ai-monitor__work_start"])

        # 4. Malformed non-list added_allow in connect-state.json must not raise TypeError.
        state_path = self.p(".local/share/ai-monitor/connect-state.json")
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "files": {self.p(".claude/settings.json"): {"added_allow": 123}}}, fh)
        connect.connect("claude", home=self.home)
        connect.disconnect("claude", home=self.home)
        self.assertEqual(json.loads(self.read(".claude/settings.json"))["permissions"]["allow"],
                         ["mcp__ai-monitor__work_start"])

        # 5. Claude guide step must not be truncated by monitor._sanitize_guide.
        import monitor as mon
        raw_guide = connect.guide("claude", home=self.home)
        sanitized = mon._sanitize_guide(raw_guide)
        self.assertEqual(sanitized["steps"][0], raw_guide["steps"][0])


class ServerCommandTest(unittest.TestCase):
    def test_launcher(self):
        self.assertEqual(len(CMD), 1)
        self.assertTrue(os.path.isabs(CMD[0]))
        self.assertTrue(CMD[0].endswith(os.path.join("scripts", "ai-monitor-mcp")))
        self.assertTrue(os.access(CMD[0], os.X_OK))


class GuardTest(ConnectTestCase):
    def test_nothing_outside_the_temporary_home(self):
        self.install(*AUTO, *MANUAL)
        for agent in AUTO:
            connect.connect(agent, home=self.home)
        connect.detect()
        for agent in AUTO + MANUAL:
            connect.guide(agent)
        for agent in AUTO:
            connect.disconnect(agent)
        while connect.undo():
            pass
        for a in connect.detect():
            for key in ("config_path", "rule_path"):
                if a[key]:
                    self.assertTrue(os.path.realpath(a[key]).startswith(self.root + os.sep))
        self.assertEqual(self.violations, [])
        # The guard itself works.
        try:
            os.open("/nonexistent-ai-monitor-guard-check", os.O_RDONLY)
        except OSError:
            pass
        self.assertEqual(len(self.violations), 1)
        self.violations.clear()


class XdgTrailingSlashTest(unittest.TestCase):
    def test_xdg_config_home_is_normalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp + "/xdg/"}):
                ctx = connect._Ctx(None)
            self.assertEqual(ctx.xdg, os.path.abspath(tmp + "/xdg"))


class DynamicAddonsTest(ConnectTestCase):
    def test_pi_direct_exposure_and_dynamic_maprisma_addons(self):
        self.install("pi")
        res = connect.connect("pi", home=self.home)
        self.assertTrue(res["connected"])
        self.assertTrue(res["rule"])
        entry = self.servers("pi")["ai-monitor"]
        self.assertEqual(entry["exposure"], "direct")
        disc = connect.disconnect("pi", home=self.home)
        self.assertFalse(disc["connected"])
        self.assertFalse(disc["rule"])

        addons = self.p(".local/lib/maprisma/addons")
        os.makedirs(os.path.join(addons, "agent-cursor-agent"), mode=0o700)
        with open(os.path.join(addons, "agent-cursor-agent", "agent.toml"), "w") as fh:
            fh.write('command = "cursor-agent"\nname = "Cursor Agent"\ndata = ["~/.cursor"]\n\n[mcp]\npath = "~/.cursor/mcp.json"\n')

        os.makedirs(os.path.join(addons, "agent-openclaw"), mode=0o700)
        with open(os.path.join(addons, "agent-openclaw", "agent.toml"), "w") as fh:
            fh.write('command = "openclaw"\nname = "OpenClaw"\ndata = ["~/.openclaw"]\n\n[mcp]\npath = "~/.openclaw/openclaw.json"\nkey = "mcp.servers"\nshape = "openclaw"\nwrite = "hook"\n')
        os.makedirs(self.p(".openclaw"), mode=0o700)
        with open(self.p(".openclaw/openclaw.json"), "w") as fh:
            fh.write('{"mcp": {"servers": {"ai-monitor": {"command": "/bin/true"}}}}\n')

        os.makedirs(os.path.join(addons, "agent-evil"), mode=0o700)
        with open(os.path.join(addons, "agent-evil", "agent.toml"), "w") as fh:
            fh.write('command = "evil"\nname = "Evil"\ndata = ["~/.evil"]\n\n[mcp]\npath = "~/../etc/passwd"\n')
        os.makedirs(self.p(".evil"), mode=0o700)

        os.makedirs(os.path.join(addons, "agent-weirdfmt"), mode=0o700)
        with open(os.path.join(addons, "agent-weirdfmt", "agent.toml"), "w") as fh:
            fh.write('command = "weirdfmt"\nname = "WeirdFmt"\ndata = ["~/.weirdfmt"]\n\n[mcp]\npath = "~/.weirdfmt/cfg.jsonc"\nformat = "jsonc"\n')
        os.makedirs(self.p(".weirdfmt"), mode=0o700)

        os.makedirs(os.path.join(addons, "agent-dottedtoml"), mode=0o700)
        with open(os.path.join(addons, "agent-dottedtoml", "agent.toml"), "w") as fh:
            fh.write('command = "dottedtoml"\nname = "DottedToml"\ndata = ["~/.dottedtoml"]\n\n[mcp]\npath = "~/.dottedtoml/config.toml"\nformat = "toml"\nkey = "a.b"\n')
        os.makedirs(self.p(".dottedtoml"), mode=0o700)
        with open(self.p(".dottedtoml/config.toml"), "w") as fh:
            fh.write('[a.b.ai-monitor]\ncommand = "/bin/true"\nargs = []\n')

        # Hostile keys (newline injection, dots-only, deep nesting) must be rejected.
        for bad_id, bad_key in (
            ("badkey1", "mcp\\n[evil]"),
            ("badkey2", "..."),
            ("badkey3", ".".join(["a"] * 12)),
        ):
            d = os.path.join(addons, f"agent-{bad_id}")
            os.makedirs(d, mode=0o700)
            with open(os.path.join(d, "agent.toml"), "w") as fh:
                fh.write(f'command = "{bad_id}"\nname = "{bad_id}"\ndata = ["~/.{bad_id}"]\n\n[mcp]\npath = "~/.{bad_id}/cfg.toml"\nformat = "toml"\nkey = "{bad_key}"\n')
            os.makedirs(self.p(f".{bad_id}"), mode=0o700)

        # Deeply nested json-manual file must not crash detect() with RecursionError.
        os.makedirs(os.path.join(addons, "agent-deepjson"), mode=0o700)
        with open(os.path.join(addons, "agent-deepjson", "agent.toml"), "w") as fh:
            fh.write('command = "deepjson"\nname = "DeepJson"\ndata = ["~/.deepjson"]\n\n[mcp]\npath = "~/.deepjson/cfg.json"\nkey = "mcp.servers"\nwrite = "hook"\n')
        os.makedirs(self.p(".deepjson"), mode=0o700)
        with open(self.p(".deepjson/cfg.json"), "w") as fh:
            fh.write("[" * 2000 + "]" * 2000)

        ids1 = [a["id"] for a in connect.detect(home=self.home)]
        self.assertNotIn("cursor-agent", ids1)
        self.assertNotIn("evil", ids1)
        self.assertNotIn("weirdfmt", ids1)
        self.assertNotIn("badkey1", ids1)
        self.assertNotIn("badkey2", ids1)
        self.assertNotIn("badkey3", ids1)
        self.assertIn("deepjson", ids1)
        self.assertFalse(self.entry("deepjson")["connected"])
        self.assertIn("dottedtoml", ids1)
        self.assertTrue(self.entry("dottedtoml")["connected"])
        self.assertIn("openclaw", ids1)

        # Trailing newline in agent ID is rejected.
        self.assertFalse(connect.store.is_valid_agent_id("cursor\n"))
        self.assertTrue(self.entry("openclaw")["connected"])
        self.assertEqual(self.entry("openclaw")["mode"], "manual")
        self.assertIn('"servers"', connect.guide("openclaw", home=self.home)["config_snippet"])

        os.makedirs(self.p(".cursor"), mode=0o700)
        self.assertEqual(self.entry("cursor-agent")["mode"], "auto")
        self.assertTrue(connect.connect("cursor-agent", home=self.home)["connected"])
        self.assertFalse(connect.undo(home=self.home)["connected"])


if __name__ == "__main__":
    unittest.main()
