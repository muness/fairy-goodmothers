"""Write the donation inventory as a native Excel workbook (.xlsx), using only the standard library.

Two tabs, same rows in the same order:

    Inventory   seven columns, one row per dress: Tag number, Brand, Style, Tagged color, US size,
                Check ("Check" or "No flags") and Photo (one link, labeled "not confirmed" when the intake
                didn't confirm that photo belongs to the dress).
    Metadata    "Tag number", two summaries ("What to check", "Brand from"), then every original column
                with its original name and exact value, including columns this module doesn't know about.

Every cell is written as text (never a number, date or formula), so inventory numbers, barcodes and
retailer IDs keep their leading zeros and long digits. "No flags" means only that the intake saved no
doubt about the row; it is not a verification. Runs on Python 3.9+ with nothing to install.
"""
import csv
import io
import os
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

INVENTORY_SHEET = "Inventory"
METADATA_SHEET = "Metadata"
INVENTORY_HEADERS = ("Tag number", "Brand", "Style", "Tagged color", "US size", "Check", "Photo")
SUMMARY_HEADERS = ("Tag number", "What to check", "Brand from")
CHECK, NO_FLAGS = "Check", "No flags"
MAX_CELL = 32767          # Excel's limit on characters in one cell
MAX_LINK = 2079           # Excel's limit on a hyperlink address
FIXED_TIME = (2026, 1, 1, 0, 0, 0)

FIELD_NAMES = {"inventory_number": "tag number", "style": "style", "tagged_color": "color", "us_size": "size",
               "retail_id": "retail ID", "code128_value": "barcode text", "tag_qr_url": "QR link"}
BRAND_FROM = {"verified": "Retailer page (verified)", "probable": "Retailer match (likely)",
              "user_reported": "Volunteer reported", "not_observed": "Not found"}
_FIELDS = r"[a-z0-9_]+(?:, [a-z0-9_]+)*"


class WorkbookError(Exception):
    pass


# --------------------------------------------------------------------------- the Inventory row and its summaries

def _friendly(names):
    return ", ".join(FIELD_NAMES.get(n, n.replace("_", " ")) for n in names)


def _brand(row):
    brand = (row.get("brand") or "").strip()
    status = (row.get("brand_status") or "").strip()
    reported = (row.get("reported_brand") or "").strip()
    reasons = []
    if not brand and reported:
        return reported, BRAND_FROM["user_reported"], reasons
    source = BRAND_FROM.get(status, status.replace("_", " ").capitalize()) if (brand or status) else ""
    if reported and brand and status != "user_reported":
        a, b = reported.casefold(), brand.casefold()
        if a in b or b in a:
            source += "; volunteer agrees"
        else:
            reasons.append(f"brand: volunteer reported {reported}")
    return brand, source, reasons


