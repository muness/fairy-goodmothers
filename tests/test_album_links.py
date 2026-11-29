"""Smoke tests: run ./album-links end to end against a fake bridge and synthetic fixtures."""
import csv
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "album-links"
FAKE = ROOT / "tests" / "fake-browser-recipes"
FIXTURES = ROOT / "tests" / "fixtures"
ALBUM_A = "SYNTHETIC-ALBUM-A"


def photo(n):
    return f"https://photos.google.com/share/{ALBUM_A}/photo/SYNTHETIC-PHOTO-{n}?key=synthetic-key-a"


class AlbumLinksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.out = self.tmp / "private" / "album.csv"
        self.log = self.tmp / "bridge.log"

    def run_cli(self, fixture, *args):
        env = {**os.environ, "FAKE_BRIDGE_FIXTURE": str(FIXTURES / fixture), "FAKE_BRIDGE_LOG": str(self.log)}
        return subprocess.run([sys.executable, str(CLI), "--bridge", str(FAKE), *args],
                              capture_output=True, text=True, env=env)

    def rows(self):
        with open(self.out, newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    def bridge_calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_tab_preserves_page_order_and_drops_repeats(self):
        done = self.run_cli("album-first-load.json", "--tab", "101", "--out", str(self.out))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([r["photo_link"] for r in self.rows()], [photo("A7"), photo("A2"), photo("A5")])
        self.assertEqual([r["position"] for r in self.rows()], ["1", "2", "3"])
        self.assertEqual(self.rows()[0]["label"], "Photo - Portrait - Jan 2, 2026, 10:07:00 AM")
        self.assertEqual(list(self.rows()[0]), ["position", "photo_link", "label"])
        self.assertEqual(self.bridge_calls(), [{"command": "run", "args": {
            "tabId": 101, "adapterId": "google-photos", "recipeId": "list-shared-album-photos", "inputs": {}}}])

    def test_links_stay_out_of_stdout_and_file_is_private(self):
        done = self.run_cli("album-first-load.json", "--tab", "101", "--out", str(self.out))
        self.assertNotIn("photos.google.com", done.stdout)
        self.assertEqual(json.loads(done.stdout)["rows"], 3)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.out.parent.stat().st_mode), 0o700)

    def test_print_flag_shows_rows(self):
        done = self.run_cli("album-first-load.json", "--tab", "101", "--out", str(self.out), "--print")
        self.assertEqual([p["photo_link"] for p in json.loads(done.stdout)["photos"]],
                         [photo("A7"), photo("A2"), photo("A5")])

    def test_album_id_finds_the_matching_tab(self):
        done = self.run_cli("album-first-load.json", "--album", ALBUM_A, "--out", str(self.out))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["tab"], 101)
        self.assertEqual(len(self.rows()), 3)

    def test_pasted_share_link_uses_only_the_album_id(self):
        link = f"https://photos.google.com/share/{ALBUM_A}?key=synthetic-share-key"
        done = self.run_cli("album-first-load.json", "--album", link, "--out", str(self.out))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["album"], ALBUM_A)
        self.assertNotIn("synthetic-share-key", done.stdout + self.out.read_text())
        self.assertNotIn("synthetic-share-key", self.log.read_text())

    def test_wrong_album_for_tab_is_refused(self):
        done = self.run_cli("album-first-load.json", "--tab", "102", "--album", ALBUM_A, "--out", str(self.out))
        self.assertEqual(done.returncode, 1)
        self.assertIn("not showing album", done.stderr)
        self.assertFalse(self.out.exists())

    def test_album_open_in_two_tabs_asks_for_tab(self):
        done = self.run_cli("album-open-twice.json", "--album", ALBUM_A, "--out", str(self.out))
        self.assertEqual(done.returncode, 1)
        self.assertIn("Pass --tab", done.stderr)

    def test_bridge_error_is_reported(self):
        done = self.run_cli("album-first-load.json", "--tab", "103", "--out", str(self.out))
        self.assertEqual(done.returncode, 1)
        self.assertIn("LIST_INCOMPLETE", done.stderr)

    def test_append_after_scrolling_keeps_first_seen_order(self):
        self.run_cli("album-first-load.json", "--tab", "101", "--out", str(self.out))
        done = self.run_cli("album-after-scroll.json", "--tab", "101", "--out", str(self.out), "--append")
        self.assertEqual(json.loads(done.stdout)["added"], 2)
        self.assertEqual([r["photo_link"] for r in self.rows()],
                         [photo("A7"), photo("A2"), photo("A5"), photo("A9"), photo("A1")])
        self.assertEqual([r["position"] for r in self.rows()], ["1", "2", "3", "4", "5"])

    def test_without_append_file_is_replaced(self):
        self.run_cli("album-first-load.json", "--tab", "101", "--out", str(self.out))
        self.run_cli("album-after-scroll.json", "--tab", "101", "--out", str(self.out))
        self.assertEqual([r["photo_link"] for r in self.rows()], [photo("A5"), photo("A9"), photo("A1")])

    def test_requires_tab_or_album(self):
        self.assertEqual(self.run_cli("album-first-load.json").returncode, 2)


if __name__ == "__main__":
    unittest.main()
