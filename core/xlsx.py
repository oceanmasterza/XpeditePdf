"""One selected PDF table as literal cells in a verified, in-memory XLSX."""

import re
from io import BytesIO
from math import ceil
from typing import NamedTuple
from unicodedata import combining, east_asian_width
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from .engine import guard

# Some readers also strip bare x005F_ from shared strings. Do not rewrite
# either spelling into something that different readers interpret differently.
_ESCAPE = re.compile(r"_x[0-9a-f]{4}_|x005f_", re.IGNORECASE | re.ASCII)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")
_MAX_PACKAGE = 2 << 20
_MAX_ROW_HEIGHT = 408
_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_SHEET = "xl/worksheets/sheet1.xml"
_STRINGS = "xl/sharedStrings.xml"
_FAILED = "The Excel workbook did not pass verification."
_META = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"


def _address(row, column):
    """One-based coordinates within the supported 128 columns."""
    prefix, letter = divmod(column - 1, 26)
    return (chr(64 + prefix) if prefix else "") + chr(65 + letter) + str(row)


def validate(rows):
    if type(rows) not in (tuple, list) or not 2 <= len(rows) <= 256:
        raise ValueError("Choose a table with 2 to 256 rows.")
    if type(rows[0]) not in (tuple, list) or not 2 <= len(rows[0]) <= 128:
        raise ValueError("Choose a table with 2 to 128 columns.")
    width = len(rows[0])
    if len(rows) * width > 900:
        raise ValueError("Choose a smaller table with at most 900 cells.")
    remaining = 128 * 1024
    for i, row in enumerate(rows, 1):
        if type(row) not in (tuple, list) or len(row) != width:
            raise ValueError(f"Row {i} does not match the table width.")
        for j, value in enumerate(row, 1):
            where = f"Cell {_address(i, j)} (row {i}, column {j})"
            if type(value) is not str:
                raise ValueError(f"{where} needs plain text.")
            if len(value) > 32767 or value.count("\n") > 253:
                raise ValueError(f"{where} exceeds Excel's character or line break limit.")
            if _CONTROL.search(value):
                raise ValueError(f"{where} contains an unsupported control or XML character.")
            if _ESCAPE.search(value):
                raise ValueError(f"{where} contains an ambiguous Excel escape sequence.")
            if len(value.encode("utf-16-le")) > 65534:
                raise ValueError(f"{where} exceeds Excel's 32,767 UTF-16 unit limit.")
            remaining -= len(value.encode("utf-8"))
            if remaining < 0:
                raise ValueError(f"{where} takes this table over the 128 KiB text limit.")


def _lengths(text):
    # Estimate display width for wrapping only. Never normalize stored text.
    return [
        sum(2 if east_asian_width(c) in "WF" else 1 for c in line.expandtabs(4) if not combining(c))
        for line in text.split("\n")
    ]


class Layout(NamedTuple):
    widths: list[int]
    heights: list[int]
    clip_cells: list[str]


def layout(rows):
    """Estimate wrapping for a validated table. Only height is capped, never text."""
    lengths = [[_lengths(v) for v in row] for row in rows]
    widths = [min(52, max(13, max(map(max, col)) + 3)) for col in zip(*lengths)]
    heights, clip_cells = [], []
    for i, row in enumerate(lengths, 1):
        height = 0
        for j, (parts, width) in enumerate(zip(row, widths, strict=True), 1):
            lines = sum(max(1, ceil(n / (width - 2))) for n in parts)
            needed = 7 + lines * 17
            if needed > _MAX_ROW_HEIGHT:
                clip_cells.append(_address(i, j))
            height = max(height, needed)
        heights.append(min(_MAX_ROW_HEIGHT, height))
    return Layout(widths, heights, clip_cells)


