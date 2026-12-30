"""Offline OpenDocument spreadsheets. Interpret cell values without evaluating formulas."""

import io
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

import pymupdf as pdf

from . import csv_import, xlsx
from .engine import guard
from .odf import FO, MAN, OFF, STYLE, TAB, TXT, literal
from .odf import parse_xml as _parse_xml
from .odf import xml as _xml
from .storage import publish
from .workspace_store import read_local

MIME = b"application/vnd.oasis.opendocument.spreadsheet"
_LIMIT = 16 * 1024**2
_INVALID = "Choose a self-contained ODS workbook with visible rectangular data and no formulas or embedded objects."


def _contents(rows, cancel):
    root = ET.Element(OFF + "document-content", {OFF + "version": "1.3"})
    styles = ET.SubElement(root, OFF + "automatic-styles")
    layout = xlsx.layout(rows)
    sheet = ET.SubElement(ET.SubElement(root, OFF + "body"), OFF + "spreadsheet")
    grid = ET.SubElement(sheet, TAB + "table", {TAB + "name": "Table"})

    def style(name, family, props):
        node = ET.SubElement(
            styles, STYLE + "style", {STYLE + "name": name, STYLE + "family": family}
        )
        ET.SubElement(node, STYLE + family + "-properties", props)
        return node

    for head in (False, True):
        node = style(
            "Header" if head else "Body",
            "table-cell",
            {
                FO + "border": "0.5pt solid #708c91",
                FO + "padding": "3pt",
                FO + "wrap-option": "wrap",
                FO + "background-color": "#deefed" if head else "#ffffff",
            },
        )
        ET.SubElement(
            node,
            STYLE + "text-properties",
            {FO + "font-weight": "bold" if head else "normal", FO + "font-size": "10pt"},
        )
    for i, width in enumerate(layout.widths):
        style(f"C{i}", "table-column", {STYLE + "column-width": f"{width * 6}pt"})
        ET.SubElement(grid, TAB + "table-column", {TAB + "style-name": f"C{i}"})
    header = ET.SubElement(grid, TAB + "table-header-rows")
    for i, row in enumerate(rows):
        guard(cancel)
        style(
            f"R{i}",
            "table-row",
            {
                STYLE + "row-height": f"{layout.heights[i]}pt",
                STYLE + "use-optimal-row-height": "true",
            },
        )
        record = ET.SubElement(
            header if not i else grid, TAB + "table-row", {TAB + "style-name": f"R{i}"}
        )
        for value in row:
            cell = ET.SubElement(
                record,
                TAB + "table-cell",
                {OFF + "value-type": "string", TAB + "style-name": "Header" if not i else "Body"},
            )
            for line in value.split("\n"):
                literal(ET.SubElement(cell, TXT + "p"), line)
    return _xml(root)


def _manifest():
    root = ET.Element(MAN + "manifest", {MAN + "version": "1.3"})
    for name, kind in [("/", MIME.decode()), ("content.xml", "text/xml")]:
        ET.SubElement(root, MAN + "file-entry", {MAN + "full-path": name, MAN + "media-type": kind})
    return _xml(root)


def write(stream, rows, cancel):
    guard(cancel)
    xlsx.validate(rows)
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("mimetype", MIME, compress_type=ZIP_STORED)
        z.writestr("META-INF/manifest.xml", _manifest())
        z.writestr("content.xml", _contents(rows, cancel))


