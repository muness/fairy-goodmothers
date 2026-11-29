"""Unit tests for the Desktop server's helpers (link parsing, EXIF, image prep, labels, merging). Synthetic only."""
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

from mcp_support import ROOT, TINY_JPEG, jpeg_with_exif

sys.path.insert(0, str(ROOT / "desktop" / "server"))
from fgm import album, bridge, imaging, intake  # noqa: E402


class LinkTest(unittest.TestCase):
    def test_share_links(self):
        link = album.parse_link("https://photos.google.com/share/SYNTH-ALBUM-1?key=SYNTHKEY123")
        self.assertEqual((link.album_id, link.key, link.kind), ("SYNTH-ALBUM-1", "SYNTHKEY123", "share"))
        self.assertEqual(album.parse_link(" <https://photos.google.com/u/1/share/SYNTH-ALBUM-1> ").album_id,
                         "SYNTH-ALBUM-1")
        self.assertEqual(album.parse_link("https://photos.google.com/share/SYNTH-ALBUM-1/photo/SYNTH-P1").album_id,
                         "SYNTH-ALBUM-1")
        self.assertEqual(album.parse_link("photos.app.goo.gl/SynthShort").kind, "short")
        self.assertEqual(album.parse_link("https://photos.google.com/album/SYNTH-OWN-1").kind, "own-album")
        self.assertEqual(album.parse_link("SYNTH-ALBUM-1").album_id, "SYNTH-ALBUM-1")

    def test_bad_links(self):
        for value in ("", "https://example.com/share/SYNTH-ALBUM-1", "https://photos.google.com/search/x", "a b"):
            with self.assertRaises(album.AlbumError):
                album.parse_link(value)

    def test_bridge_link_helpers(self):
        link = "https://photos.google.com/share/SYNTH-ALBUM-1/photo/SYNTH-P1?key=k"
        self.assertEqual(bridge.album_of(link), "SYNTH-ALBUM-1")
        self.assertEqual(bridge.photo_of(link), "SYNTH-P1")
        self.assertIsNone(bridge.album_of("https://photos.google.com/share/SYNTH-ALBUM-1"))


class LabelTimeTest(unittest.TestCase):
    def test_label_formats(self):
        expected = datetime(2026, 1, 2, 14, 16, 25)
        for label in ("Photo - Portrait - Jan 2, 2026, 2:16:25 PM", "Photo - Landscape - Jan 2, 2026, 2:16:25 PM",
                      "Video - Jan. 2, 2026 2:16:25 pm"):
            self.assertEqual(bridge.label_time(label), expected, label)
        self.assertEqual(bridge.label_time("Photo - Dec 31, 2025, 12:05 AM"), datetime(2025, 12, 31, 0, 5, 0))
        self.assertIsNone(bridge.label_time("Photo"))

    def test_catalog_recipe_detection(self):
        catalog = [{"id": "google-photos", "recipes": [{"id": "list-shared-album-photos"},
                                                       {"id": "fetch-shared-album-photo"}]}]
        self.assertTrue(bridge.has_recipe(catalog, "fetch-shared-album-photo"))
        self.assertFalse(bridge.has_recipe([{"id": "google-photos", "recipes": [{"id": "list-shared-album-photos"}]}],
                                           "fetch-shared-album-photo"))
        self.assertFalse(bridge.has_recipe([], "fetch-shared-album-photo"))


class ExifTest(unittest.TestCase):
    def test_reads_exif_in_both_byte_orders(self):
        for big in (False, True):
            data = jpeg_with_exif(taken="2026:01:02 10:00:05", offset="-05:00", orientation=6, big_endian=big)
            exif = imaging.read_exif(data)
            self.assertEqual(exif, {"taken": "2026:01:02 10:00:05", "offset": "-05:00", "orientation": 6})
            self.assertEqual(imaging.exif_local_time(exif), datetime(2026, 1, 2, 10, 0, 5))
            self.assertEqual(imaging.exif_utc(exif).replace(tzinfo=None), datetime(2026, 1, 2, 15, 0, 5))

    def test_strip_exif_keeps_the_image(self):
        data = jpeg_with_exif(taken="2026:01:02 10:00:05", orientation=6)
        stripped = imaging.strip_exif(data)
        self.assertEqual(imaging.read_exif(stripped), {})
        self.assertEqual(imaging.jpeg_size(stripped), (16, 12))
        self.assertEqual(stripped, TINY_JPEG)

    def test_garbage_is_harmless(self):
        self.assertEqual(imaging.read_exif(b"not a jpeg"), {})
        self.assertIsNone(imaging.jpeg_size(b"\xff\xd8\xff"))


