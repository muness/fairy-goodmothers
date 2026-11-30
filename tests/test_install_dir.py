"""Checks on install/: the downloadable installers committed to this private repository.

- The committed .mcpb (Claude Desktop) and plugin .zip (Cowork) are byte-identical to fresh builds of the current
  sources (so they are never stale).
- SHA256SUMS matches the installers.
- The volunteer path has only Claude-side installers: no browser extension ZIP or recipe JSON (Chrome Web Store only).
- The plugin ZIP is one Cowork accepts: .claude-plugin/plugin.json at its root, no top-level bin/, Apache-2.0.
- Nothing in the folder (including inside the .mcpb) holds album/photo IDs, share keys, local paths or emails.
"""
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "install"
PRIVATE_PATTERNS = re.compile(
    r"AF1Qip|[?&]key=[A-Za-z0-9_-]{8,}|/home/[a-z]|/Users/[A-Za-z]|/Volumes/|"
    r"[A-Za-z0-9._%+-]+@(?:gmail|googlemail|yahoo|icloud|outlook|hotmail)\.com", re.I)


def installers():
    return sorted(p for p in INSTALL.iterdir() if p.suffix in (".mcpb", ".zip", ".json"))


class InstallDirTest(unittest.TestCase):
    def test_only_claude_installers_are_offered(self):
        names = [p.name for p in installers()]
        self.assertEqual(len(names), 2, names)
        self.assertRegex(names[0], r"^fairy-goodmothers-\d+\.\d+\.\d+\.mcpb$")
        self.assertRegex(names[1], r"^fairy-goodmothers-plugin-\d+\.\d+\.\d+\.zip$")
        self.assertEqual(sorted(p.name for p in INSTALL.iterdir()),
                         sorted(["README.md", "SHA256SUMS"] + [p.name for p in installers()]))
        guide = (INSTALL / "README.md").read_text()
        for banned in ("Load unpacked", "pipx", "Installed library"):
            self.assertNotIn(f"choose {banned}", guide)
        self.assertNotIn("browser-recipes install", guide)

    def test_checksums(self):
        listed = {}
        for line in (INSTALL / "SHA256SUMS").read_text().splitlines():
            digest, name = line.split(maxsplit=1)
            listed[name.lstrip("*")] = digest
        self.assertEqual(sorted(listed), sorted(p.name for p in installers()))
        for name, digest in listed.items():
            self.assertEqual(hashlib.sha256((INSTALL / name).read_bytes()).hexdigest(), digest, name)

    def assert_matches_fresh_build(self, builder, suffix):
        committed = next(p for p in installers() if p.suffix == suffix)
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run([sys.executable, str(ROOT / builder), "--no-validate", "--out", tmp],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            fresh = Path(json.loads(done.stdout)["file"])
            self.assertEqual(fresh.name, committed.name, "version changed: rebuild into install/")
            self.assertEqual(fresh.read_bytes(), committed.read_bytes(),
                             f"install/{committed.name} is stale: run python3 {builder} --out install")

    def test_marketplace_installs_a_fresh_build_of_the_plugin(self):
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
        self.assertEqual(market["name"], "fairy-goodmothers")
        self.assertEqual([p["name"] for p in market["plugins"]], ["fairy-goodmothers"])
        source = market["plugins"][0]["source"]
        self.assertTrue(source.startswith("./") and ".." not in source, source)
        committed = ROOT / source
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "tree"
            done = subprocess.run([sys.executable, str(ROOT / "plugin" / "build-plugin"), "--no-validate",
                                   "--out", tmp, "--tree", str(tree)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            listing = lambda root: sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
            self.assertEqual(listing(committed), listing(tree),
                             f"{source} is stale: run python3 plugin/build-plugin --out install --tree {source[2:]}")
            for name in listing(tree):
                fresh, kept = tree / name, committed / name
                self.assertEqual(kept.read_bytes(), fresh.read_bytes(), f"{source}/{name} is stale")
                self.assertEqual(kept.stat().st_mode & 0o111 != 0, fresh.stat().st_mode & 0o111 != 0, name)
        for path in committed.rglob("*"):
            if path.is_file():
                self.assertIsNone(PRIVATE_PATTERNS.search(path.read_bytes().decode("utf-8", "replace")), path)

    def test_mcpb_matches_a_fresh_build(self):
        self.assert_matches_fresh_build("desktop/build-mcpb", ".mcpb")

    def test_plugin_zip_matches_a_fresh_build(self):
        self.assert_matches_fresh_build("plugin/build-plugin", ".zip")

    def test_plugin_zip_is_one_cowork_accepts(self):
        bundle = zipfile.ZipFile(next(p for p in installers() if p.suffix == ".zip"))
        names = bundle.namelist()
        self.assertEqual([n for n in names if n.endswith("plugin.json")], [".claude-plugin/plugin.json"])
        self.assertFalse([n for n in names if n.split("/")[0] == "bin"], "Cowork refuses a top-level bin/")
        self.assertNotIn("manifest.json", names, "no Desktop or browser extension manifest inside the plugin")
        manifest = json.loads(bundle.read(".claude-plugin/plugin.json"))
        self.assertEqual(manifest["license"], "Apache-2.0")
        self.assertIn("Apache License", bundle.read("LICENSE").decode())
        self.assertEqual(manifest["mcpServers"], "./fairy-goodmothers.mcpb")
        for name in ("skills/inventory/SKILL.md", "skills/get-started/SKILL.md", "agents/photo-reader.md",
                     "fairy-goodmothers.mcpb"):
            self.assertIn(name, names)
        inner = zipfile.ZipFile(io.BytesIO(bundle.read("fairy-goodmothers.mcpb")))
        self.assertEqual(json.loads(inner.read("store-identity.json")),
                         json.loads((ROOT / "desktop" / "store-identity.json").read_text()))

    def test_bundle_carries_the_connection_program_and_store_identity(self):
        bundle = zipfile.ZipFile(next(p for p in installers() if p.suffix == ".mcpb"))
        names = set(bundle.namelist())
        manifest = json.loads(bundle.read("manifest.json"))
        self.assertEqual(manifest["license"], "Apache-2.0")
        # Claude provides Python for a "uv" server: the volunteer installs nothing.
        self.assertEqual((manifest["manifest_version"], manifest["server"]["type"]), ("0.4", "uv"))
        self.assertIn("pyproject.toml", names)
        for name in ("store-identity.json", "server/vendor/browser_recipes/browser_recipes.py",
                     "server/vendor/browser_recipes/bridge_transport.py", "server/vendor/browser_recipes/LICENSE",
                     "server/fgm/onboarding.py"):
            self.assertIn(name, names)
        ident = json.loads(bundle.read("store-identity.json"))
        self.assertEqual(ident, json.loads((ROOT / "desktop" / "store-identity.json").read_text()))
        if ident["chrome_web_store_id"] is not None:  # only a store-issued ID: 32 letters a-p, never a wildcard
            self.assertRegex(ident["chrome_web_store_id"], r"^[a-p]{32}$")

    def test_no_private_data_anywhere(self):
        def scan(name, data):
            text = data.decode("utf-8", errors="ignore")
            match = PRIVATE_PATTERNS.search(text)
            self.assertIsNone(match, f"{name}: {match.group(0) if match else ''}")

        for path in sorted(INSTALL.iterdir()):
            data = path.read_bytes()
            if path.suffix in (".mcpb", ".zip"):
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    for entry in archive.namelist():
                        content = archive.read(entry)
                        if entry.endswith(".mcpb"):  # the plugin's server bundle: look inside it too
                            with zipfile.ZipFile(io.BytesIO(content)) as inner:
                                for name in inner.namelist():
                                    scan(f"{path.name}:{entry}:{name}", inner.read(name))
                        else:
                            scan(f"{path.name}:{entry}", content)
            else:
                scan(path.name, data)


if __name__ == "__main__":
    unittest.main()
