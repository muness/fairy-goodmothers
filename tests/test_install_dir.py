"""Checks on install/: the downloadable installers committed to this private repository.

- The committed .mcpb is byte-identical to a fresh build of the current sources (so it is never stale).
- SHA256SUMS matches the installer.
- The volunteer path has only the Claude extension: no browser extension ZIP or recipe JSON (Chrome Web Store only).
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
    def test_only_the_claude_extension_is_offered(self):
        self.assertEqual([p.suffix for p in installers()], [".mcpb"], [p.name for p in installers()])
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

    def test_mcpb_matches_a_fresh_build(self):
        committed = next(p for p in installers() if p.suffix == ".mcpb")
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run([sys.executable, str(ROOT / "desktop" / "build-mcpb"), "--no-validate",
                                   "--out", tmp], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            fresh = Path(json.loads(done.stdout)["file"])
            self.assertEqual(fresh.name, committed.name, "version changed: rebuild into install/")
            self.assertEqual(fresh.read_bytes(), committed.read_bytes(),
                             "install/ .mcpb is stale: run python3 desktop/build-mcpb --out install")

    def test_bundle_carries_the_connection_program_and_store_identity(self):
        bundle = zipfile.ZipFile(next(p for p in installers() if p.suffix == ".mcpb"))
        names = set(bundle.namelist())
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
                        scan(f"{path.name}:{entry}", archive.read(entry))
            else:
                scan(path.name, data)


if __name__ == "__main__":
    unittest.main()