def _package(raw, cancel):
    if not 0 < len(raw) <= _LIMIT:
        raise ValueError("Choose an ODS workbook up to 16 MiB.")
    try:
        with ZipFile(io.BytesIO(raw)) as z:
            parts = z.infolist()
            if len(parts) > 1024 or sum(p.file_size for p in parts) > 32 * 1024**2:
                raise ValueError(_INVALID)
            names = set()
            for p in parts:
                guard(cancel)
                name = p.filename.casefold()
                if (
                    name in names
                    or name.startswith(("basic/", "scripts/", "object "))
                    or p.flag_bits & 1
                    or p.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or p.file_size > _LIMIT
                ):
                    raise ValueError(_INVALID)
                names.add(name)
            if z.read("mimetype") != MIME:
                raise ValueError(_INVALID)
            manifest = _parse_xml(z.read("META-INF/manifest.xml"))
            if (
                manifest.tag != MAN + "manifest"
                or manifest.find(".//" + MAN + "encryption-data") is not None
            ):
                raise ValueError(_INVALID)
            root = _parse_xml(z.read("content.xml"))
            if (
                root.tag != OFF + "document-content"
                or root.find(".//" + OFF + "scripts/*") is not None
            ):
                raise ValueError(_INVALID)
            if "styles.xml" in z.namelist():
                # Check named styles too, so hidden sheets are never imported.
                styles = _parse_xml(z.read("styles.xml"))
                root.extend(styles.iter(STYLE + "style"))
            return root
    except (BadZipFile, KeyError, ET.ParseError, UnicodeError) as exc:
        raise ValueError(_INVALID) from exc


def verify(data, rows, cancel):
    guard(cancel)
    if len(data) > 2 << 20:
        raise ValueError("The saved spreadsheet is too large.")
    root = _package(data, cancel)
    with ZipFile(io.BytesIO(data)) as z:
        first = z.infolist()[0]
        if (
            first.filename != "mimetype"
            or first.compress_type != ZIP_STORED
            or first.extra
            or len(z.infolist()) != 3
            or z.read("META-INF/manifest.xml") != _manifest()
            or z.read("content.xml") != _contents(rows, cancel)
        ):
            raise ValueError("The spreadsheet changed during export.")
    if _sheets(root, cancel, exact=True) != [("Table", [list(row) for row in rows], {})]:
        raise ValueError("Could not verify spreadsheet cells.")


def _count(value, limit):
    if (
        not value.isascii()
        or not value.isdecimal()
        or len(value) > 8
        or not 1 <= int(value) <= limit
    ):
        raise ValueError("Unsupported spreadsheet repetition count.")
    return int(value)


def _text(node, depth=0):
    if depth > 20:
        raise ValueError(_INVALID)
    result = [node.text or ""]
    for child in node:
        if child.tag == TXT + "s":
            result.append(" " * _count(child.get(TXT + "c", "1"), 32767))
        elif child.tag == TXT + "tab":
            result.append("\t")
        elif child.tag == TXT + "line-break":
            result.append("\n")
        elif child.tag in (TXT + "span", TXT + "a"):
            result.append(_text(child, depth + 1))
        else:
            raise ValueError(_INVALID)
        result.append(child.tail or "")
    return "".join(result)


def _value(cell):
    if cell.tag not in (TAB + "table-cell", TAB + "covered-table-cell") or any(
        cell.get(TAB + key) is not None
        for key in (
            "formula",
            "number-matrix-columns-spanned",
            "number-matrix-rows-spanned",
        )
    ):
        raise ValueError("Replace formulas with their displayed values first.")
    if any(n.tag != TXT + "p" for n in cell):
        raise ValueError(_INVALID)
    if len(cell):
        # Bound expanded spaces before constructing repeated text.
        size = len(cell) - 1
        for item in cell.iter():
            size += len(item.text or "") + len(item.tail or "")
            if item.tag == TXT + "s":
                size += _count(item.get(TXT + "c", "1"), 32767)
            if size > 32767:
                raise ValueError("Spreadsheet cell exceeds the text limit.")
        return "\n".join(_text(p) for p in cell)
    for key in ("string-value", "date-value", "value", "time-value", "boolean-value"):
        if (raw := cell.get(OFF + key)) is not None:
            return raw
    return ""


