"""ODS literals, independent package checks and staged spreadsheet pagination."""

import copy
import io
from contextlib import closing
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest

from core import creation, ods, table_export
from core.engine import Session

ROWS = [["Order", "Value", "Notes"], ["0012", "=1+2", "First\nsecond"], ["0098", "-2", "5% growth"]]


def write(path, rows=ROWS):
    with path.open("wb") as stream:
        ods.write(stream, rows, Event())
    ods.verify(path.read_bytes(), rows, Event())


def change(path, func):
    with ZipFile(path) as z:
        parts = {k: z.read(k) for k in z.namelist()}
    root = ET.fromstring(parts["content.xml"])
    func(root)
    parts["content.xml"] = ET.tostring(root, encoding="utf-8")
    with ZipFile(path, "w") as z:
        for k, v in parts.items():
            z.writestr(k, v)


def receive(path, target, cancel=None, progress=lambda *_: None):
    return creation.create(target, cancel or Event(), progress, ods=path)


def test_literal_roundtrip(tmp_path):
    path = tmp_path / "sample.ods"
    write(path)
    with ZipFile(path) as z:
        assert (
            z.infolist()[0].filename == "mimetype" and z.infolist()[0].compress_type == ZIP_STORED
        )
        assert z.read("mimetype") == b"application/vnd.oasis.opendocument.spreadsheet"
        root = ET.fromstring(z.read("content.xml"))
        cells = root.findall(".//{*}table-cell")
        assert len(cells) == 9 and all(
            cell.get(ods.OFF + "value-type") == "string" for cell in cells
        )
        assert not any(cell.get(ods.TAB + "formula") for cell in cells)
    output = tmp_path / "table.pdf"
    assert receive(path, output)["count"] == 1
    with closing(Session(output)) as session:
        params = dict(index=0, revision=0, fmt="ods")
        meta, _ = table_export.inspect(session, Event(), lambda *_: None, **params)
        assert meta["tables"][0]["rows"] == ROWS
        token = meta["tables"][0]["token"]
        again = tmp_path / "again.ods"
        with pytest.raises(ValueError):
            table_export.save(
                session,
                Event(),
                lambda *_: None,
                path=tmp_path / "other.xlsx",
                token=token,
                index=0,
                revision=0,
            )
        table_export.save(session, Event(), lambda *_: None, path=again, token=token, **params)
        ods.verify(again.read_bytes(), ROWS, Event())


def test_sheets_and_dates(tmp_path):
    path = tmp_path / "two.ods"
    write(path)

    def repeat(root):
        book = root.find(".//{*}spreadsheet")
        data = copy.deepcopy(book[0])
        data.set(ods.TAB + "name", "May")
        row = data.findall(".//{*}table-row")[1]
        row.set(ods.TAB + "number-rows-repeated", "42")
        cell = row[0]
        cell.clear()
        cell.set(ods.OFF + "value-type", "date")
        cell.set(ods.OFF + "date-value", "2026-05-09")
        book.append(data)

    change(path, repeat)
    output = tmp_path / "two.pdf"
    # 18 two-line records fit below each repeated header.
    assert receive(path, output)["count"] == 4
    with pdf.open(output) as doc:
        assert doc.get_toc() == [[1, "Table", 1], [1, "May", 2]]
    with closing(pdfium.PdfDocument(output)) as doc:
        dates = []
        for i in range(len(doc)):
            with closing(doc[i]) as page, closing(page.get_textpage()) as text:
                contents = text.get_text_range()
                assert "Order" in contents
                dates.append(contents.count("2026-05-09"))
        assert dates == [0, 18, 18, 6]