def check_reasons(row, fields=None):
    """Short reasons a person should look at this row, from the intake's own review fields. [] = no flags.

    With fields (the inventory columns about to be written somewhere), only doubts about those fields count,
    plus problems with the whole row: a photo that needs a person, an unconfirmed photo link, a missing or
    repeated tag number. A doubtful barcode doesn't hold back a row that only writes the tag number and size.
    """
    relevant = (lambda names: list(names)) if fields is None else (lambda names: [n for n in names if n in fields])
    note = row.get("review_note") or ""
    reasons = []
    uncertain = list(dict.fromkeys(re.findall(r"(?:^|; )photo (\d+) \([a-z]+\) linked by", note)))
    if uncertain:
        reasons.append("photo link not confirmed (photo " + ", ".join(uncertain) + ")")
    elif (row.get("photo_association") or "").strip() == "uncertain":
        reasons.append("photo link not confirmed")
    review = list(dict.fromkeys(re.findall(r"(?:^|; )photo (\d+) marked for a person to review", note)))
    if review:
        reasons.append("photo " + ", ".join(review) + " needs a person")
    if "inventory_number" in row and not row["inventory_number"].strip():
        reasons.append("tag number not read")
    elif re.search(r"(?:^|; )inventory number not read", note):
        reasons.append("tag number not read")
    if re.search(r"(?:^|; )inventory number appears on more than one item", note):
        reasons.append("tag number on more than one dress")
    unsure = (row.get("uncertain_fields") or "").split()
    if not unsure:
        found = re.search(r"(?:^|; )check (" + _FIELDS + r")(?=;|$)", note)
        unsure = found.group(1).split(", ") if found else []
    if relevant(unsure):
        reasons.append("unsure: " + _friendly(relevant(unsure)))
    unreadable = re.search(r"(?:^|; )not readable in photos: (" + _FIELDS + r")(?=;|$)", note)
    if unreadable and relevant(unreadable.group(1).split(", ")):
        reasons.append("not readable: " + _friendly(relevant(unreadable.group(1).split(", "))))
    conflicts = relevant(dict.fromkeys(re.findall(r"(?:^|; )conflicting readings: ([a-z0-9_]+):", note)))
    if conflicts:
        reasons.append("photos disagree: " + _friendly(conflicts))
    for column, label, field in (("tag_style_check", "style", "style"), ("tag_color_check", "color", "tagged_color")):
        if (row.get(column) or "").strip() == "mismatch" and relevant([field]):
            reasons.append(f"retailer page shows a different {label}")
    if (row.get("tag_size_check") or "").strip() == "not_offered" and relevant(["us_size"]):
        reasons.append("size not offered on retailer page")
    if fields is None:
        if (row.get("enrichment_status") or "").strip() in ("conflict", "ambiguous"):
            reasons.append("retailer match unclear")
        reasons += _brand(row)[2]
        if note.strip() and not reasons:
            reasons.append("see review_note")
    return reasons


def _unconfirmed_positions(row):
    note = row.get("review_note") or ""
    return set(re.findall(r"(?:^|; )photo (\d+) (?:\([a-z]+\) linked by|marked for a person to review)", note))


def _photo(row):
    """(label, link) for one photo: the tag photo, else the dress photo, else the first photo of the dress.

    "not confirmed" is added when the intake didn't confirm that this photo shows this dress. When the row
    can't tell which of its photos were unconfirmed, any uncertain link on the row marks the photo.
    """
    choices = (("tag_photo_url", "tag_photo_positions", "Tag photo"),
               ("overall_photo_url", "overall_photo_positions", "Dress photo"))
    label = link = position = ""
    for column, positions, name in choices:
        if (row.get(column) or "").strip():
            label, link = name, row[column].strip()
            position = ((row.get(positions) or "").split() or [""])[0]
            break
    else:
        links = (row.get("photo_links") or "").split()
        if not links:
            return "", ""
        label, link = "Photo", links[0]
    association = (row.get("photo_association") or "").strip()
    unconfirmed = _unconfirmed_positions(row)
    if (position and position in unconfirmed) or (association not in ("", "confirmed") and
                                                  (not position or not unconfirmed)):
        label += " (not confirmed)"
    return label, link


def inventory_row(row):
    """The Inventory tab's seven values for one original row (a dict of column -> text), plus its photo link."""
    label, link = _photo(row)
    values = [row.get("inventory_number", ""), _brand(row)[0], row.get("style", ""), row.get("tagged_color", ""),
              row.get("us_size", ""), CHECK if check_reasons(row) else NO_FLAGS, label]
    return values, link


def summary_cells(row):
    """The Metadata tab's first three cells: Tag number, What to check, Brand from."""
    return [row.get("inventory_number", ""), "; ".join(check_reasons(row)), _brand(row)[1]]


# --------------------------------------------------------------------------- reading a CSV exactly

