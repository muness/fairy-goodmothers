"""Add inventory rows to the charity's own Excel workbook (.xlsx) without changing anything else in it.

The coordinator's inventory is an Excel file kept in Google Drive. Claude can't change that file in place, so:
download it, plan the changes here, write an updated copy into the inventory folder, and the volunteer
uploads that copy as a new version of the same Drive file (Manage versions -> Upload new version). That
keeps the file's link, its name, its format and Drive's copy of the old version.

What changes in the copy: on the chosen tab, new rows after the last row with data, and empty cells filled in
rows whose tag number already matches (only in the columns the volunteer allows). When rows are added, the
tab's size, and an Excel table or filter whose range ends at the last data row, grow to include them. Every
other part of the file is copied unchanged: other tabs, formulas, formatting, notes, charts, macros.
Existing non-empty cells are never changed; a different value is a conflict for a person to decide. New cells
are text cells styled like the cell above them, so tag numbers, barcodes and IDs keep leading zeros and every
digit. Standard library only, Python 3.9+.
"""
import hashlib
import html
import io
import json
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
TABLE_REL = REL + "/table"
MAX_CELL = 32767
HEADER_SEARCH_ROWS = 30


class SheetFileError(Exception):
    pass


# --------------------------------------------------------------------------- cell references

def col_letters(n):
    name = ""
    while n:
        n, rem = divmod(n - 1, 26)
        name = chr(65 + rem) + name
    return name


def col_number(letters):
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n


def split_ref(ref):
    match = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?(\d+)", ref)
    if not match:
        raise SheetFileError(f"Unexpected cell reference {ref!r} in the workbook.")
    return col_number(match.group(1)), int(match.group(2))


def _range(ref):
    first, _, last = ref.partition(":")
    c1, r1 = split_ref(first)
    c2, r2 = split_ref(last or first)
    return c1, r1, c2, r2


def _range_ref(c1, r1, c2, r2):
    return f"{col_letters(c1)}{r1}:{col_letters(c2)}{r2}"


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


def _same_key(a, b):
    a, b = _norm(a), _norm(b)
    if a == b:
        return True
    return a.isdigit() and b.isdigit() and a.lstrip("0") == b.lstrip("0")


def _cell_xml_text(value):
    text = str(value)
    if len(text) > MAX_CELL:
        raise SheetFileError(f"A value has {len(text)} characters; Excel allows {MAX_CELL} in one cell.")
    text = re.sub(r"_(x[0-9A-Fa-f]{4}_)", r"_x005F_\1", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]", lambda m: "_x%04X_" % ord(m.group(0)), text)
    return escape(text).replace("\r", "&#13;")


def _decode_x(text):
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), text)


def _xml_text(raw):
    return _decode_x(html.unescape(raw))


# --------------------------------------------------------------------------- reading the package

