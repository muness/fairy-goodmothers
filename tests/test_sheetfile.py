"""Updating the charity's own inventory workbook (.xlsx): add new dresses, fill empty cells, never overwrite,
and leave every other part of the file unchanged. Synthetic workbooks only.
"""
import base64
import csv
import json
import io
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from mcp_support import FAKE_BRIDGE, ROOT, McpStdioClient, text_of
from xlsx_support import read

sys.path.insert(0, str(ROOT / "desktop" / "server"))
from fgm import sheetfile, workbook  # noqa: E402

M = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"

STRINGS = ["Fairy Goodmothers donations", "Inventory Number", "Style", "Color", "Size", "Notes", "Total",
           "0701", "SYN-A", "Teal", "Navy", "keep me & my notes"]

SHEET1 = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="{M}" xmlns:r="{R}" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" \
xmlns:x14ac="http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac" mc:Ignorable="x14ac">\
<dimension ref="A1:F6"/><sheetViews><sheetView workbookViewId="0"/></sheetViews>\
<sheetData>\
<row r="1" spans="1:6"><c r="A1" s="1" t="s"><v>0</v></c></row>\
<row r="2" spans="1:6"><c r="A2" s="1" t="s"><v>1</v></c><c r="B2" s="1" t="s"><v>2</v></c>\
<c r="C2" s="1" t="s"><v>3</v></c><c r="D2" s="1" t="s"><v>4</v></c><c r="E2" s="1" t="s"><v>5</v></c>\
<c r="F2" s="1" t="s"><v>6</v></c></row>\
<row r="3" spans="1:6"><c r="A3" s="2" t="s"><v>7</v></c><c r="B3" s="2" t="s"><v>8</v></c>\
<c r="C3" s="2" t="s"><v>9</v></c><c r="D3" s="3"><v>6</v></c><c r="E3" s="2" t="s"><v>11</v></c>\
<c r="F3" s="3"><f>D3*2</f><v>12</v></c></row>\
<row r="4" spans="1:6"><c r="A4" s="2"><v>7002</v></c><c r="B4" s="2"/><c r="C4" s="2" t="s"><v>9</v></c>\
<c r="F4" s="3"><f>D4*2</f><v>0</v></c></row>\
<row r="5" spans="1:6" x14ac:dyDescent="0.25"><c r="A5" s="2" t="inlineStr"><is><t>7003</t></is></c>\
<c r="C5" s="2" t="s"><v>10</v></c></row>\
<row r="6" spans="1:6"><c r="A6" s="4"/></row>\
</sheetData><autoFilter ref="A2:F5"/><pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" \
footer="0.3"/><tableParts count="1"><tablePart r:id="rId1"/></tableParts></worksheet>"""

SHEET2 = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="{M}"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Other tab</t></is></c></row>\
</sheetData></worksheet>"""