def _spans(sheet, cancel):
    # A legitimate span has one empty covered cell at every non-origin position.
    covered = {}
    actual = set()
    r = 0
    for record in sheet.iter(TAB + "table-row"):
        guard(cancel)
        n = _count(record.get(TAB + "number-rows-repeated", "1"), 1048576)
        c = 0
        for cell in record:
            copies = _count(cell.get(TAB + "number-columns-repeated", "1"), 16384)
            width = _count(cell.get(TAB + "number-columns-spanned", "1"), 128)
            height = _count(cell.get(TAB + "number-rows-spanned", "1"), 10000)
            if cell.tag == TAB + "covered-table-cell":
                if (
                    width * height != 1
                    or r + n > 10000
                    or c + copies > 128
                    or len(actual) + n * copies > 50000
                ):
                    raise ValueError(_INVALID)
                actual.update((y, x) for y in range(r, r + n) for x in range(c, c + copies))
            elif width * height > 1:
                if (
                    (r == 0 and height > 1)
                    or copies * n != 1
                    or c + width > 128
                    or r + height > 10000
                    or len(covered) + width * height > 50000
                ):
                    raise ValueError(
                        "Choose a smaller merged region within the header or within the data."
                    )
                for y in range(r, r + height):
                    for x in range(c, c + width):
                        if (y, x) in covered:
                            raise ValueError("Overlapping merged cells.")
                        if (y, x) != (r, c):
                            covered[y, x] = (r, c)
            c += copies
        r += n
    if actual != covered.keys():
        raise ValueError("Inconsistent merged cells.")
    return covered


def _page_spans(records, offset, covered):
    mapped = {}
    for r, row in enumerate(records):
        for c in range(len(row)):
            key = (0 if not r else r + offset, c)
            if key in covered:
                y, x = covered[key]
                if r and y <= offset:
                    raise ValueError(
                        "A merged cell crosses a page break. Split it in a copy first."
                    )
                mapped[r, c] = (y - offset if y else 0, x)
    return mapped


def _check_merged(page, xs, records, cancel):
    top = csv_import._MARGIN
    text = page.get_textpage()
    for row in records:
        guard(cancel)
        bottom = top + csv_import._height(row)
        for col, value in enumerate(row):
            rect = pdf.Rect(xs[col], top, xs[col + 1], bottom)
            if page.get_textbox(rect, textpage=text) != value:
                return False
        top = bottom
    return True