@pytest.mark.parametrize(
    "which",
    [
        "formula",
        "repeat",
        "spaces",
        "merge",
        "hidden",
        "damaged",
        "truncated",
        "occupied",
        "cancel",
        "changed",
    ],
)
def test_no_publication(tmp_path, which):
    path = tmp_path / "test.ods"
    write(path)

    def mutate(root):
        row = root.findall(".//{*}table-row")[1]
        cell = row[1]
        if which == "formula":
            cell.set(ods.TAB + "formula", "of:=1+2")
        if which == "repeat":
            row.set(ods.TAB + "number-rows-repeated", "500000")
        if which == "spaces":
            ET.SubElement(cell[0], ods.TXT + "s", {ods.TXT + "c": "999999999"})
        if which == "merge":
            cell.set(ods.TAB + "number-columns-spanned", "2")
        if which == "hidden":
            row.set(ods.TAB + "visibility", "collapse")
        if which == "damaged":
            root.tag = "broken"

    change(path, mutate)
    if which == "truncated":
        path.write_bytes(path.read_bytes()[:-35])
    output = tmp_path / "target.pdf"
    if which == "occupied":
        output.write_bytes(b"preserve")
    cancel = Event()

    def stop(i, n):
        if i == n:
            if which == "cancel":
                cancel.set()
            if which == "changed":
                path.write_bytes(b"changed")

    with pytest.raises((ValueError, FileExistsError, InterruptedError, PermissionError)):
        receive(path, output, cancel, stop)
    if which == "occupied":
        assert output.read_bytes() == b"preserve"
    else:
        assert not output.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_verified_whitespace():
    rows = [["A", "B"], ["  two  spaces  ", "\t\t+99\n\n"], ["", ""]]
    stream = io.BytesIO()
    ods.write(stream, rows, Event())
    ods.verify(stream.getvalue(), rows, Event())
    with pytest.raises(ValueError):
        ods.verify(stream.getvalue(), ROWS, Event())


def make_merged(source, issue="none"):
    rows = [["Report", "", "Notes"], ["East", "May", "10"], ["", "June", "15"]]
    if issue == "page":
        rows.extend([["", "July", "12"]] * 30)
    write(source, rows)

    def merge(root):
        items = root.findall(".//{*}table-row")
        items[0][0].set(ods.TAB + "number-columns-spanned", "2")
        items[1][0].set(ods.TAB + "number-rows-spanned", str(len(items) - 1))
        for cell in [items[0][1], *(item[0] for item in items[2:])]:
            cell.clear()
            cell.tag = ods.TAB + "covered-table-cell"
        if issue == "hidden":
            ET.SubElement(items[2][0], ods.TXT + "p").text = "Private"
        if issue == "overlap":
            items[2][0].set(ods.TAB + "number-columns-spanned", "2")

    change(source, merge)


@pytest.mark.parametrize("issue", ["none", "hidden", "page", "overlap"])
def test_merged_grid(tmp_path, issue):
    source = tmp_path / "merged.ods"
    make_merged(source, issue)
    target = tmp_path / "merged.pdf"
    if issue != "none":
        with pytest.raises(ValueError):
            receive(source, target)
        assert not target.exists()
        return
    assert receive(source, target)["count"] == 1
    with (
        closing(pdfium.PdfDocument(target)) as doc,
        closing(doc[0]) as page,
        closing(page.get_textpage()) as text,
        closing(page.render(scale=2)) as bmp,
    ):
        assert text.get_text_range().split() == [
            "Report",
            "Notes",
            "East",
            "May",
            "10",
            "June",
            "15",
        ]
        rgb = bmp.to_pil().convert("RGB")
        assert rgb.getpixel((240, 168)) == (255, 255, 255)
        assert rgb.getpixel((600, 168))[0] < 220
        assert rgb.getpixel((400, 90)) == pytest.approx((224, 242, 240), abs=2)


@pytest.mark.parametrize("which", ["hiddenstyle", "inherit", "column", "sheet", "padding"])
def test_sheet_visibility_and_unused_region(tmp_path, which):
    source = tmp_path / "source.ods"
    write(source)

    def mutate(root):
        grid = root.find(".//{*}table")
        if which == "padding":
            row = ET.SubElement(
                grid, ods.TAB + "table-row", {ods.TAB + "number-rows-repeated": "1048573"}
            )
            ET.SubElement(
                row, ods.TAB + "table-cell", {ods.TAB + "number-columns-repeated": "16384"}
            )
        if which == "column":
            grid[0].set(ods.TAB + "visibility", "collapse")
        if which == "sheet":
            grid.set(ods.TAB + "display", "false")
        if which in ("hiddenstyle", "inherit"):
            styles = root.find("{*}automatic-styles")
            parent = ET.SubElement(
                styles,
                ods.STYLE + "style",
                {ods.STYLE + "name": "private", ods.STYLE + "family": "table"},
            )
            ET.SubElement(parent, ods.STYLE + "table-properties", {ods.TAB + "display": "false"})
            ET.SubElement(
                styles,
                ods.STYLE + "style",
                {
                    ods.STYLE + "name": "child",
                    ods.STYLE + "family": "table",
                    ods.STYLE + "parent-style-name": "private",
                },
            )
            grid.set(ods.TAB + "style-name", "child" if which == "inherit" else "private")

    change(source, mutate)
    out = source.with_suffix(".pdf")
    if which == "padding":
        assert receive(source, out)["count"] == 1
    else:
        with pytest.raises(ValueError):
            receive(source, out)
        assert not out.exists()