TABLE = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<table xmlns="{M}" id="1" name="Donations" displayName="Donations" ref="A2:F5"{{totals}}>\
<autoFilter ref="A2:F5"/><tableColumns count="6"><tableColumn id="1" name="Inventory Number"/>\
<tableColumn id="2" name="Style"/><tableColumn id="3" name="Color"/><tableColumn id="4" name="Size"/>\
<tableColumn id="5" name="Notes"/><tableColumn id="6" name="Total"/></tableColumns>\
<tableStyleInfo name="TableStyleMedium2" showRowStripes="1"/></table>"""


def make_workbook(path, totals=False, sheet1=None, filter_end=5):
    strings = "".join(f"<si><t>{s.replace('&', '&amp;')}</t></si>" for s in STRINGS)
    parts = {
        "[Content_Types].xml": f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{CT}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="bin" ContentType="application/vnd.ms-office.vbaProject"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.sheet.main+xml"/>' + "".join(
            f'<Override PartName="/xl/{name}" ContentType="application/vnd.openxmlformats-officedocument.'
            f'spreadsheetml.{kind}+xml"/>' for name, kind in (
                ("worksheets/sheet1.xml", "worksheet"), ("worksheets/sheet2.xml", "worksheet"),
                ("sharedStrings.xml", "sharedStrings"), ("styles.xml", "styles"), ("tables/table1.xml", "table")))
        + "</Types>",
        "_rels/.rels": f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{P}"><Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{M}" xmlns:r="{R}"><sheets>'
        '<sheet name="Inventory" sheetId="1" r:id="rId1"/><sheet name="Notes" sheetId="2" r:id="rId2"/></sheets>'
        '<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">'
        f"Inventory!$A$2:$F${filter_end}</definedName></definedNames></workbook>",
        "xl/_rels/workbook.xml.rels": f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{P}">'
        f'<Relationship Id="rId1" Type="{R}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{R}/worksheet" Target="/xl/worksheets/sheet2.xml"/>'
        f'<Relationship Id="rId3" Type="{R}/sharedStrings" Target="sharedStrings.xml"/>'
        f'<Relationship Id="rId4" Type="{R}/styles" Target="styles.xml"/></Relationships>',
        "xl/sharedStrings.xml": f'<?xml version="1.0" encoding="UTF-8"?><sst xmlns="{M}" count="{len(STRINGS)}" '
        f'uniqueCount="{len(STRINGS)}">{strings}</sst>',
        "xl/styles.xml": f'<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="{M}">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/>'
        '</fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="5">' + '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>' * 3 +
        '<xf numFmtId="1" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        '<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>',
        "xl/worksheets/sheet1.xml": (sheet1 or SHEET1).replace('<autoFilter ref="A2:F5"/>', f'<autoFilter ref="A2:F{filter_end}"/>'),
        "xl/worksheets/_rels/sheet1.xml.rels": f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{P}">'
        f'<Relationship Id="rId1" Type="{R}/table" Target="../tables/table1.xml"/></Relationships>',
        "xl/tables/table1.xml": TABLE.replace("{totals}", ' totalsRowCount="1"' if totals else ""),
        "xl/worksheets/sheet2.xml": SHEET2,
        "xl/vbaProject.bin": b"\x00\x01binary-part-kept-as-is\xff",
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return path


def inventory():
    rows = [
        {"inventory_number": "701", "style": "SYN-A", "tagged_color": "Teal", "us_size": "6"},       # same as row 3
        {"inventory_number": "7002", "style": "SYN-B", "tagged_color": "Teal", "us_size": "8"},      # fill B4, D4
        {"inventory_number": "7003", "style": "SYN-C", "tagged_color": "Blue", "us_size": "10"},     # C5 differs
        {"inventory_number": "07004", "style": "SYN-D", "tagged_color": "Rose", "us_size": "04",
         "tag_photo_url": "https://photos.google.com/share/SYNTH/photo/X"},                         # add, row 6
        {"inventory_number": "7005", "style": "SYN-E", "tagged_color": "", "us_size": "12"},         # add, row 7
        {"inventory_number": "7006", "style": "SYN-F", "review_note": "check us_size",
         "uncertain_fields": "us_size"},                                                             # held
        {"inventory_number": "7005", "style": "SYN-E2"},                                             # twice
    ]
    return rows


COLUMNS = {"inventory_number": "Inventory Number", "style": "Style", "tagged_color": "Color", "us_size": "Size"}


def plan(path, **kwargs):
    book = sheetfile.Book(path)
    return book, sheetfile.plan(book, kwargs.pop("sheet", "Inventory"), "Inventory Number", COLUMNS, inventory(),
                                check_reasons=workbook.check_reasons, **kwargs)


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = make_workbook(self.tmp / "inventory.xlsx")

    def test_plan_sorts_rows_into_add_fill_conflict_and_held(self):
        _, result = plan(self.path)
        self.assertEqual((result["header_row"], result["last_data_row"]), (2, 5))
        self.assertEqual([(a["tag_number"], a["row"]) for a in result["add"]], [("07004", 6), ("7005", 7)])
        self.assertEqual([(f["tag_number"], f["row"]) for f in result["fill"]], [("7002", 4)])
        self.assertEqual(sorted(result["fill"][0]["cells"].values()), ["8", "SYN-B"])
        conflicts = {c["tag_number"]: c for c in result["conflicts"]}
        self.assertEqual(conflicts["7003"]["fields"], [{"column": "Color", "sheet": "Navy", "inventory": "Blue"}])
        self.assertIn("twice", conflicts["7005"]["reason"])
        self.assertEqual([(h["tag_number"], h["rows"]) for h in result["held"]], [("7006", [])])
        self.assertEqual(result["unchanged"], 1, "0701 in the sheet matches 701 in the inventory")
        self.assertTrue(any("Total (F)" in n for n in result["notes"]), "new rows don't get the Total formula")

    def test_a_held_dress_already_in_the_sheet_says_its_row(self):
        rows = inventory()
        rows[1] = {**rows[1], "review_note": "check us_size", "uncertain_fields": "us_size"}   # 7002, sheet row 4
        _, result = (lambda b: (b, sheetfile.plan(b, "Inventory", "Inventory Number", COLUMNS, rows,
                                                  check_reasons=workbook.check_reasons)))(sheetfile.Book(self.path))
        held = {h["tag_number"]: h["rows"] for h in result["held"]}
        self.assertEqual(held, {"7002": [4], "7006": []})
        self.assertIn("7002: ", sheetfile.describe(result))
        self.assertIn("already in the sheet, row 4; not checked", sheetfile.describe(result))
        self.assertIn("| 7002 | yes, row 4; its cells weren't checked or filled |", sheetfile.still_to_check(result))

    def test_nothing_left_out_means_no_still_to_check_list(self):
        book = sheetfile.Book(self.path)
        result = sheetfile.plan(book, "Inventory", "Inventory Number", COLUMNS, inventory()[:2],
                                check_reasons=workbook.check_reasons)
        self.assertEqual((result["held"], result["conflicts"]), ([], []))
        self.assertIsNone(sheetfile.still_to_check(result))

    def test_description_has_no_links(self):
        _, result = plan(self.path, include_check_rows=True)
        text = sheetfile.describe(result)
        self.assertNotIn("photos.google.com", text)
        self.assertIn("Conflicts", text)

    def test_fill_columns_limit_what_existing_rows_get(self):
        _, result = plan(self.path, fill_headers=["Size"])
        self.assertEqual(list(result["fill"][0]["cells"].values()), ["8"])

    def test_missing_header_and_tab_explain_what_exists(self):
        book = sheetfile.Book(self.path)
        with self.assertRaisesRegex(sheetfile.SheetFileError, "Inventory, Notes"):
            sheetfile.plan(book, "Dresses", "Inventory Number", COLUMNS, inventory())
        with self.assertRaisesRegex(sheetfile.SheetFileError, "no 'Colour' column.*Inventory Number, Style"):
            sheetfile.plan(book, "Inventory", "Inventory Number", {**COLUMNS, "tagged_color": "Colour"}, inventory())

    def test_a_column_letter_picks_between_two_columns_with_the_same_header(self):
        # A summary block beside the data repeats the "Size" header in column H.
        twice = SHEET1.replace('<c r="F2" s="1" t="s"><v>6</v></c></row>',
                               '<c r="F2" s="1" t="s"><v>6</v></c><c r="H2" s="1" t="s"><v>4</v></c></row>', 1)
        self.assertNotEqual(twice, SHEET1)
        book = sheetfile.Book(make_workbook(self.tmp / "twice.xlsx", sheet1=twice))
        with self.assertRaisesRegex(sheetfile.SheetFileError, r"2 columns headed 'Size'.*'Size \(D\)' or 'Size \(H\)'"):
            sheetfile.plan(book, "Inventory", "Inventory Number", COLUMNS, inventory())
        with self.assertRaisesRegex(sheetfile.SheetFileError, "Column C .* isn't headed 'Size'.*column D, H"):
            sheetfile.plan(book, "Inventory", "Inventory Number", {**COLUMNS, "us_size": "Size (C)"}, inventory())
        result = sheetfile.plan(book, "Inventory", "Inventory Number", {**COLUMNS, "us_size": "size (d)"}, inventory(),
                                check_reasons=workbook.check_reasons)
        self.assertEqual(sorted(result["fill"][0]["cells"].values()), ["8", "SYN-B"])
        self.assertEqual([a["tag_number"] for a in result["add"]], ["07004", "7005"])

    def test_formulas_only_high_up_or_beside_the_data_get_no_copy_down_note(self):
        many = SHEET1
        for r in range(6, 13):
            many = many.replace("</sheetData>", f'<row r="{r}"><c r="A{r}" t="inlineStr"><is><t>80{r:02d}</t></is></c></row></sheetData>', 1)
        book = sheetfile.Book(make_workbook(self.tmp / "tall.xlsx", sheet1=many))
        result = sheetfile.plan(book, "Inventory", "Inventory Number", COLUMNS, inventory(), check_reasons=workbook.check_reasons)
        self.assertEqual(result["last_data_row"], 12)
        self.assertFalse(any("formulas" in n for n in result["notes"]), result["notes"])

    def test_not_a_workbook(self):
        bad = self.tmp / "old.xls"
        bad.write_bytes(b"\xd0\xcf\x11\xe0 not a zip")
        with self.assertRaisesRegex(sheetfile.SheetFileError, "isn't an Excel workbook"):
            sheetfile.Book(bad)


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = make_workbook(self.tmp / "inventory.xlsx")
        self.original = self.path.read_bytes()
        self.book, self.result = plan(self.path)
        self.data = sheetfile.apply(self.book, self.result)
        self.out = self.tmp / "updated.xlsx"
        self.out.write_bytes(self.data)

    def parts(self, data):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return {n: archive.read(n) for n in archive.namelist()}

    def test_new_and_filled_cells_read_back_as_text(self):
        rows = read(self.out)["Inventory"]["rows"]
        self.assertEqual(rows[5][:4], ["07004", "SYN-D", "Rose", "04"], "leading zeros kept")
        self.assertEqual(rows[6][:4], ["7005", "SYN-E", "", "12"])
        self.assertEqual(rows[3][:4], ["7002", "SYN-B", "Teal", "8"])

    def test_existing_values_and_formulas_are_untouched(self):
        rows = read(self.out)["Inventory"]["rows"]
        self.assertEqual(rows[4][2], "Navy", "a conflict is never overwritten")
        self.assertEqual(rows[2][4], "keep me & my notes")
        sheet = self.parts(self.data)["xl/worksheets/sheet1.xml"].decode()
        for kept in ('<row r="3" spans="1:6"><c r="A3" s="2" t="s"><v>7</v></c>', "<f>D3*2</f>", "<f>D4*2</f>",
                     'x14ac:dyDescent="0.25"', 'mc:Ignorable="x14ac"'):
            self.assertIn(kept, sheet)

    def test_every_other_part_is_byte_identical(self):
        before, after = self.parts(self.original), self.parts(self.data)
        self.assertEqual(list(before), list(after))
        changed = {n for n in before if before[n] != after[n]}
        self.assertEqual(changed, {"xl/worksheets/sheet1.xml", "xl/tables/table1.xml", "xl/workbook.xml"})
        self.assertEqual(after["xl/vbaProject.bin"], before["xl/vbaProject.bin"])
        self.assertEqual(self.path.read_bytes(), self.original, "the downloaded file isn't touched")

    def test_ranges_grow_to_the_new_last_row(self):
        after = self.parts(self.data)
        sheet = after["xl/worksheets/sheet1.xml"].decode()
        self.assertIn('<dimension ref="A1:F7"/>', sheet)
        self.assertIn('<autoFilter ref="A2:F7"/>', sheet)
        table = after["xl/tables/table1.xml"].decode()
        self.assertIn('ref="A2:F7"', table)
        self.assertIn('<autoFilter ref="A2:F7"/>', table)
        self.assertIn("Inventory!$A$2:$F$7</definedName>", after["xl/workbook.xml"].decode())

    def test_a_filter_that_already_reaches_past_the_new_rows_is_left_alone(self):
        path = make_workbook(self.tmp / "long-filter.xlsx", filter_end=40)
        book, result = plan(path)
        after = self.parts(sheetfile.apply(book, result))
        self.assertIn('<autoFilter ref="A2:F40"/>', after["xl/worksheets/sheet1.xml"].decode())
        self.assertNotIn("xl/workbook.xml", {n for n, d in after.items() if d != self.parts(path.read_bytes())[n]},
                         "the filter's defined name keeps its row 40, matching the sheet's own filter")

    def test_new_cells_take_the_style_above_and_rows_stay_in_order(self):
        sheet = self.parts(self.data)["xl/worksheets/sheet1.xml"].decode()
        self.assertIn('<c r="A6" s="4" t="inlineStr">', sheet, "the pre-formatted empty cell keeps its style")
        self.assertIn('<c r="B6" s="2" t="inlineStr">', sheet)
        self.assertIn('<c r="D7" s="3"><v>12</v></c>', sheet, "a number under numbers stays a number")
        self.assertIn('<c r="D6" s="3" t="inlineStr"><is><t xml:space="preserve">04</t>', sheet,
                      "a leading zero keeps it text")
        self.assertIn('<c r="A7" s="4" t="inlineStr">', sheet, "tag numbers under text stay text")
        numbers = [int(n) for n in __import__("re").findall(r'<row r="(\d+)"', sheet)]
        self.assertEqual(numbers, sorted(numbers))
        self.assertEqual(len(numbers), len(set(numbers)))

    def test_totals_row_table_blocks_adding_rows(self):
        path = make_workbook(self.tmp / "totals.xlsx", totals=True)
        book, result = plan(path)
        self.assertTrue(result["blocked"])
        with self.assertRaisesRegex(sheetfile.SheetFileError, "totals row"):
            sheetfile.apply(book, result)

    def test_refuses_to_overwrite_a_cell_that_has_a_value(self):
        self.result["fill"].append({"tag_number": "7003", "row": 5, "cells": {3: "Blue"}})
        with self.assertRaisesRegex(sheetfile.SheetFileError, "Refusing to overwrite C5"):
            sheetfile.apply(self.book, self.result)


class ToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data_dir = self.tmp / "inventory-folder"
        self.path = make_workbook(self.tmp / "inventory.xlsx")
        self.csv = self.tmp / "batch-inventory.csv"
        header = ["inventory_number", "style", "tagged_color", "us_size", "review_note", "uncertain_fields",
                  "tag_photo_url"]
        with open(self.csv, "w", newline="") as handle:
            writer = csv.DictWriter(handle, header)
            writer.writeheader()
            for row in inventory():
                writer.writerow({k: row.get(k, "") for k in header})
        self.client = McpStdioClient(env={"FGM_DATA_DIR": str(self.data_dir)})
        self.addCleanup(self.client.close)
        self.client.initialize()
        self.args = {"workbook_path": str(self.path), "sheet": "Inventory", "key_header": "Inventory Number",
                     "columns": COLUMNS, "inventory_csv": str(self.csv)}

    def test_plan_then_apply_with_the_approved_token(self):
        original = self.path.read_bytes()
        shown = self.client.call("update_sheet_file", self.args)
        self.assertFalse(shown["isError"], text_of(shown))
        summary = shown["structuredContent"]
        self.assertEqual((summary["add"], summary["fill"], summary["held"], summary["applied"]), (2, 1, 1, False))
        self.assertNotIn("photos.google.com", text_of(shown))
        # Clients that show only structuredContent still see the rows and the ask-first instruction.
        self.assertEqual(summary["message"], text_of(shown))
        self.assertIn("Add:", summary["message"])
        self.assertIn("Only after she says yes", summary["message"])
        self.assertFalse((self.data_dir / "sheet-updates").exists(), "a plan writes nothing")

        stale = self.client.call("update_sheet_file", {**self.args, "apply": True, "plan_token": "0" * 16})
        self.assertTrue(stale["isError"])
        self.assertFalse((self.data_dir / "sheet-updates").exists())

        done = self.client.call("update_sheet_file", {**self.args, "apply": True, "plan_token": summary["token"]})
        self.assertFalse(done["isError"], text_of(done))
        out = Path(done["structuredContent"]["file"])
        self.assertEqual(out.parent, self.data_dir / "sheet-updates")
        self.assertEqual(out.suffix, ".xlsx")
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        self.assertIn("Upload new version", text_of(done))
        self.assertEqual(self.path.read_bytes(), original)
        # The dresses left out are written down, so the volunteer is told after the chat ends too.
        report = Path(done["structuredContent"]["still_to_check"])
        self.assertEqual(report.parent, self.data_dir / "sheet-updates")
        self.assertEqual(stat.S_IMODE(report.stat().st_mode), 0o600)
        self.assertIn(str(report), text_of(done))
        listed = report.read_text()
        self.assertRegex(listed, r"\| 7006 \| no, not added \| [^|]*size")
        self.assertIn("## The spreadsheet already says something else (2)", listed)
        self.assertIn("Color: sheet 'Navy', inventory 'Blue'", listed)
        self.assertIn(out.name, listed)
        self.assertNotIn("photos.google.com", listed)
        self.assertEqual(read(out)["Inventory"]["rows"][5][0], "07004")

    def test_unknown_inventory_column_is_explained(self):
        bad = self.client.call("update_sheet_file", {**self.args, "columns": {"colour": "Color"}})
        self.assertTrue(bad["isError"])
        self.assertIn("no column 'colour'", text_of(bad))


class DownloadToolTest(unittest.TestCase):
    """download_sheet_file through the fake Browser Recipes bridge, then the plan and write on the saved copy."""

    XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data_dir = self.tmp / "inventory-folder"
        self.book = make_workbook(self.tmp / "source.xlsx").read_bytes()
        self.csv = self.tmp / "batch-inventory.csv"
        header = ["inventory_number", "style", "tagged_color", "us_size", "review_note", "uncertain_fields",
                  "tag_photo_url"]
        with open(self.csv, "w", newline="") as handle:
            writer = csv.DictWriter(handle, header)
            writer.writeheader()
            for row in inventory():
                writer.writerow({k: row.get(k, "") for k in header})

    def server(self, tabs=(41,), downloads=None, catalog=True):
        fixture = self.tmp / "bridge.json"
        file = {"kind": "file", "name": "Copy of Inventory 10-31.xlsx", "mimeType": self.XLSX,
                "base64": base64.b64encode(self.book).decode("ascii")}
        fixture.write_text(json.dumps({
            "tabs": [{"tabId": t, "adapterIds": ["google-docs"]} for t in tabs],
            "catalog": [{"id": "google-docs", "recipes": [{"id": "download-original-file"}]}] if catalog else [],
            "downloads": downloads if downloads is not None else
            {str(t): {"result": {"runId": "r", "outputs": {"file": file}}} for t in tabs},
            "runs": {}}))
        client = McpStdioClient(env={"FGM_DATA_DIR": str(self.data_dir), "BROWSER_RECIPES_BIN": str(FAKE_BRIDGE),
                                     "FAKE_BRIDGE_FIXTURE": str(fixture)})
        self.addCleanup(client.close)
        client.initialize()
        return client

    def test_downloads_the_open_file_unchanged_then_plans_and_writes_from_it(self):
        client = self.server()
        got = client.call("download_sheet_file", {})
        self.assertFalse(got["isError"], text_of(got))
        saved = Path(got["structuredContent"]["file"])
        self.assertEqual(saved.parent, self.data_dir / "sheet-downloads")
        self.assertTrue(saved.name.startswith("Copy of Inventory 10-31 (downloaded "), saved.name)
        self.assertEqual(saved.read_bytes(), self.book)
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
        self.assertEqual(got["structuredContent"]["tabs"], ["Inventory", "Notes"])
        self.assertIn("Check with the volunteer", text_of(got))

        args = {"workbook_path": str(saved), "sheet": "Inventory", "key_header": "Inventory Number",
                "columns": COLUMNS, "inventory_csv": str(self.csv)}
        plan = client.call("update_sheet_file", args)
        self.assertFalse(plan["isError"], text_of(plan))
        done = client.call("update_sheet_file", {**args, "apply": True,
                                                 "plan_token": plan["structuredContent"]["token"]})
        self.assertFalse(done["isError"], text_of(done))
        out = Path(done["structuredContent"]["file"])
        self.assertTrue(out.name.startswith("Copy of Inventory 10-31 (updated "), out.name)
        self.assertNotIn("downloaded", out.name)
        self.assertEqual(saved.read_bytes(), self.book, "the downloaded copy isn't changed")

    def test_several_google_tabs_need_the_others_closed_and_nothing_is_saved(self):
        got = self.server(tabs=(41, 42)).call("download_sheet_file", {})
        self.assertTrue(got["isError"])
        self.assertIn("Close the others", text_of(got))
        self.assertFalse((self.data_dir / "sheet-downloads").exists())
        chosen = self.server(tabs=(41, 42)).call("download_sheet_file", {"browser_tab_id": 42})
        self.assertFalse(chosen["isError"], text_of(chosen))

    def test_missing_recipes_and_refused_downloads_are_explained(self):
        missing = self.server(tabs=(), catalog=False).call("download_sheet_file", {})
        self.assertTrue(missing["isError"])
        self.assertIn("Community catalog", text_of(missing))
        no_tab = self.server(tabs=()).call("download_sheet_file", {})
        self.assertIn("No Google Sheets tab is open", text_of(no_tab))
        refused = self.server(downloads={"41": {"error": {"code": "FILE_UNAVAILABLE", "message": "x"}}})
        got = refused.call("download_sheet_file", {})
        self.assertTrue(got["isError"])
        self.assertIn("Google Sheets connector", text_of(got))
        access = self.server(downloads={"41": {"error": {"code": "PERMISSION_REQUIRED", "message": "x"}}})
        self.assertIn("Site access", text_of(access.call("download_sheet_file", {})))
        self.assertFalse((self.data_dir / "sheet-downloads").exists())

    def test_a_file_that_isnt_an_excel_workbook_is_refused(self):
        doc = {"kind": "file", "name": "Notes.docx", "mimeType": "application/octet-stream",
               "base64": base64.b64encode(b"PK\x03\x04word").decode("ascii")}
        got = self.server(downloads={"41": {"result": {"outputs": {"file": doc}}}}).call("download_sheet_file", {})
        self.assertTrue(got["isError"])
        self.assertIn("isn't an Excel workbook", text_of(got))
        self.assertFalse((self.data_dir / "sheet-downloads").exists())


if __name__ == "__main__":
    unittest.main()