def write(stream, rows, cancel):
    """Borrow the output stream. No worksheet files are written to the temp directory."""
    guard(cancel)
    validate(rows)
    import xlsxwriter

    buffer = BytesIO()
    book = xlsxwriter.Workbook(
        buffer,
        dict(
            in_memory=True,
            strings_to_numbers=False,
            strings_to_urls=False,
            strings_to_formulas=False,
        ),
    )
    sheet = book.add_worksheet("Table")
    sheet.set_tab_color("#08796F")
    sheet.hide_gridlines(2)
    styles = [
        book.add_format(
            dict(
                num_format="@",
                text_wrap=True,
                valign="top",
                font_color="#19374A",
                border=1,
                border_color="#B7D8D3",
                bg_color=fill,
            )
        )
        for fill in ("#FFFFFF", "#EFF8F6")
    ]
    sizing = layout(rows)
    for j, width in enumerate(sizing.widths):
        sheet.set_column(j, j, width)
    for i, row in enumerate(rows):
        guard(cancel)
        sheet.set_row(i, sizing.heights[i])
        style = styles[i % 2]
        for j, value in enumerate(row):
            result = (
                sheet.write_string(i, j, value, style)
                if value
                else sheet.write_blank(i, j, None, style)
            )
            if result:
                raise ValueError(f"Excel cannot store cell {_address(i + 1, j + 1)} without loss.")
    guard(cancel)
    book.close()
    data = buffer.getvalue()
    verify(data, rows, cancel)
    guard(cancel)
    if stream.write(data) != len(data):
        raise OSError("Could not write the complete Excel workbook.")
    guard(cancel)


def _require(condition):
    if not condition:
        raise ValueError(_FAILED)


def _parts(data, strings, cancel):
    parts = {
        "[Content_Types].xml",
        "_rels/.rels",
        "xl/_rels/workbook.xml.rels",
        _SHEET,
        "xl/workbook.xml",
        "xl/styles.xml",
        "xl/theme/theme1.xml",
        "docProps/core.xml",
        "docProps/app.xml",
    }
    if strings:
        parts.add(_STRINGS)
    _require(type(data) is bytes and len(data) <= _MAX_PACKAGE and data.startswith(b"PK\x03\x04"))
    _require(data[-22:-18] == b"PK\x05\x06")
    result = {}
    with ZipFile(BytesIO(data)) as book:
        members = book.infolist()
        _require(not book.comment and len(members) == len(parts) and set(book.namelist()) == parts)
        _require(sum(m.file_size for m in members) <= _MAX_PACKAGE)
        for item in members:
            guard(cancel)
            _require(not item.comment and not item.extra and item.orig_filename == item.filename)
            xml = book.read(item)
            _require(b"<!" not in xml and b"\0" not in xml)
            node = ET.fromstring(xml)
            text = []
            for element in node.iter():
                tag = element.tag.rsplit("}", 1)[-1]
                _require(
                    tag not in ("f", "formula", "definedName", "hyperlink", "externalReference")
                )
                _require("TargetMode" not in element.attrib and "hidden" not in element.attrib)
                _require(not (element.tail or "").strip())
                if (element.text or "").strip():
                    text.append(element.text)
            # The only application-supplied text lives in the shared strings.
            # Neither document properties nor auxiliary parts may carry PDF data.
            if item.filename == "docProps/core.xml":
                _require(
                    len(text) == 2
                    and all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", x) for x in text)
                )
            elif item.filename == "docProps/app.xml":
                _require(
                    text
                    == [
                        "Microsoft Excel",
                        "0",
                        "false",
                        "Worksheets",
                        "1",
                        "Table",
                        "false",
                        "false",
                        "false",
                        "12.0000",
                    ]
                )
            elif item.filename not in (_SHEET, _STRINGS):
                _require(not text)
            result[item.filename] = node
    return result


