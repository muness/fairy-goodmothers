"""Checks on install/: the downloadable installers committed to this private repository.

- The committed .mcpb is byte-identical to a fresh build of the current sources (so it is never stale).
- SHA256SUMS matches every file and lists exactly the three installers.
- The recipe file is only the reviewed Google Photos adapter with its two read-only recipes.
- Nothing in the folder (including inside the zips) holds album/photo IDs, share keys, local paths or emails.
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
    def test_exactly_one_of_each_installer(self):
        kinds = [p.suffix for p in installers()]
        self.assertEqual(sorted(kinds), [".json", ".mcpb", ".zip"], [p.name for p in installers()])
        self.assertTrue((INSTALL / "README.md").is_file())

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

    def test_recipe_file_is_only_the_reviewed_google_photos_adapter(self):
        bundle = json.loads(next(p for p in installers() if p.suffix == ".json").read_text())
        self.assertEqual([a["id"] for a in bundle["adapters"]], ["google-photos"])
        self.assertEqual(bundle.get("workflows", []), [])
        adapter = bundle["adapters"][0]
        self.assertEqual(adapter["origin"], "https://photos.google.com")
        self.assertEqual(adapter["paths"], ["/share/"])
        recipes = {r["id"]: r for r in adapter["recipes"]}
        self.assertEqual(sorted(recipes), ["fetch-shared-album-photo", "list-shared-album-photos"])
        for recipe in recipes.values():
            self.assertEqual(recipe["effect"], "read")
        self.assertEqual(recipes["fetch-shared-album-photo"]["inputs"], {"photo-url": {"type": "string",
                                                                                       "required": True}})
        self.assertEqual([s["op"] for s in recipes["fetch-shared-album-photo"]["steps"]], ["readImage"])
        self.assertEqual(set(adapter["media"]["origins"]), {"https://photos.fife.usercontent.google.com",
                                                            "https://lh3.googleusercontent.com"})

    def test_browser_extension_zip(self):
        archive = zipfile.ZipFile(next(p for p in installers() if p.suffix == ".zip"))
        manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(manifest["name"], "Browser Recipes")
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertIn("nativeMessaging", manifest["permissions"])
        self.assertFalse([n for n in archive.namelist() if n.startswith(("/", "..")) or "/../" in n])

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