def read_csv(path):
    """(header, rows) with every value exactly as in the file. Extra cells get their own named columns."""
    with open(path, newline="", encoding="utf-8-sig") as handle:
        lines = [r for r in csv.reader(handle) if r]
    if not lines:
        raise WorkbookError(f"{path} is empty.")
    header, rows = list(lines[0]), [list(r) for r in lines[1:]]
    width = max([len(header)] + [len(r) for r in rows])
    header += [f"extra_column_{n}" for n in range(len(header) + 1, width + 1)]
    header = [h if h.strip() else f"unnamed_column_{n}" for n, h in enumerate(header, 1)]
    return header, [r + [""] * (width - len(r)) for r in rows]


# --------------------------------------------------------------------------- XML

def _text(value):
    text = "" if value is None else str(value)
    if len(text) > MAX_CELL:
        raise WorkbookError(f"A value has {len(text)} characters; Excel allows {MAX_CELL} in one cell.")
    text = re.sub(r"_(x[0-9A-Fa-f]{4}_)", r"_x005F_\1", text)       # keep literal _xHHHH_ as typed
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]", lambda m: "_x%04X_" % ord(m.group(0)), text)
    return escape(text).replace("\r", "&#13;")


def _col(n):
    name = ""
    while n:
        n, rem = divmod(n - 1, 26)
        name = chr(65 + rem) + name
    return name


def _attr(value):
    return escape(str(value), {'"': "&quot;"})


class _Strings:
    def __init__(self):
        self.index, self.items, self.count = {}, [], 0

    def __call__(self, value):
        value = "" if value is None else str(value)
        self.count += 1
        if value not in self.index:
            self.index[value] = len(self.items)
            self.items.append(value)
        return self.index[value]

    def xml(self):
        body = "".join(f'<si><t xml:space="preserve">{_text(v)}</t></si>' for v in self.items)
        return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<sst xmlns="{_MAIN}" count="{self.count}" '
                f'uniqueCount="{len(self.items)}">{body}</sst>')


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"

# cellXfs: 0 default, 1 text, 2 header, 3 wrapped text, 4 Check (highlighted), 5 link
_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="{_MAIN}">
<fonts count="3"><font><sz val="10"/><name val="Arial"/><family val="2"/></font>\
<font><b/><sz val="10"/><name val="Arial"/><family val="2"/></font>\
<font><u/><sz val="10"/><color rgb="FF0563C1"/><name val="Arial"/><family val="2"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>\
<fill><patternFill patternType="solid"><fgColor rgb="FFD9E1F2"/><bgColor indexed="64"/></patternFill></fill>\
<fill><patternFill patternType="solid"><fgColor rgb="FFFFF2CC"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>\
<border><left/><right/><top/><bottom style="thin"><color rgb="FF8EA9DB"/></bottom><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="6"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>\
<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1">\
<alignment vertical="top"/></xf>\
<xf numFmtId="49" fontId="1" fillId="2" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" \
applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>\
<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1">\
<alignment vertical="top" wrapText="1"/></xf>\
<xf numFmtId="49" fontId="1" fillId="3" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" \
applyAlignment="1"><alignment vertical="top"/></xf>\
<xf numFmtId="49" fontId="2" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" \
applyAlignment="1"><alignment vertical="top"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def _width(header, values, low, high):
    longest = max([len(header)] + [max((len(p) for p in str(v).splitlines()), default=0) for v in values])
    return max(low, min(high, longest + 2))