def _relationships(parts, strings):
    root = [
        ("xl/workbook.xml", _OFFICE + "/officeDocument"),
        ("docProps/core.xml", _META),
        ("docProps/app.xml", _OFFICE + "/extended-properties"),
    ]
    book = [
        ("worksheets/sheet1.xml", _OFFICE + "/worksheet"),
        ("theme/theme1.xml", _OFFICE + "/theme"),
        ("styles.xml", _OFFICE + "/styles"),
    ]
    if strings:
        book.append(("sharedStrings.xml", _OFFICE + "/sharedStrings"))
    for path, targets in (("_rels/.rels", root), ("xl/_rels/workbook.xml.rels", book)):
        links = parts[path]
        _require(links.tag == _REL + "Relationships" and len(links) == len(targets))
        for i, (link, (target, kind)) in enumerate(zip(links, targets, strict=True), 1):
            _require(link.tag == _REL + "Relationship" and not len(link))
            _require(link.attrib == {"Id": f"rId{i}", "Target": target, "Type": kind})
    types = parts["[Content_Types].xml"]
    overrides = {
        item.get("PartName"): item.get("ContentType") for item in types if "PartName" in item.attrib
    }
    _require(
        set(overrides)
        == {"/" + key for key in parts if key.endswith(".xml") and key != "[Content_Types].xml"}
    )
    _require(len(types) == len(overrides) + 2)
    _require(
        overrides["/xl/workbook.xml"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
    )
    wb = parts["xl/workbook.xml"]
    _require(wb.tag == _MAIN + "workbook")
    _require(
        [n.tag for n in wb]
        == [_MAIN + n for n in ("fileVersion", "workbookPr", "bookViews", "sheets", "calcPr")]
    )
    sheets = wb.findall(f"{_MAIN}sheets/{_MAIN}sheet")
    _require(
        len(sheets) == 1
        and sheets[0].attrib == {"name": "Table", "sheetId": "1", f"{{{_OFFICE}}}id": "rId1"}
    )
    formats = parts["xl/styles.xml"].find(_MAIN + "cellXfs")
    _require(formats is not None and len(formats) == 3)
    for style in formats[1:]:
        alignment = style.find(_MAIN + "alignment")
        _require(
            style.get("numFmtId") == "164"
            and alignment is not None
            and alignment.get("wrapText") == "1"
        )
    code = parts["xl/styles.xml"].find(f"{_MAIN}numFmts/{_MAIN}numFmt")
    _require(code is not None and code.attrib == {"numFmtId": "164", "formatCode": "@"})


def _cells(parts, rows, strings, cancel):
    if strings:
        shared = parts[_STRINGS]
        count = sum(bool(value) for row in rows for value in row)
        _require(shared.tag == _MAIN + "sst" and len(shared) == len(strings))
        _require(shared.attrib == {"count": str(count), "uniqueCount": str(len(strings))})
        for item, value in zip(shared, strings, strict=True):
            _require(item.tag == _MAIN + "si" and len(item) == 1 and item.text is None)
            text = item[0]
            _require(text.tag == _MAIN + "t" and not len(text) and text.text == value)
            if value != value.strip():
                _require(text.get(_SPACE) == "preserve")

    sheet = parts[_SHEET]
    _require(sheet.tag == _MAIN + "worksheet")
    _require(
        [n.tag for n in sheet]
        == [
            _MAIN + n
            for n in (
                "sheetPr",
                "dimension",
                "sheetViews",
                "sheetFormatPr",
                "cols",
                "sheetData",
                "pageMargins",
            )
        ]
    )
    _require(all(el.tag == _MAIN + "v" or not el.text for el in sheet.iter()))
    dims = sheet.find(_MAIN + "dimension")
    _require(dims is not None and dims.get("ref") == "A1:" + _address(len(rows), len(rows[0])))
    data = sheet.findall(_MAIN + "sheetData")
    _require(len(data) == 1 and len(data[0]) == len(rows))
    _require(len(sheet.findall(".//" + _MAIN + "c")) == len(rows) * len(rows[0]))
    for i, (record, row) in enumerate(zip(data[0], rows, strict=True), 1):
        guard(cancel)
        _require(
            record.tag == _MAIN + "row" and record.get("r") == str(i) and len(record) == len(row)
        )
        for j, (cell, value) in enumerate(zip(record, row, strict=True), 1):
            attrs = {"r": _address(i, j), "s": str(1 + (i - 1) % 2)}
            if value:
                attrs["t"] = "s"
                _require(len(cell) == 1 and cell[0].tag == _MAIN + "v" and not len(cell[0]))
                _require(cell[0].text == str(strings[value]))
            else:
                _require(not len(cell))
            _require(cell.tag == _MAIN + "c" and cell.attrib == attrs)


def verify(data, rows, cancel):
    """Inspect only this exporter's bounded XLSX profile, independently of XlsxWriter."""
    guard(cancel)
    validate(rows)
    values = dict.fromkeys(value for row in rows for value in row if value)
    strings = {value: i for i, value in enumerate(values)}
    try:
        parts = _parts(data, strings, cancel)
        _relationships(parts, strings)
        _cells(parts, rows, strings, cancel)
    except (
        BadZipFile,
        ET.ParseError,
        ZlibError,
        EOFError,
        RuntimeError,
        LookupError,
    ) as exc:
        raise ValueError(_FAILED) from exc
    guard(cancel)