class Book:
    """The workbook's parts, kept as bytes, plus where the chosen tab's XML lives."""

    def __init__(self, path):
        self.path = str(path)
        try:
            with open(path, "rb") as handle:
                raw = handle.read()
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                self.infos = archive.infolist()
                self.parts = {info.filename: archive.read(info.filename) for info in self.infos}
        except zipfile.BadZipFile:
            raise SheetFileError(f"{path} isn't an Excel workbook (.xlsx). An older .xls file has to be saved as "
                                 ".xlsx by the person who keeps it; Claude doesn't convert it.")
        except (FileNotFoundError, IsADirectoryError):
            raise SheetFileError(f"There's no workbook file at {path}.")
        if "xl/workbook.xml" not in self.parts:
            raise SheetFileError(f"{path} isn't an Excel workbook (.xlsx): it has no xl/workbook.xml.")
        self.digest = hashlib.sha256(raw).hexdigest()
        self.sheets = self._sheets()
        self.strings = self._shared_strings()

    def _rels(self, part):
        folder, name = posixpath.split(part)
        rels_part = posixpath.join(folder, "_rels", name + ".rels")
        if rels_part not in self.parts:
            return []
        out = []
        for rel in ET.fromstring(self.parts[rels_part]).iter("{%s}Relationship" % PKG):
            target = rel.get("Target") or ""
            if rel.get("TargetMode") == "External":
                continue
            resolved = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
            out.append((rel.get("Id"), rel.get("Type"), resolved))
        return out

    def _sheets(self):
        root = ET.fromstring(self.parts["xl/workbook.xml"])
        targets = {rid: target for rid, _type, target in self._rels("xl/workbook.xml")}
        sheets = []
        for index, sheet in enumerate(root.iter("{%s}sheet" % MAIN)):
            target = targets.get(sheet.get("{%s}id" % REL))
            if target and target in self.parts and "worksheets/" in target:
                sheets.append({"name": sheet.get("name"), "part": target, "index": index})
        if not sheets:
            raise SheetFileError("This workbook has no worksheet tabs that can be read.")
        return sheets

    def _shared_strings(self):
        for _rid, rtype, target in self._rels("xl/workbook.xml"):
            if rtype.endswith("/sharedStrings") and target in self.parts:
                root = ET.fromstring(self.parts[target])
                # Text runs only: phonetic guides (rPh) aren't part of the cell's value.
                return [_decode_x("".join(t.text or "" for t in si.iter("{%s}t" % MAIN)
                                          if t not in {x for ph in si.iter("{%s}rPh" % MAIN) for x in ph}))
                        for si in root.findall("{%s}si" % MAIN)]
        return []

    def sheet(self, name=None):
        names = [s["name"] for s in self.sheets]
        if not name:
            if len(self.sheets) == 1:
                return self.sheets[0]
            raise SheetFileError("This workbook has several tabs; say which one holds the inventory: " +
                                 ", ".join(names) + ".")
        for sheet in self.sheets:
            if _norm(sheet["name"]) == _norm(name):
                return sheet
        raise SheetFileError(f"There's no tab named {name!r}. The tabs are: " + ", ".join(names) + ".")

    def tables(self, sheet):
        return [target for _rid, rtype, target in self._rels(sheet["part"]) if rtype == TABLE_REL and target in self.parts]


# --------------------------------------------------------------------------- reading one tab

