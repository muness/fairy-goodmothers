"""Build the Claude Desktop extension (.mcpb), unpack it, and run the server the way Claude Desktop would:
the manifest's command and args with ${__dirname} and ${user_config.*} substituted. Synthetic data only.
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

BUILD = ROOT / "desktop" / "build-mcpb"
ALBUM = "https://photos.google.com/share/SYNTH-ALBUM-B"


def substitute(value, variables):
    return re.sub(r"\$\{([^}]+)\}", lambda m: variables.get(m.group(1), m.group(0)), value)


class BundleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        done = subprocess.run([sys.executable, str(BUILD), "--no-validate", "--out", str(cls.tmp / "dist")],
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        cls.bundle = Path(json.loads(done.stdout)["file"])
        cls.installed = cls.tmp / "Claude Extensions" / "fairy-goodmothers"
        with zipfile.ZipFile(cls.bundle) as archive:
            archive.extractall(cls.installed)
        cls.manifest = json.loads((cls.installed / "manifest.json").read_text())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def launch(self, data_dir, extra_env=None):
        config = self.manifest["server"]["mcp_config"]
        # ${HOME} as Claude fills it in; uv keeps its Python under it (outside AppData, for a packaged Claude).
        variables = {"__dirname": str(self.installed), "user_config.inventory_folder": str(data_dir),
                     "HOME": str(Path.home())}
        args = [substitute(a, variables) for a in config["args"]]
        if config["command"] == "uv" and not shutil.which("uv"):
            # What Claude's uv runtime ends up running: the entry point on a Python 3.9+.
            command = [sys.executable, str(self.installed / self.manifest["server"]["entry_point"])]
        else:
            command = [shutil.which(config["command"]) or config["command"]] + args
        env = {k: substitute(v, variables) for k, v in config["env"].items()}
        env.update(extra_env or {})
        client = McpStdioClient(env=env, command=command)
        self.addCleanup(client.close)
        return client

    def test_bundle_layout_and_manifest(self):
        names = set(zipfile.ZipFile(self.bundle).namelist())
        self.assertIn("manifest.json", names)
        for name in ("server/fgm_server.py", "server/incremental_state.py", "server/enrichment.py",
                     "server/fgm/mcp.py", "server/fgm/intake.py"):
            self.assertIn(name, names)
        self.assertFalse([n for n in names if "private" in n or n.endswith((".csv", ".sqlite3", ".pyc"))])
        self.assertFalse([n for n in names if "neo_album" in n], "no bulk album download in the extension")
        self.assertEqual(self.manifest["server"]["type"], "uv")
        self.assertEqual(self.manifest["server"]["mcp_config"]["args"],
                         ["run", "--directory", "${__dirname}", "server/fgm_server.py"])
        self.assertIn("pyproject.toml", names)
        self.assertEqual(self.manifest["server"]["entry_point"], "server/fgm_server.py")
        self.assertEqual(self.manifest["user_config"]["inventory_folder"]["default"], "${DOCUMENTS}/Fairy Goodmothers")
        self.assertEqual(self.manifest["license"], "Apache-2.0")  # same as the repository's LICENSE

    def test_installed_server_lists_the_manifest_tools_and_is_ready(self):
        data = self.tmp / "inventory-a"
        client = self.launch(data)
        init = client.initialize()
        self.assertEqual(init["serverInfo"]["version"], self.manifest["version"])
        tools = [t["name"] for t in client.request("tools/list")["result"]["tools"]]
        self.assertEqual(tools, [t["name"] for t in self.manifest["tools"]])
        setup = client.call("check_setup")["structuredContent"]
        self.assertEqual(setup["inventory_folder"], str(data))
        self.assertEqual(setup["progress_tracker"], "ready")
        self.assertTrue(setup["retailer_lookup"].startswith("ready"))

    def test_installed_server_runs_one_photo_end_to_end(self):
        data = self.tmp / "inventory-b"
        client = self.launch(data, {"BROWSER_RECIPES_BIN": str(FAKE_BRIDGE), "FAKE_BRIDGE_FIXTURE": str(FIXTURES / "mcp-account-album.json"),
                                    "FAKE_BRIDGE_LOG": str(self.tmp / "bundle-bridge.log")})
        client.initialize()
        synced = client.call("sync_album", {"album_link": ALBUM})
        self.assertFalse(synced["isError"], text_of(synced))
        shown = client.call("view_photo", {"position": 1})
        self.assertFalse(shown["isError"], text_of(shown))
        self.assertEqual(len(images_of(shown)), 1)
        saved = client.call("save_observation", {"position": 1, "photo_type": "both_tags", "decision": "item", "inventory_number": "7001",
                                                 "role": "tag", "association": "confirmed"})
        self.assertFalse(saved["isError"], text_of(saved))
        built = client.call("build_inventory_csv", {"enrich": False})
        self.assertFalse(built["isError"], text_of(built))
        # resolve(): on Windows the temp folder may be a short name (RUNNER~1) and the server reports the long one.
        built_file, folder = Path(built["structuredContent"]["file"]).resolve(), data.resolve()
        self.assertTrue(built_file.is_relative_to(folder) if hasattr(Path, "is_relative_to") else str(folder) in str(built_file))
        self.assertTrue((data / "intake.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