def _sheets(root, cancel, *, exact=False):
    book = root.find(OFF + "body/" + OFF + "spreadsheet")
    if book is None:
        raise ValueError(_INVALID)
    sheets = []
    remaining = 50000
    chars = 2_000_000
    hidden = set()
    parents = {}
    for style in root.iter(STYLE + "style"):
        if style.get(STYLE + "family") != "table":
            continue
        key = style.get(STYLE + "name")
        props = style.find(STYLE + "table-properties")
        if props is not None and props.get(TAB + "display", "true") not in ("true", "1"):
            hidden.add(key)
        if parent := style.get(STYLE + "parent-style-name"):
            parents[key] = parent
    for sheet in book.findall(TAB + "table"):
        guard(cancel)
        name = sheet.get(TAB + "name")
        if (
            not name
            or len(name) > 256
            or len(sheets) >= 64
            or sheet.get(TAB + "display", "true") not in ("true", "1")
        ):
            raise ValueError(_INVALID)
        key = sheet.get(TAB + "style-name")
        seen = set()
        while key:
            if key in hidden or key in seen:
                raise ValueError(_INVALID)
            seen.add(key)
            key = parents.get(key)
        rows = []
        empty_rows = 0
        covered = _spans(sheet, cancel)
        for group in sheet:
            if (
                group.tag == TAB + "table-column"
                and group.get(TAB + "visibility", "visible") == "visible"
            ):
                continue
            if group.tag in (TAB + "table-header-rows", TAB + "table-rows"):
                records = group
            elif group.tag == TAB + "table-row":
                records = (group,)
            else:
                raise ValueError(_INVALID)
            for record in records:
                guard(cancel)
                if (
                    record.tag != TAB + "table-row"
                    or record.get(TAB + "visibility", "visible") != "visible"
                ):
                    raise ValueError(_INVALID)
                n = _count(record.get(TAB + "number-rows-repeated", "1"), 1048576)
                row = []
                gaps = 0
                for cell in record:
                    guard(cancel)
                    value = _value(cell)
                    copies = _count(cell.get(TAB + "number-columns-repeated", "1"), 16384)
                    if cell.tag == TAB + "covered-table-cell" and (
                        value or any(key.startswith(OFF) for key in cell.attrib)
                    ):
                        raise ValueError("A merged cell contains hidden data.")
                    if not value and not exact and cell.tag != TAB + "covered-table-cell":
                        gaps += copies
                        continue
                    chars -= len(value) * copies * n
                    if len(row) + gaps + copies > 128 or chars < 0:
                        raise ValueError("Import up to 128 columns and two million characters.")
                    row.extend([""] * gaps)
                    gaps = 0
                    row.extend([value] * copies)
                if not row:
                    empty_rows += n
                    continue
                if len(rows) + n + empty_rows > 10000:
                    raise ValueError("Choose up to 10,000 rows per sheet.")
                rows.extend([[]] * empty_rows)
                empty_rows = 0
                rows.extend([row] * n)
        width = max(map(len, rows), default=0)
        remaining -= width * len(rows)
        if remaining < 0 or width < 2 or len(rows) < 2 or (not exact and not any(rows[0])):
            raise ValueError(
                "Each sheet needs a header and data with at least two columns. Import up to 50,000 cells."
            )
        sheets.append((name, [row + [""] * (width - len(row)) for row in rows], covered))
    if not sheets:
        raise ValueError(_INVALID)
    return sheets


def create(final, source, cancel, progress):
    path = Path(source).absolute()
    if path.suffix.lower() != ".ods":
        raise ValueError(_INVALID)
    with read_local(path) as stream:
        raw = stream.read(_LIMIT + 1)
        sheets = _sheets(_package(raw, cancel), cancel)
        font = pdf.Font("helv")
        plan = []
        outline = []
        for name, rows, covered in sheets:
            paper, xs, pages = csv_import._layout(rows, font, cancel)
            outline.append([1, name, len(plan) + 1])
            offset = 0
            for records in pages:
                plan.append((paper, xs, records, _page_spans(records, offset, covered)))
                offset += len(records) - 1
            if len(plan) > 1000:
                raise ValueError("Choose a workbook with up to 1,000 output pages.")
        count = len(plan)
        progress(0, 2 * count)

        def check():
            guard(cancel)
            stream.seek(0)
            if stream.read(_LIMIT + 1) != raw:
                raise ValueError("The workbook changed during import.")
            guard(cancel)

        with publish(final, verify=check) as staged:
            with pdf.open() as doc:
                for i, ((width, height), xs, records, covered) in enumerate(plan, 1):
                    guard(cancel)
                    page = doc.new_page(width=width, height=height)
                    csv_import._draw(page, xs, records, font, cancel, covered=covered)
                    progress(i, 2 * count)
                doc.set_toc(outline)
                guard(cancel)
                doc.save(staged, garbage=1, deflate=True)
            with pdf.open(staged) as doc:
                if doc.is_repaired or len(doc) != count or doc.get_toc() != outline:
                    raise ValueError("Could not verify worksheet pages.")
                for i, (page, (_, xs, records, covered)) in enumerate(
                    zip(doc, plan, strict=True), 1
                ):
                    guard(cancel)
                    if covered:
                        valid = _check_merged(page, xs, records, cancel)
                    else:
                        tables = csv_import.extract(page, cancel)
                        valid = len(tables) == 1 and tables[0]["rows"] == records
                    if not valid:
                        raise ValueError(f"Could not verify spreadsheet cells on page {i}.")
                    progress(count + i, 2 * count)
    return dict(path=str(final), count=count)
