"""A small .xlsx reader for tests, written against the file format (not against fgm.workbook)."""
import re
import zipfile
import xml.etree.ElementTree as ET

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "p": "http://schemas.openxmlformats.org/package/2006/relationships"}
RID = "{%s}id" % NS["r"]


def _unescape(text):
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), text)


def _col(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def read(path):
    """{sheet name: {"rows": [[text]], "types": {cell types}, "links": {ref: url}, "xml": root}} in tab order."""
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        for name in archive.namelist():
            if name.endswith((".xml", ".rels")):
                ET.fromstring(archive.read(name))  # every part is well-formed XML
        strings = [_unescape("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
                   for si in ET.fromstring(archive.read("xl/sharedStrings.xml")).findall("m:si", NS)]
        book = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = {r.get("Id"): r.get("Target") for r in
                ET.fromstring(archive.read("xl/_rels/workbook.xml.rels")).findall("p:Relationship", NS)}
        sheets = {}
        for sheet in book.find("m:sheets", NS):
            target = rels[sheet.get(RID)]
            part = target.lstrip("/") if target.startswith("/") else "xl/" + target
            root = ET.fromstring(archive.read(part))
            rows, types = [], set()
            for row in root.find("m:sheetData", NS):
                values = []
                for cell in row:
                    types.add(cell.get("t"))
                    index = _col(cell.get("r"))
                    values += [""] * (index - len(values))
                    v = cell.find("m:v", NS)
                    if cell.get("t") == "inlineStr":
                        values.append(_unescape("".join(t.text or "" for t in cell.iter("{%s}t" % NS["m"]))))
                    else:
                        values.append(strings[int(v.text)] if cell.get("t") == "s" else (v.text if v is not None else ""))
                rows.append(values)
            links = {}
            rel_part = part.replace("worksheets/", "worksheets/_rels/") + ".rels"
            if rel_part in archive.namelist():
                targets = {r.get("Id"): r.get("Target") for r in
                           ET.fromstring(archive.read(rel_part)).findall("p:Relationship", NS)}
                for link in root.iter("{%s}hyperlink" % NS["m"]):
                    links[link.get("ref")] = targets[link.get(RID)]
            sheets[sheet.get("name")] = {"rows": rows, "types": types, "links": links, "xml": root}
        return sheets
