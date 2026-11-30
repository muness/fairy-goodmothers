"""Build the Claude plugin (Cowork / Claude Code), unpack it and its server bundle, and run the server the way
Claude Code would: the bundle's start command for this platform (sh, or PowerShell on Windows), which runs the
server through uv on a Python uv manages. Synthetic data only.
"""
import json
import os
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
        cls.server = cls.tmp / "mcpb" / "fairy-goodmothers"
        with zipfile.ZipFile(cls.installed / "fairy-goodmothers.mcpb") as archive:
            archive.extractall(cls.server)
        cls.server_manifest = json.loads((cls.server / "manifest.json").read_text())

    def launch(self, data_dir, extra_env=None):
        """Start the server with the bundle's command for this platform, as Claude Code does."""
        config = dict(self.server_manifest["server"]["mcp_config"])
        if sys.platform == "win32":
            config.update(config["platform_overrides"]["win32"])
        args = [substitute(a, {"__dirname": str(self.server)}) for a in config["args"]]
        env = {**config.get("env", {}), "FGM_DATA_DIR": str(data_dir), **(extra_env or {})}
        client = McpStdioClient(env=env, command=[config["command"]] + args)
        self.addCleanup(client.close)
        return client

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_layout_has_skills_agent_server_bundle_and_no_private_files(self):
        names = set(zipfile.ZipFile(self.bundle).namelist())
        for name in (".claude-plugin/plugin.json", "README.md", "LICENSE", "fairy-goodmothers.mcpb",
                     "skills/inventory/SKILL.md", "skills/update-sheet/SKILL.md", "skills/get-started/SKILL.md",
                     "agents/photo-reader.md"):
            self.assertIn(name, names)
        inner = set(zipfile.ZipFile(self.installed / "fairy-goodmothers.mcpb").namelist())
        for name in ("manifest.json", "store-identity.json", "server/start.sh", "server/start.ps1",
                     "server/fgm_server.py", "server/incremental_state.py", "server/enrichment.py",
                     "server/fgm/tools.py", "server/vendor/browser_recipes/browser-recipes"):
            self.assertIn(name, inner)
        self.assertNotIn("manifest.json", names, "the Desktop manifest belongs only in the .mcpb")
        self.assertFalse([n for n in names if "private" in n or n.endswith((".csv", ".xlsx", ".sqlite3", ".pyc"))])
        self.assertFalse([n for n in names if "neo_album" in n], "no bulk album download in the plugin")

    def test_manifest_matches_the_desktop_extension(self):
        desktop = json.loads((ROOT / "desktop" / "manifest.json").read_text())
        self.assertEqual(self.manifest["name"], "fairy-goodmothers")
        self.assertEqual(self.manifest["version"], desktop["version"])
        self.assertEqual(self.manifest["mcpServers"], "./fairy-goodmothers.mcpb")
        server = self.server_manifest["server"]
        # Claude Code accepts python, node or binary here (not uv), so the starter script does uv's job.
        self.assertEqual(server["type"], "binary")
        self.assertEqual((server["mcp_config"]["command"], server["mcp_config"]["args"]),
                         ("/bin/sh", ["${__dirname}/server/start.sh"]))
        windows = server["mcp_config"]["platform_overrides"]["win32"]
        self.assertEqual((windows["command"], windows["args"][-2:]), ("powershell.exe", ["-File", "${__dirname}/server/start.ps1"]))
        self.assertEqual(self.server_manifest["version"], desktop["version"])
        self.assertEqual([t["name"] for t in self.server_manifest["tools"]], [t["name"] for t in desktop["tools"]])
        for script in ("start.sh", "start.ps1"):
            text = (self.server / "server" / script).read_text()
            self.assertIn("only-managed", text, "uv must never pick a system or Microsoft Store Python")
            self.assertIn("0.9.7", text)
        windows_starter = (self.server / "server" / "start.ps1").read_text()
        self.assertIn("UV_PYTHON_INSTALL_DIR", windows_starter, "Python outside AppData, where Chrome can start it")
        self.assertNotIn("LOCALAPPDATA", windows_starter)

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

    @unittest.skipUnless(sys.platform == "win32" or shutil.which("uv"), "needs uv on PATH (Windows downloads it)")
    def test_installed_server_runs_one_photo_end_to_end(self):
        data = self.tmp / "inventory-p"
        extra = {"BROWSER_RECIPES_BIN": str(FAKE_BRIDGE), "FAKE_BRIDGE_FIXTURE": str(FIXTURES / "mcp-account-album.json"),
                 "FAKE_BRIDGE_LOG": str(self.tmp / "plugin-bridge.log")}
        if sys.platform == "win32":
            # Like a volunteer's PC: no uv anywhere, so the starter downloads it (checksum-checked) into a fresh
            # LOCALAPPDATA, and uv gets its own Python.
            extra["LOCALAPPDATA"] = str(self.tmp / "AppData" / "Local")
            extra["USERPROFILE"] = str(self.tmp / "profile")  # where the starter keeps uv and its Python
            extra["PATH"] = os.pathsep.join(p for p in os.environ["PATH"].split(os.pathsep)
                                            if p and not os.path.exists(os.path.join(p, "uv.exe")))
        client = self.launch(data, extra)
        init = client.initialize()
        self.assertEqual(init["serverInfo"]["version"], self.manifest["version"])
        setup = client.call("check_setup")["structuredContent"]
        self.assertEqual(setup["inventory_folder"], str(data))
        synced = client.call("sync_album", {"album_link": ALBUM})
        self.assertFalse(synced["isError"], text_of(synced))
        shown = client.call("view_photo", {"position": 1})
        self.assertFalse(shown["isError"], text_of(shown))
        self.assertEqual(len(images_of(shown)), 1)