class Grid:
    """One worksheet's rows and cells, with the exact text spans needed to edit it without re-serializing."""

    def __init__(self, book, sheet):
        self.book, self.sheet = book, sheet
        self.xml = book.parts[sheet["part"]].decode("utf-8")
        root = re.search(r"<(?:(\w+):)?worksheet\b", self.xml)
        if not root:
            raise SheetFileError(f"The tab {sheet['name']!r} isn't a normal worksheet.")
        self.p = (root.group(1) + ":") if root.group(1) else ""
        p = re.escape(self.p)
        data = re.search(rf"<{p}sheetData\b[^>]*/>|<{p}sheetData\b[^>]*>(.*?)</{p}sheetData>", self.xml, re.S)
        if not data:
            raise SheetFileError(f"The tab {sheet['name']!r} has no cell data.")
        self.data_span = data.span()
        self.self_closing = data.group(1) is None
        self.data_open = re.match(rf"<{p}sheetData\b[^>]*", data.group(0)).group(0).rstrip("/") + ">"
        inner = data.group(1) or ""
        self.inner_start = data.start(1) if not self.self_closing else None
        self.rows = {}
        self.order = []
        for match in re.finditer(rf"<{p}row\b([^>]*?)(/)?>(?(2)|(.*?)</{p}row>)", inner, re.S):
            attrs, closed, body = match.group(1), match.group(2), match.group(3) or ""
            number = re.search(r'\br="(\d+)"', attrs)
            if not number:
                raise SheetFileError(f"The tab {sheet['name']!r} has rows without numbers, which this tool doesn't "
                                     "edit safely.")
            r = int(number.group(1))
            cells = {}
            for cell in re.finditer(rf"<{p}c\b([^>]*?)(?:/>|>(.*?)</{p}c>)", body, re.S):
                cattrs, cbody = cell.group(1), cell.group(2) or ""
                ref = re.search(r'\br="([A-Za-z]+\d+)"', cattrs)
                if not ref:
                    raise SheetFileError(f"Row {r} of {sheet['name']!r} has cells without references, which this "
                                         "tool doesn't edit safely.")
                col, _ = split_ref(ref.group(1))
                cells[col] = {"attrs": cattrs, "raw": cell.group(0), "text": self._value(cattrs, cbody),
                              "formula": bool(re.search(rf"<{p}f\b", cbody)),
                              "style": (re.search(r'\bs="(\d+)"', cattrs) or [None, None])[1],
                              "numeric": bool(re.search(rf"<{p}v>", cbody)) and not re.search(r'\bt="', cattrs)}
            self.rows[r] = {"attrs": attrs, "raw": match.group(0), "cells": cells, "closed": bool(closed)}
            self.order.append(r)

    def _value(self, attrs, body):
        kind = (re.search(r'\bt="(\w+)"', attrs) or [None, "n"])[1]
        p = re.escape(self.p)
        if kind == "inlineStr":
            return _xml_text("".join(re.findall(rf"<{p}t\b[^>]*>(.*?)</{p}t>", body, re.S)))
        value = re.search(rf"<{p}v>(.*?)</{p}v>", body, re.S)
        if not value:
            return ""
        raw = html.unescape(value.group(1))
        if kind == "s":
            try:
                return self.book.strings[int(raw)]
            except (ValueError, IndexError):
                return ""
        if kind in ("str", "e"):
            return _decode_x(raw)
        if kind == "b":
            return "TRUE" if raw.strip() == "1" else "FALSE"
        try:
            number = float(raw)
        except ValueError:
            return raw
        return str(int(number)) if number.is_integer() and abs(number) < 1e15 else raw

    def text(self, r, col):
        cell = self.rows.get(r, {}).get("cells", {}).get(col)
        return cell["text"] if cell else ""

    def filled(self, r, col):
        cell = self.rows.get(r, {}).get("cells", {}).get(col)
        return bool(cell and (cell["text"].strip() or cell["formula"]))

    def find_header(self, key_header, header_row=None):
        candidates = [header_row] if header_row else [r for r in self.order if r <= HEADER_SEARCH_ROWS]
        for r in candidates:
            for col, cell in self.rows.get(r, {}).get("cells", {}).items():
                if _norm(cell["text"]) == _norm(key_header):
                    return r
        where = f"row {header_row}" if header_row else f"the first {HEADER_SEARCH_ROWS} rows"
        raise SheetFileError(f"Couldn't find a {key_header!r} header in {where} of the tab {self.sheet['name']!r}.")

    def headers(self, header_row):
        out = {}
        for col, cell in sorted(self.rows.get(header_row, {}).get("cells", {}).items()):
            label = cell["text"].strip()
            if label:
                out.setdefault(_norm(label), []).append((col, label))
        return out

    def last_data_row(self, header_row):
        rows = [r for r in self.order if r > header_row and
                any(c["text"].strip() or c["formula"] for c in self.rows[r]["cells"].values())]
        return max(rows) if rows else header_row

    def style_above(self, r, col, header_row):
        """(style, numeric) of the nearest cell above with a value or a style: new cells follow it."""
        for above in sorted((x for x in self.order if header_row < x < r), reverse=True):
            cell = self.rows[above]["cells"].get(col)
            if cell and (cell["style"] is not None or cell["text"].strip()):
                return cell["style"], cell["numeric"]
        return None, False


# --------------------------------------------------------------------------- the plan

def _display(value):
    return "(link)" if re.match(r"https?://", value.strip()) else value