def _sheet(strings, header, rows, styles, widths, freeze_cols, selected, links=()):
    """rows: lists of text; styles: per-row lists of style ids; links: [(cell ref, rId)]."""
    last = f"{_col(len(header))}{len(rows) + 1}"
    out = []
    for r, (values, row_styles) in enumerate(zip([header] + rows, [[2] * len(header)] + styles), 1):
        cells = "".join(f'<c r="{_col(c)}{r}" s="{s}" t="s"><v>{strings(v)}</v></c>'
                        for c, (v, s) in enumerate(zip(values, row_styles), 1))
        height = ' ht="30" customHeight="1"' if r == 1 else ""
        out.append(f'<row r="{r}"{height}>{cells}</row>')
    top_left = f"{_col(freeze_cols + 1)}2"
    pane_name = "bottomRight" if freeze_cols else "bottomLeft"
    split = 'xSplit="%d" ' % freeze_cols if freeze_cols else ""
    pane = (f'<pane {split}ySplit="1" topLeftCell="{top_left}" activePane="{pane_name}" state="frozen"/>')
    if freeze_cols:
        pane += '<selection pane="topRight"/><selection pane="bottomLeft"/>'
    pane += f'<selection pane="{pane_name}" activeCell="{top_left}" sqref="{top_left}"/>'
    cols = "".join(f'<col min="{n}" max="{n}" width="{w}" customWidth="1"/>' for n, w in enumerate(widths, 1))
    tab = 'tabSelected="1" ' if selected else ""
    hyperlinks = ("<hyperlinks>" + "".join(f'<hyperlink ref="{ref}" r:id="{rid}"/>' for ref, rid in links)
                  + "</hyperlinks>") if links else ""
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet xmlns="{_MAIN}" xmlns:r="{_REL}">'
            f'<dimension ref="A1:{last}"/><sheetViews><sheetView {tab}workbookViewId="0">{pane}</sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="13"/>'
            f'<cols>{cols}</cols><sheetData>{"".join(out)}</sheetData><autoFilter ref="A1:{last}"/>{hyperlinks}'
            '<pageMargins left="0.5" right="0.5" top="0.75" bottom="0.75" header="0.3" footer="0.3"/>'
            '<pageSetup orientation="landscape"/>'
            f'<ignoredErrors><ignoredError sqref="A1:{last}" numberStoredAsText="1"/></ignoredErrors></worksheet>')


