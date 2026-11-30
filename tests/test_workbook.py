"""The inventory workbook (.xlsx): seven-column Inventory tab, Metadata tab with every original value. Synthetic only."""
import csv
import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mcp_support import ROOT
from xlsx_support import NS, read

sys.path.insert(0, str(ROOT / "desktop" / "server"))
from fgm import workbook  # noqa: E402

LINK = "https://photos.google.com/share/SYNTH-ALBUM/photo/"
HEADER = ["inventory_number", "donation_batch", "style", "tagged_color", "us_size", "retail_id", "code128_value",
          "tag_photo_url", "tag_photo_taken", "overall_photo_url", "tag_qr_url", "review_note", "item_key",
          "photo_links", "tag_photo_positions", "overall_photo_positions", "photo_association", "uncertain_fields",
          "brand", "brand_status", "gtin", "tag_style_check", "reported_brand", "unexpected column"]


def row(**values):
    base = {"inventory_number": "0042", "style": "SYN1", "tagged_color": "TEAL", "us_size": "06",
            "tag_photo_url": LINK + "T1", "tag_photo_positions": "1", "photo_association": "confirmed",
            "photo_links": LINK + "T1", "gtin": "000123456789", "brand": "Synth Label", "brand_status": "verified"}
    base.update(values)
    return [base.get(h, "") for h in HEADER]


ROWS = [
    row(),
    row(inventory_number="0043", overall_photo_url=LINK + "O2", overall_photo_positions="3",
        tag_photo_positions="2", photo_association="uncertain",
        review_note="photo 3 (overall) linked by same fabric; see next shot; please confirm",
        brand="", brand_status="not_observed", reported_brand="Volunteer Brand"),
    row(inventory_number="0044", tag_photo_url="", tag_photo_positions="", overall_photo_url=LINK + "O4",
        overall_photo_positions="4", photo_association="uncertain",
        review_note="photo 4 (overall) linked by appearance; please confirm; check us_size",
        uncertain_fields="us_size", brand_status="probable", tag_style_check="mismatch"),
    row(inventory_number="", review_note="inventory number not read; not readable in photos: code128_value",
        **{"unexpected column": "=SUM(A1:A2)", "style": "multi\r\nline\tcell _x0041_ \x0b end"}),
    row(inventory_number="0045", brand="Synth Label", reported_brand="Other Label", brand_status="probable"),
]


class SummaryTest(unittest.TestCase):
    def as_dict(self, values):
        return dict(zip(HEADER, values))

    def test_seven_columns_and_check(self):
        self.assertEqual(workbook.INVENTORY_HEADERS,
                         ("Tag number", "Brand", "Style", "Tagged color", "US size", "Check", "Photo"))
        cells, link = workbook.inventory_row(self.as_dict(ROWS[0]))
        self.assertEqual(cells, ["0042", "Synth Label", "SYN1", "TEAL", "06", "No flags", "Tag photo"])
        self.assertEqual(link, LINK + "T1")
        self.assertEqual(workbook.summary_cells(self.as_dict(ROWS[0])), ["0042", "", "Retailer page (verified)"])

    def test_uncertain_links_are_labeled_only_on_the_uncertain_photo(self):
        # Tag photo 2 is confirmed even though the dress photo 3 is not.
        cells, link = workbook.inventory_row(self.as_dict(ROWS[1]))
        self.assertEqual((cells[5], cells[6], link), ("Check", "Tag photo", LINK + "T1"))
        cells, link = workbook.inventory_row(self.as_dict(ROWS[2]))
        self.assertEqual((cells[6], link), ("Dress photo (not confirmed)", LINK + "O4"))
        # No review note to tell which photo was uncertain: the shown photo is labeled.
        bare = self.as_dict(row(photo_association="uncertain"))
        self.assertEqual(workbook.inventory_row(bare)[0][6], "Tag photo (not confirmed)")

    def test_reasons_and_brand_sources(self):
        self.assertEqual(workbook.summary_cells(self.as_dict(ROWS[1]))[1:],
                         ["photo link not confirmed (photo 3)", "Volunteer reported"])
        self.assertEqual(workbook.inventory_row(self.as_dict(ROWS[1]))[0][1], "Volunteer Brand")
        self.assertEqual(workbook.summary_cells(self.as_dict(ROWS[2]))[1:],
                         ["photo link not confirmed (photo 4); unsure: size; retailer page shows a different style",
                          "Retailer match (likely)"])
        self.assertEqual(workbook.check_reasons(self.as_dict(ROWS[3])),
                         ["tag number not read", "not readable: barcode text"])
        self.assertEqual(workbook.summary_cells(self.as_dict(ROWS[4]))[1:],
                         ["brand: volunteer reported Other Label", "Retailer match (likely)"])
        agree = self.as_dict(row(brand="Label by Synth House", reported_brand="synth house"))
        self.assertEqual(workbook.summary_cells(agree)[2], "Retailer page (verified); volunteer agrees")
        self.assertEqual(workbook.check_reasons({"review_note": "something new"}), ["see review_note"])

    def test_reasons_limited_to_the_fields_being_written(self):
        sheet = {"inventory_number", "us_size"}
        barcode_only = {"inventory_number": "8470", "uncertain_fields": "code128_value style",
                        "review_note": "conflicting readings: tagged_color: 'A' vs 'B' (photo 3)"}
        self.assertEqual(workbook.check_reasons(barcode_only, fields=sheet), [])
        self.assertTrue(workbook.check_reasons(barcode_only), "the workbook still flags it")
        number = {"inventory_number": "8471", "uncertain_fields": "inventory_number code128_value"}
        self.assertEqual(workbook.check_reasons(number, fields=sheet), ["unsure: tag number"])
        person = {"inventory_number": "8427", "review_note": "photo 9 marked for a person to review"}
        self.assertEqual(workbook.check_reasons(person, fields=sheet), ["photo 9 needs a person"])
        self.assertEqual(workbook.check_reasons({"inventory_number": "", "uncertain_fields": "style"}, fields=sheet),
                         ["tag number not read"])


class WorkbookFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def test_tabs_layout_and_exact_metadata(self):
        path = self.tmp / "out" / "book.xlsx"
        summary = workbook.save(path, HEADER, ROWS, "synthetic")
        self.assertEqual((summary["rows"], summary["rows_to_check"], summary["rows_without_flags"],
                          summary["metadata_columns"]), (5, 4, 1, len(HEADER)))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        sheets = read(path)
        self.assertEqual(list(sheets), ["Inventory", "Metadata"])
        inv, meta = sheets["Inventory"], sheets["Metadata"]
        self.assertEqual(inv["rows"][0], list(workbook.INVENTORY_HEADERS))
        self.assertEqual([r[0] for r in inv["rows"][1:]], ["0042", "0043", "0044", "", "0045"])
        self.assertEqual(meta["rows"][0], ["Tag number", "What to check", "Brand from"] + HEADER)
        for original, got in zip(ROWS, meta["rows"][1:]):
            self.assertEqual(got[3:] + [""] * (len(original) - len(got[3:])), original)
        self.assertEqual(meta["rows"][4][3 + HEADER.index("style")], "multi\r\nline\tcell _x0041_ \x0b end")
        self.assertEqual(meta["rows"][4][-1], "=SUM(A1:A2)")
        self.assertEqual(inv["types"] | meta["types"], {"s"}, "every cell is text: no numbers, dates or formulas")
        self.assertEqual(inv["links"], {"G2": LINK + "T1", "G3": LINK + "T1", "G4": LINK + "O4",
                                        "G5": LINK + "T1", "G6": LINK + "T1"})
        for name, split, last in (("Inventory", None, "G6"), ("Metadata", "1", None)):
            root = sheets[name]["xml"]
            pane = root.find("m:sheetViews/m:sheetView/m:pane", NS)
            self.assertEqual((pane.get("state"), pane.get("ySplit"), pane.get("xSplit")), ("frozen", "1", split))
            ref = root.find("m:autoFilter", NS).get("ref")
            self.assertTrue(ref.startswith("A1:") and (last is None or ref == "A1:" + last), ref)
            self.assertTrue(all(float(c.get("width")) >= 8 for c in root.iter("{%s}col" % NS["m"])))

    def test_read_csv_keeps_values_and_names_extra_cells(self):
        source = self.tmp / "in.csv"
        with open(source, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["inventory_number", "", "gtin"])
            writer.writerow(["007", "x", "0001234", "surprise"])
            writer.writerow(["008"])
        header, rows = workbook.read_csv(source)
        self.assertEqual(header, ["inventory_number", "unnamed_column_2", "gtin", "extra_column_4"])
        self.assertEqual(rows, [["007", "x", "0001234", "surprise"], ["008", "", "", ""]])

    def test_oversized_cell_is_refused(self):
        with self.assertRaises(workbook.WorkbookError):
            workbook.build(["inventory_number"], [["x" * (workbook.MAX_CELL + 1)]])

    def test_command_line(self):
        source = self.tmp / "donation.csv"
        with open(source, "w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([HEADER] + ROWS)
        done = subprocess.run([sys.executable, str(ROOT / "inventory-workbook"), str(source)],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        summary = json.loads(done.stdout)
        self.assertEqual(summary["file"], str((self.tmp / "donation.xlsx").resolve()))
        self.assertEqual((summary["rows"], summary["rows_to_check"]), (5, 4))
        self.assertNotIn("photos.google.com", done.stdout)
        meta = read(self.tmp / "donation.xlsx")["Metadata"]["rows"]
        with open(source, newline="", encoding="utf-8") as handle:
            expected = list(csv.reader(handle))
        self.assertEqual(meta[0][3:], expected[0])
        self.assertEqual([r[3:] for r in meta[1:]], expected[1:])
        refused = subprocess.run([sys.executable, str(ROOT / "inventory-workbook"), str(source), "--out",
                                  str(source)], capture_output=True, text=True)
        self.assertNotEqual(refused.returncode, 0)

    @unittest.skipUnless(__import__("importlib").util.find_spec("openpyxl"), "openpyxl not installed")
    def test_opens_in_openpyxl(self):
        import openpyxl
        path = self.tmp / "book.xlsx"
        workbook.save(path, HEADER, ROWS)
        book = openpyxl.load_workbook(path)
        self.assertEqual(book.sheetnames, ["Inventory", "Metadata"])
        self.assertEqual(book["Inventory"].freeze_panes, "A2")
        self.assertEqual(book["Metadata"].freeze_panes, "B2")
        self.assertEqual(book["Metadata"].cell(2, 3 + HEADER.index("gtin") + 1).value, "000123456789")
        self.assertEqual(book["Inventory"]["G4"].value, "Dress photo (not confirmed)")
        self.assertEqual(book["Inventory"]["G4"].hyperlink.target, LINK + "O4")


if __name__ == "__main__":
    unittest.main()