def plan(book, sheet_name, key_header, columns, rows, fill_headers=None, include_check_rows=False,
         header_row=None, check_reasons=None, key_column="inventory_number"):
    """What would change. `columns` maps inventory CSV column -> sheet header; `rows` are CSV dicts."""
    sheet = book.sheet(sheet_name)
    grid = Grid(book, sheet)
    header_row = grid.find_header(key_header, header_row)
    headers = grid.headers(header_row)

    def column_of(label):
        # "Size (B)" names the header and its column letter, for tabs with two columns headed the same.
        lettered = re.fullmatch(r"(.*\S)\s*\(\s*([A-Za-z]{1,3})\s*\)", label.strip())
        if lettered and _norm(lettered.group(1)) in headers:
            name, letters = lettered.group(1), lettered.group(2).upper()
            for col, text in headers[_norm(name)]:
                if col_letters(col) == letters:
                    return col
            raise SheetFileError(f"Column {letters} of the tab {sheet['name']!r} isn't headed {name!r}. "
                                 f"{name!r} is in column " +
                                 ", ".join(col_letters(c) for c, _ in headers[_norm(name)]) + ".")
        found = headers.get(_norm(label))
        if not found:
            raise SheetFileError(f"The tab {sheet['name']!r} has no {label!r} column. Its headers are: " +
                                 ", ".join(c[0][1] for c in headers.values()) + ".")
        if len(found) > 1:
            options = " or ".join(f"'{label} ({col_letters(c)})'" for c, _ in found)
            counts = "; ".join(f"column {col_letters(c)} has {sum(1 for r in grid.order if r > header_row and grid.filled(r, c))} "
                               f"filled cell(s) below the header" for c, _ in found)
            raise SheetFileError(f"The tab {sheet['name']!r} has {len(found)} columns headed {label!r}. "
                                 f"Say which one with its column letter: {options}. ({counts}. The dress data is "
                                 "usually the column filled down the whole list; a few cells usually mean a "
                                 "summary table beside it. Record the choice in her directions file.)")
        return found[0][0]

    key_col = column_of(key_header)
    if key_column not in columns:
        columns = {key_column: key_header, **columns}
    mapped = {}
    for csv_col, label in columns.items():
        col = column_of(label)
        if col in mapped.values():
            raise SheetFileError(f"Two inventory columns are mapped to the same sheet column {label!r}.")
        mapped[csv_col] = col
    if mapped[key_column] != key_col:
        raise SheetFileError(f"The tag number column ({key_column}) must map to {key_header!r}.")
    labels = {col: grid.text(header_row, col).strip() for col in mapped.values()}
    fillable = ({column_of(h) for h in fill_headers} if fill_headers is not None else set(mapped.values())) - {key_col}

    last = grid.last_data_row(header_row)
    index = {}
    for r in grid.order:
        if header_row < r <= last and grid.text(r, key_col).strip():
            index.setdefault(r, grid.text(r, key_col))

    add, fill, conflicts, held, unchanged = [], [], [], [], 0
    seen = {}
    next_row = last + 1
    for row in rows:
        key = (row.get(key_column) or "").strip()
        if not key:
            held.append({"tag_number": "", "reasons": ["no tag number"]})
            continue
        reasons = (check_reasons(row) if check_reasons else []) or []
        if reasons and not include_check_rows:
            held.append({"tag_number": key, "reasons": reasons,
                         "rows": [r for r, k in index.items() if _same_key(key, k)]})
            continue
        if any(_same_key(key, k) for k in seen):
            conflicts.append({"tag_number": key, "reason": "this tag number appears twice in the inventory"})
            continue
        seen[key] = True
        values = {csv_col: (row.get(csv_col) or "").strip() for csv_col in mapped}
        matches = [r for r, k in index.items() if _same_key(key, k)]
        if not matches:
            cells = {mapped[c]: v for c, v in values.items() if v}
            add.append({"tag_number": key, "row": next_row, "cells": cells})
            next_row += 1
            continue
        if len(matches) > 1:
            conflicts.append({"tag_number": key, "rows": matches,
                              "reason": f"{len(matches)} rows in the sheet have this tag number"})
            continue
        r = matches[0]
        cells, differ = {}, []
        for csv_col, value in values.items():
            col = mapped[csv_col]
            if not value or col == key_col:
                continue
            if grid.filled(r, col):
                current = grid.text(r, col)
                if _norm(current) != _norm(value) and not _same_key(current, value):
                    differ.append({"column": labels[col], "sheet": current, "inventory": value})
            elif col in fillable:
                cells[col] = value
        note = "" if _norm(grid.text(r, key_col)) == _norm(key) else \
            f"sheet writes the tag number as {grid.text(r, key_col)!r}"
        if differ:  # maybe a different dress with the same number: a person decides, nothing is filled
            conflicts.append({"tag_number": key, "rows": [r], "reason": "different values", "fields": differ})
        elif cells:
            fill.append({"tag_number": key, "row": r, "cells": cells, "note": note})
        else:
            unchanged += 1

    notes = []
    if add:
        # Only formulas in the last few data rows: those are the ones a new row below would continue. A stray
        # formula high up, or a summary block beside the data, isn't something to copy down.
        tail = [r for r in grid.order if header_row < r <= last][-5:]
        formula_cols = sorted({col for r in tail for col, cell in grid.rows[r]["cells"].items() if cell["formula"]})
        if formula_cols:
            names = [f"{grid.text(header_row, c).strip()} ({col_letters(c)})" if grid.text(header_row, c).strip()
                     else col_letters(c) for c in formula_cols]
            notes.append("Existing rows have formulas in " + ", ".join(names) + "; new rows leave those cells "
                         "empty. Copy the formula down in Excel or Sheets if they need it.")
    blocked = []
    for table in book.tables(sheet):
        xml = book.parts[table].decode("utf-8")
        ref = re.search(r'\bref="([^"]+)"', xml)
        totals = re.search(r'\btotalsRowCount="(\d+)"', xml)
        if ref and add:
            c1, r1, c2, r2 = _range(ref.group(1))
            if r1 == header_row and c1 <= key_col <= c2 and r2 >= last and totals and int(totals.group(1)) > 0:
                blocked.append("The inventory is an Excel table with a totals row, so new rows can't be added "
                               "below it safely. Fill-ins still work.")
    token_source = json.dumps({"file": book.digest, "sheet": sheet["name"], "add": add, "fill": fill},
                              sort_keys=True, default=str)
    return {"sheet": sheet["name"], "header_row": header_row, "last_data_row": last, "key_column": key_col,
            "labels": {str(c): l for c, l in labels.items()}, "add": add, "fill": fill, "conflicts": conflicts,
            "held": held, "unchanged": unchanged, "notes": notes, "blocked": blocked,
            "token": hashlib.sha256(token_source.encode("utf-8")).hexdigest()[:16]}


