"""Build the Claude plugin (Cowork / Claude Code), unpack it, and run its server the way Claude would: the
plugin.json mcpServers command with ${CLAUDE_PLUGIN_ROOT} and ${user_config.*} substituted. Synthetic data only.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from mcp_support import FAKE_BRIDGE, FIXTURES, ROOT, McpStdioClient, images_of, text_of

BUILD = ROOT / "plugin" / "build-plugin"
ALBUM = "https://photos.google.com/share/SYNTH-ALBUM-B"
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def substitute(value, variables):
    return re.sub(r"\$\{([^}]+)\}", lambda m: variables.get(m.group(1), m.group(0)), value)


def frontmatter(path):
    match = FRONTMATTER.match(path.read_text(encoding="utf-8"))
    assert match, f"{path} has no YAML frontmatter"
    return dict(line.split(":", 1) for line in match.group(1).splitlines() if ":" in line and not line.startswith(" "))


class PluginBundleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        done = subprocess.run([sys.executable, str(BUILD), "--no-validate", "--out", str(cls.tmp / "dist")],
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        cls.bundle = Path(json.loads(done.stdout)["file"])
        cls.installed = cls.tmp / "plugins" / "cache" / "fairy-goodmothers"
        with zipfile.ZipFile(cls.bundle) as archive:
            archive.extractall(cls.installed)
        cls.manifest = json.loads((cls.installed / ".claude-plugin" / "plugin.json").read_text())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_layout_is_skills_and_agent_only_with_no_private_files(self):
        names = set(zipfile.ZipFile(self.bundle).namelist())
        for name in (".claude-plugin/plugin.json", "README.md", "LICENSE",
                     "skills/inventory/SKILL.md", "skills/update-sheet/SKILL.md", "skills/get-started/SKILL.md",
                     "agents/photo-reader.md"):
            self.assertIn(name, names)
        self.assertFalse([n for n in names if n.startswith("server/") or n.endswith(".mcpb")],
                         "the tools come from the Desktop extension, not the plugin")
        self.assertNotIn("manifest.json", names, "the Desktop manifest belongs only in the .mcpb")
        self.assertFalse([n for n in names if "private" in n or n.endswith((".csv", ".xlsx", ".sqlite3", ".pyc"))])
        self.assertFalse([n for n in names if "neo_album" in n], "no bulk album download in the plugin")

    def test_manifest_matches_the_desktop_extension(self):
        desktop = json.loads((ROOT / "desktop" / "manifest.json").read_text())
        self.assertEqual(self.manifest["name"], "fairy-goodmothers")
        self.assertEqual(self.manifest["version"], desktop["version"])
        self.assertNotIn("mcpServers", self.manifest, "a plugin can't carry a uv server; the extension provides it")
        self.assertEqual(desktop["server"]["type"], "uv")

    def test_skills_and_agent_have_names_and_trigger_descriptions(self):
        for skill in ("get-started", "inventory", "update-sheet"):
            meta = frontmatter(self.installed / "skills" / skill / "SKILL.md")
            self.assertEqual(meta["name"].strip(), skill)
            self.assertGreater(len(meta["description"].strip()), 60)
        agent = frontmatter(self.installed / "agents" / "photo-reader.md")
        self.assertEqual(agent["name"].strip(), "photo-reader")
        sheet = frontmatter(self.installed / "skills" / "update-sheet" / "SKILL.md")
        self.assertEqual((sheet["context"].strip(), sheet["model"].strip()), ("fork", "sonnet"))

    def test_skills_name_only_tools_the_server_has(self):
        sys.path.insert(0, str(ROOT / "desktop" / "server"))
        from fgm import intake
        from fgm.tools import TOOLS
        known = {t.name for t in TOOLS}
        columns = set(intake.BASE_COLUMNS) | set(intake.DETAIL_COLUMNS)
        mentioned = set()
        for path in list((self.installed / "skills").rglob("*.md")) + list((self.installed / "agents").glob("*.md")):
            mentioned |= set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", path.read_text(encoding="utf-8")))
        tool_like = {m for m in mentioned if m.split("_")[0] in {"sync", "list", "view", "save", "review", "build",
                                                                   "check", "connect", "sheet"}}
        self.assertEqual(tool_like - known - columns, set())

    def test_get_started_names_only_real_setup_stages(self):
        source = (ROOT / "desktop" / "server" / "fgm" / "onboarding.py").read_text(encoding="utf-8")
        source += (ROOT / "desktop" / "server" / "fgm" / "tools.py").read_text(encoding="utf-8")
        skill = (self.installed / "skills" / "get-started" / "SKILL.md").read_text(encoding="utf-8")
        stages = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", skill)) - {"check_setup", "connect_browser"}
        self.assertTrue(stages)
        for stage in stages:
            self.assertIn(f'"{stage}"', source, f"get-started names a stage the server never reports: {stage}")
        self.assertIn('"ready"', source)