class PrepareTest(unittest.TestCase):
    def test_small_upright_jpeg_passes_through_without_any_tool(self):
        with mock.patch.dict(os.environ, {"FGM_IMAGE_BACKEND": "none"}):
            data, mime = imaging.prepare(TINY_JPEG, 1568)
        self.assertEqual((data, mime), (TINY_JPEG, "image/jpeg"))

    def test_zoom_without_a_tool_explains(self):
        with mock.patch.dict(os.environ, {"FGM_IMAGE_BACKEND": "none"}):
            with self.assertRaises(imaging.ImageError) as caught:
                imaging.prepare(TINY_JPEG, 1568, imaging.region_box("center"))
        self.assertIn("Zooming needs an image tool", str(caught.exception))

    @unittest.skipUnless(imaging._magick(), "ImageMagick not installed")
    def test_imagemagick_zoom(self):
        with mock.patch.dict(os.environ, {"FGM_IMAGE_BACKEND": "imagemagick"}):
            data, mime = imaging.prepare(TINY_JPEG, 1568, imaging.region_box("left-half"))
        self.assertEqual(imaging.jpeg_size(data), (8, 12))

    def test_region_boxes(self):
        self.assertIsNone(imaging.region_box(None))
        self.assertEqual(imaging.region_box("Top Left"), (0, 0, 0.5, 0.5))
        self.assertEqual(imaging.region_box([0.1, 0.2, 0.3, 0.4]), (0.1, 0.2, 0.3, 0.4))
        for bad in ("middle-ish", [0.5, 0, 0.4, 1], [0, 0, 1]):
            with self.assertRaises(imaging.ImageError):
                imaging.region_box(bad)


class MergeAndCsvTest(unittest.TestCase):
    def test_merge_keeps_first_reading_and_flags_conflicts(self):
        merged = intake._merge_observations([
            (2, {"fields": {"us_size": "8", "style": "B"}, "uncertain_fields": ["us_size"]}),
            (1, {"fields": {"us_size": "6"}, "field_sources": {"us_size": "tag"}, "note": "n1"}),
        ])
        self.assertEqual(merged["us_size"], "6")  # album order: photo 1's reading comes first
        self.assertEqual(merged["conflicts"], ["us_size: '6' vs '8' (photo 2)"])
        self.assertEqual(merged["uncertain_fields"], ["us_size"])

    def test_volunteer_correction_wins(self):
        merged = intake._merge_observations([
            (1, {"fields": {"us_size": "6"}}),
            (2, {"fields": {"us_size": "8"}, "corrected_by_volunteer": True}),
        ])
        self.assertEqual((merged["us_size"], merged["conflicts"]), ("8", []))

    def test_unreadable_field_is_dropped_once_read_elsewhere(self):
        merged = intake._merge_observations([(1, {"fields": {}, "unreadable_fields": ["style"]}),
                                             (2, {"fields": {"style": "S"}})])
        self.assertEqual(merged["unreadable_fields"], [])

    def test_spreadsheet_formula_guard(self):
        self.assertEqual(intake._safe_cell("=HYPERLINK(1)"), "'=HYPERLINK(1)")
        self.assertEqual(intake._safe_cell("@x"), "'@x")
        self.assertEqual(intake._safe_cell("-5"), "-5")
        self.assertEqual(intake._safe_cell("+cmd"), "'+cmd")
        self.assertEqual(intake._safe_cell("00123"), "00123")

    def test_item_key(self):
        self.assertEqual(intake.item_key_for({"inventory_number": "8 4/2"}, None, 1), "inv-8-4-2")
        self.assertEqual(intake.item_key_for({}, "my dress", 1), "my-dress")
        with self.assertRaises(intake.IntakeError):
            intake.item_key_for({}, None, 1)


if __name__ == "__main__":
    unittest.main()