def describe(result):
    """Plain-language plan, without photo links."""
    labels = {int(c): l for c, l in result["labels"].items()}
    key_col = result["key_column"]

    def cells_text(cells):
        return "; ".join(f"{labels.get(int(c), col_letters(int(c)))}: {_display(v)}"
                         for c, v in sorted(cells.items(), key=lambda kv: int(kv[0])) if int(c) != key_col)

    lines = [f"Tab {result['sheet']!r}: headers in row {result['header_row']}, data through row "
             f"{result['last_data_row']}.",
             f"Add {len(result['add'])} new row(s), fill empty cells in {len(result['fill'])} row(s), "
             f"{len(result['conflicts'])} conflict(s) left for a person, {len(result['held'])} held back, "
             f"{result['unchanged']} already up to date."]
    if result["add"]:
        lines += ["", "Add:"] + [f"  row {a['row']}: {a['tag_number']}  {cells_text(a['cells'])}" for a in result["add"]]
    if result["fill"]:
        lines += ["", "Fill empty cells:"] + [f"  row {f['row']}: {f['tag_number']}  {cells_text(f['cells'])}" +
                                              (f" ({f['note']})" if f.get("note") else "") for f in result["fill"]]
    if result["conflicts"]:
        lines += ["", "Conflicts (nothing written for these):"]
        for c in result["conflicts"]:
            detail = "; ".join(f"{f['column']}: sheet {_display(f['sheet'])!r}, inventory {_display(f['inventory'])!r}"
                               for f in c.get("fields", []))
            rows = f" (rows {', '.join(map(str, c['rows']))})" if c.get("rows") else ""
            lines.append(f"  {c['tag_number']}{rows}: {c['reason']}" + (f": {detail}" if detail else ""))
    if result["held"]:
        lines += ["", "Held back (marked Check, so a person looks first):"]
        lines += [f"  {h['tag_number'] or '(no tag number)'}: {'; '.join(h['reasons'])}" +
                  (f" (already in the sheet, row {', '.join(map(str, h['rows']))}; not checked)" if h.get("rows") else
                   " (not in the sheet)" if h["tag_number"] else "") for h in result["held"]]
    for note in result["notes"] + result["blocked"]:
        lines += ["", note]
    return "\n".join(lines)