def build(header, rows, description=""):
    """Return the .xlsx bytes for these original columns and rows (lists of text, same length as header)."""
    header = [str(h) for h in header]
    rows = [["" if v is None else str(v) for v in r] for r in rows]
    if any(len(r) != len(header) for r in rows):
        raise WorkbookError("Every row needs one value per column.")
    if len(rows) + 1 > 1048576 or len(header) + 1 > 16384:
        raise WorkbookError("Too many rows or columns for one Excel sheet.")
    first = {}
    for n, name in enumerate(header):
        first.setdefault(name, n)
    strings = _Strings()

    summary, links, styles, meta_rows = [], [], [], []
    for r, values in enumerate(rows, 2):
        row = {name: values[n] for name, n in first.items()}
        cells, link = inventory_row(row)
        summary.append(cells)
        meta_rows.append(summary_cells(row) + values)
        styles.append([1, 1, 1, 1, 1, 4 if cells[5] == CHECK else 1, 5 if link else 1])
        if link and len(link) <= MAX_LINK and re.match(r"https?://", link):
            links.append((f"G{r}", link))
        elif link:
            styles[-1][6] = 1
            cells[6] += " - link on Metadata tab"
    inv_widths = [_width(h, [s[n] for s in summary], low, high) for n, (h, low, high) in enumerate(
        zip(INVENTORY_HEADERS, (11, 14, 10, 12, 8, 10, 11), (14, 32, 18, 20, 10, 10, 26)))]
    meta_header = list(SUMMARY_HEADERS) + header
    meta_widths = [_width(h, [m[n] for m in meta_rows], 8, 50) for n, h in enumerate(meta_header)]

    sheet1 = _sheet(strings, list(INVENTORY_HEADERS), summary, styles, inv_widths, 0, True,
                    [(ref, f"rId{n}") for n, (ref, _link) in enumerate(links, 1)])
    sheet2 = _sheet(strings, meta_header, meta_rows, [[1] * len(meta_header) for _ in meta_rows], meta_widths, 1,
                    False)
    inv_last = f"$G${len(rows) + 1}"
    meta_last = f"${_col(len(meta_header))}${len(rows) + 1}"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/'
            'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-'
            'package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'spreadsheetml.sheet.main+xml"/>'
            + "".join(f'<Override PartName="/xl/worksheets/sheet{n}.xml" ContentType="application/vnd.openxmlformats-'
                      'officedocument.spreadsheetml.worksheet+xml"/>' for n in (1, 2))
            + '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'spreadsheetml.styles+xml"/><Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/><Override PartName="/docProps/core.xml" '
            'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/><Override PartName="/docProps/'
            'app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/></Types>'),
        "_rels/.rels": (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{_PKG}">'
            f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/'
            'core-properties" Target="docProps/core.xml"/>'
            f'<Relationship Id="rId3" Type="{_REL}/extended-properties" Target="docProps/app.xml"/></Relationships>'),
        "docProps/core.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<cp:coreProperties xmlns:cp="http://schemas.'
            'openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<dc:title>Fairy Goodmothers donation inventory</dc:title>'
            f'<dc:description>{_text(description)}</dc:description><dc:creator>Fairy Goodmothers inventory tools'
            f'</dc:creator><dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>'),
        "docProps/app.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Properties xmlns="http://schemas.openxmlformats.'
            'org/officeDocument/2006/extended-properties"><Application>Fairy Goodmothers inventory tools'
            '</Application></Properties>'),
        "xl/workbook.xml": (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<workbook xmlns="{_MAIN}" xmlns:r="{_REL}">'
            '<bookViews><workbookView activeTab="0"/></bookViews><sheets>'
            f'<sheet name="{INVENTORY_SHEET}" sheetId="1" r:id="rId1"/>'
            f'<sheet name="{METADATA_SHEET}" sheetId="2" r:id="rId2"/></sheets><definedNames>'
            f'<definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">{INVENTORY_SHEET}!$A$1:{inv_last}'
            f'</definedName><definedName name="_xlnm._FilterDatabase" localSheetId="1" hidden="1">{METADATA_SHEET}!'
            f'$A$1:{meta_last}</definedName></definedNames></workbook>'),
        "xl/_rels/workbook.xml.rels": (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{_PKG}">'
            f'<Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{_REL}/worksheet" Target="worksheets/sheet2.xml"/>'
            f'<Relationship Id="rId3" Type="{_REL}/styles" Target="styles.xml"/>'
            f'<Relationship Id="rId4" Type="{_REL}/sharedStrings" Target="sharedStrings.xml"/></Relationships>'),
        "xl/styles.xml": _STYLES,
        "xl/worksheets/sheet1.xml": sheet1,
        "xl/worksheets/sheet2.xml": sheet2,
        "xl/sharedStrings.xml": strings.xml(),
    }
    if links:
        parts["xl/worksheets/_rels/sheet1.xml.rels"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{_PKG}">'
            + "".join(f'<Relationship Id="rId{n}" Type="{_REL}/hyperlink" Target="{_attr(link)}" '
                      'TargetMode="External"/>' for n, (_ref, link) in enumerate(links, 1))
            + "</Relationships>")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            info = zipfile.ZipInfo(name, FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


def counts(header, rows):
    first = {}
    for n, name in enumerate(header):
        first.setdefault(name, n)
    flagged = sum(1 for r in rows if check_reasons({name: r[n] for name, n in first.items()}))
    return {"rows": len(rows), "rows_to_check": flagged, "rows_without_flags": len(rows) - flagged,
            "metadata_columns": len(header)}


def _write_private(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def save(path, header, rows, description="", writer=None):
    """Write the workbook (owner-only file) and return its counts with the resolved path."""
    data = build(header, rows, description)
    (writer or _write_private)(Path(path), data)
    return {"file": str(Path(path).resolve()), **counts(header, rows)}


def from_dicts(rows, columns):
    """(header, rows) for dict rows: the given columns first, then any other keys in first-seen order."""
    header = list(columns)
    for row in rows:
        for key in row:
            if key not in header:
                header.append(key)
    return header, [["" if row.get(c) is None else str(row.get(c)) for c in header] for row in rows]