def still_to_check(result, copy_name=None, when=None):
    """A short Markdown record of the inventory dresses this update didn't put into the spreadsheet
    (held back for a person, or in conflict with the sheet), with why. None when there are none.
    No photo links: the reasons and values come from the plan, which has none."""
    if not result["held"] and not result["conflicts"]:
        return None
    def cell(text):
        return str(text).replace("|", "/").replace("\n", " ").strip()
    lines = ["# Not yet in the spreadsheet", ""]
    lines.append(f"Tab: {result['sheet']}" + (f" · Updated copy: {copy_name}" if copy_name else " · No copy was made")
                 + (f" · {when}" if when else ""))
    lines += ["", "This update didn't add or change these inventory dresses in the spreadsheet. Check each one, fix its "
              "reading or the sheet, then run the update again. Dresses already in the file are matched, never added "
              "twice.", ""]
    if result["held"]:
        def where(h):
            if h.get("rows"):
                return "yes, row " + ", ".join(map(str, h["rows"])) + "; its cells weren't checked or filled"
            return "no, not added" if h["tag_number"] else "-"
        lines += [f"## Marked Check ({len(result['held'])})", "", "| Tag number | In the sheet? | Why |", "| --- | --- | --- |"]
        lines += [f"| {cell(h['tag_number'] or '(no tag number)')} | {cell(where(h))} | {cell('; '.join(h['reasons']))} |"
                  for h in result["held"]]
        lines.append("")
    if result["conflicts"]:
        lines += [f"## The spreadsheet already says something else ({len(result['conflicts'])})", "",
                  "| Tag number | Rows | What differs |", "| --- | --- | --- |"]
        for c in result["conflicts"]:
            detail = "; ".join(f"{f['column']}: sheet {_display(f['sheet'])!r}, inventory {_display(f['inventory'])!r}"
                               for f in c.get("fields", [])) or c["reason"]
            lines.append(f"| {cell(c['tag_number'])} | {cell(', '.join(map(str, c.get('rows') or [])) or '-')} | {cell(detail)} |")
        lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- writing the copy

PLAIN_NUMBER = re.compile(r"-?(?:0|[1-9]\d{0,14})(?:\.\d{1,6})?")


def _new_cell(p, col, r, value, style, numeric=False):
    """A text cell, or a number cell when the column above holds numbers and the value is a plain number
    (no leading zeros, at most 15 digits), so it still adds up in formulas."""
    attrs = f' r="{col_letters(col)}{r}"' + (f' s="{style}"' if style is not None else "")
    if numeric and PLAIN_NUMBER.fullmatch(value.strip()):
        return f'<{p}c{attrs}><{p}v>{value.strip()}</{p}v></{p}c>'
    return (f'<{p}c{attrs} t="inlineStr"><{p}is><{p}t xml:space="preserve">{_cell_xml_text(value)}</{p}t>'
            f'</{p}is></{p}c>')


def _row_xml(grid, r, writes, header_row):
    p = grid.p
    existing = grid.rows.get(r)
    cells = dict(existing["cells"]) if existing else {}
    pieces = {col: cell["raw"] for col, cell in cells.items()}
    for col, value in writes.items():
        if col in cells and (cells[col]["text"].strip() or cells[col]["formula"]):
            raise SheetFileError(f"Refusing to overwrite {col_letters(col)}{r}, which already has a value.")
        style, numeric = grid.style_above(r, col, header_row)
        if col in cells and cells[col]["style"] is not None:
            style = cells[col]["style"]
        pieces[col] = _new_cell(p, col, r, value, style, numeric)
    attrs = existing["attrs"] if existing else f' r="{r}"'
    attrs = re.sub(r'\s+spans="[^"]*"', "", attrs)
    return f"<{p}row{attrs}>" + "".join(pieces[c] for c in sorted(pieces)) + f"</{p}row>"


def _grow(ref, old_last, new_last, key_col=None):
    c1, r1, c2, r2 = _range(ref)
    if r2 < old_last or new_last <= r2 or (key_col and not c1 <= key_col <= c2):
        return ref
    return _range_ref(c1, r1, c2, new_last)


def apply(book, result):
    """Bytes of the updated workbook. Only the tab's XML and ranges that end at the data change."""
    if result["blocked"] and result["add"]:
        raise SheetFileError(" ".join(result["blocked"]))
    sheet = book.sheet(result["sheet"])
    grid = Grid(book, sheet)
    header_row, old_last = result["header_row"], result["last_data_row"]
    writes = {}
    for item in result["add"] + result["fill"]:
        writes.setdefault(item["row"], {}).update({int(c): v for c, v in item["cells"].items()})
    for item in result["add"]:
        writes.setdefault(item["row"], {}).setdefault(result["key_column"], item["tag_number"])
    if not writes:
        return None
    new_last = max([old_last] + [a["row"] for a in result["add"]])

    pieces, numbers = [], sorted(set(grid.order) | set(writes))
    for r in numbers:
        pieces.append(_row_xml(grid, r, writes[r], header_row) if r in writes else grid.rows[r]["raw"])
    inner = "".join(pieces)
    p = grid.p
    start, end = grid.data_span
    xml = grid.xml[:start] + grid.data_open + inner + f"</{p}sheetData>" + grid.xml[end:]

    max_col = max([c for r in writes.values() for c in r] + [1])
    dim = re.search(rf'(<{re.escape(p)}dimension\b[^>]*\bref=")([^"]+)(")', xml)
    if dim:
        c1, r1, c2, r2 = _range(dim.group(2))
        grown = _range_ref(c1, r1, max(c2, max_col), max(r2, new_last))
        xml = xml[:dim.start(2)] + grown + xml[dim.end(2):]
    sheet_filter = re.search(rf'(<{re.escape(p)}autoFilter\b[^>]*\bref=")([^"]+)(")', xml)
    if sheet_filter and new_last > old_last:
        xml = xml[:sheet_filter.start(2)] + _grow(sheet_filter.group(2), old_last, new_last) + xml[sheet_filter.end(2):]

    parts = {sheet["part"]: xml.encode("utf-8")}
    if new_last > old_last:
        for table in book.tables(sheet):
            text = book.parts[table].decode("utf-8")
            ref = re.search(r'(\bref=")([^"]+)(")', text)
            if not ref:
                continue
            grown = _grow(ref.group(2), old_last, new_last, result["key_column"])
            if grown == ref.group(2):
                continue
            text = text[:ref.start(2)] + grown + text[ref.end(2):]
            inner_filter = re.search(r'(<(?:\w+:)?autoFilter\b[^>]*\bref=")([^"]+)(")', text)
            if inner_filter:
                text = text[:inner_filter.start(2)] + _grow(inner_filter.group(2), old_last, new_last) + \
                    text[inner_filter.end(2):]
            parts[table] = text.encode("utf-8")
        if sheet_filter:
            workbook = book.parts["xl/workbook.xml"].decode("utf-8")
            pattern = (r'(<(?:\w+:)?definedName\b(?=[^>]*\bname="_xlnm\._FilterDatabase")'
                       r'(?=[^>]*\blocalSheetId="' + str(sheet["index"]) + r'")[^>]*>[^<]*?\$)(\d+)(</)')
            match = re.search(pattern, workbook)
            # Like the sheet's own filter: extend a range that ends at the data, never shrink a longer one.
            if match and old_last <= int(match.group(2)) < new_last:
                workbook = workbook[:match.start(2)] + str(new_last) + workbook[match.end(2):]
                parts["xl/workbook.xml"] = workbook.encode("utf-8")

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for info in book.infos:
            data = parts.get(info.filename, book.parts[info.filename])
            copy = zipfile.ZipInfo(info.filename, info.date_time)
            copy.compress_type = info.compress_type
            copy.external_attr = info.external_attr
            copy.create_system = info.create_system
            archive.writestr(copy, data)
    data = out.getvalue()
    check(book, data, result, set(parts))
    return data


def check(book, data, result, changed):
    """Read the new file back: every written cell holds its value, and every other part is unchanged."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.testzip() is not None:
            raise SheetFileError("The updated workbook failed its own integrity check; nothing was saved.")
        names = archive.namelist()
        if names != [i.filename for i in book.infos]:
            raise SheetFileError("The updated workbook's parts differ from the original; nothing was saved.")
        for name in names:
            content = archive.read(name)
            if name.endswith((".xml", ".rels")) and name in changed:
                ET.fromstring(content)
            if name not in changed and content != book.parts[name]:
                raise SheetFileError(f"{name} changed unexpectedly; nothing was saved.")
    fresh = object.__new__(Book)
    fresh.path, fresh.infos = book.path, book.infos
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        fresh.parts = {n: archive.read(n) for n in archive.namelist()}
    fresh.sheets, fresh.strings, fresh.digest = book.sheets, book.strings, ""
    grid = Grid(fresh, fresh.sheet(result["sheet"]))
    for item in result["add"] + result["fill"]:
        for col, value in item["cells"].items():
            if grid.text(item["row"], int(col)) != value:
                raise SheetFileError(f"Row {item['row']} didn't read back as written; nothing was saved.")
