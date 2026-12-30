"""Synthetic Excel export checks. Inspect OOXML directly without a writer round trip."""

import tempfile
from io import BytesIO
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from core import xlsx

TABLE = (
    ("000027", "03/09/2026", "$1,294.00", "=SUM(A1:C1)", "", "   "),
    ("001", "2026-12-18", "€ 34,20", "+12.45", "#N/A", "École"),
    ("😀", "Arabic العربية", "7.0%", "@SUM", "中文 日本語", "हिंदी"),
    ("1.0E+16", "  Two  spaces ", "A&B <C>", "{=1+2}", "#DIV/0!", "e\u0301"),
    ("https://example.invalid/a", "mailto:a@example.invalid", "-5", "one\ntwo", "\t", ""),
    ("001", "<r><t>42</t></r>", "'012", "", "007", "003"),
)
SHEET = "xl/worksheets/sheet1.xml"
SST = "xl/sharedStrings.xml"


def make(rows=TABLE):
    stream = BytesIO()
    xlsx.write(stream, rows, Event())
    assert not stream.closed
    return stream.getvalue()


def test_print_height_warning_matches_writer_at_cap_for_breaks_and_wrapping():
    rows = [[""] * 27 for _ in range(3)]
    # The width limit leaves 50 estimated display units per line.
    rows[0][:3] = ["\n".join(["Line"] * 23), "M" * 1150, "字" * 575]
    rows[1][:3] = ["\n".join(["Line"] * 24), "M" * 1151, "字" * 576]
    rows[2][-1] = "\n".join(["Line"] * 48)
    assert not xlsx.layout(TABLE).clip_cells
    sizing = xlsx.layout(rows)
    assert sizing.heights == [398, 408, 408]
    assert sizing.clip_cells == ["A2", "B2", "C2", "AA3"]
    with ZipFile(BytesIO(make(rows))) as z:
        records = ET.fromstring(z.read(SHEET)).find("{*}sheetData")
        # XlsxWriter rounds row heights to whole pixels.
        assert [float(record.get("ht")) for record in records] == [398.25, 408, 408]
        strings = [item.findtext("{*}t") for item in ET.fromstring(z.read(SST))]
        assert set(strings) == {v for row in rows for v in row if v}


def test_exact_text_rows_blanks_no_relationships_to_documents_or_temporaries(monkeypatch):
    def no_file(*a, **kw):
        pytest.fail("The Excel writer created an intermediate file")

    monkeypatch.setattr(tempfile, "mkstemp", no_file)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", no_file)
    data = make()
    with ZipFile(BytesIO(data)) as z:
        assert z.testzip() is None
        assert not any("externalLinks" in n or "vbaProject" in n for n in z.namelist())
        for name in z.namelist():
            if name.endswith(".rels"):
                assert all(link.get("TargetMode") is None for link in ET.fromstring(z.read(name)))
        book = ET.fromstring(z.read("xl/workbook.xml"))
        assert [s.get("name") for s in book.findall(".//{*}sheet")] == ["Table"]
        grid = ET.fromstring(z.read(SHEET))
        assert grid.find("{*}dimension").get("ref") == "A1:F6"
        assert not grid.findall(".//{*}f") and not grid.findall(".//{*}hyperlink")
        assert all(float(col.get("width")) >= 13 for col in grid.find("{*}cols"))
        records = grid.find("{*}sheetData")
        assert float(records[4].get("ht")) > float(records[0].get("ht"))
        strings = [s.findtext("{*}t") for s in ET.fromstring(z.read(SST))]
        assert set(strings) == {v for row in TABLE for v in row if v}
        styles = ET.fromstring(z.read("xl/styles.xml"))
        assert styles.find("{*}numFmts/{*}numFmt").get("formatCode") == "@"
        for i, (record, row) in enumerate(zip(records, TABLE, strict=True), 1):
            for column, cell, value in zip("ABCDEF", record, row, strict=True):
                assert cell.get("r") == f"{column}{i}"
                style = styles.find("{*}cellXfs")[int(cell.get("s"))]
                assert style.find("{*}alignment").get("wrapText") == "1"
                if value:
                    assert cell.get("t") == "s"
                    assert strings[int(cell.findtext("{*}v"))] == value
                else:
                    assert cell.get("t") is None and not len(cell)


@pytest.mark.parametrize(
    "height,width,end", [(2, 2, "B2"), (256, 2, "B256"), (2, 128, "DX2"), (30, 30, "AD30")]
)
def test_rectangular_limits_and_empty_sheet_geometry(height, width, end):
    rows = [[""] * width for _ in range(height)]
    with ZipFile(BytesIO(make(rows))) as z:
        assert SST not in z.namelist()
        xml = ET.fromstring(z.read(SHEET))
        assert xml.find("{*}dimension").get("ref") == f"A1:{end}"
        assert len(xml.findall(".//{*}c")) == width * height


def test_combined_budget_in_utf8_and_cell_limit_in_utf16():
    rows = [["&" * 32767] * 3, ["&" * 32767, "😀", ""]]
    make(rows)
    rows[1][2] = "1"
    with pytest.raises(ValueError, match="C2.*128 KiB"):
        make(rows)
    make([["🌍" * 16383 + "A", "\n" * 253], ["x", "y"]])


@pytest.mark.parametrize(
    "rows",
    [
        None,
        {},
        [],
        ["A", "B"],
        [["a", "b"]],
        [["a"], ["b"]],
        [["A", "B"], ["A"]],
        [["A", "B"]] * 257,
        [["A"] * 129] * 2,
        [["A"] * 30] * 31,
    ],
)
def test_shape_validation(rows):
    with pytest.raises(ValueError):
        xlsx.validate(rows)


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        3,
        b"ok",
        "\0",
        "\x1b",
        "\r",
        "\r\n",
        "\x80",
        "\ud800",
        "\uffff",
        "\ufffe",
        "_x000D_",
        "_x0041_",
        "_x005F_",
        "x005F_",
        "before_x005f_x000D_",
        "aa_x0041_x0042_",
        "ABC_X00Af_Z",
        "\n" * 254,
        "A" * 32768,
        "🐙" * 16384,
    ],
)
def test_refuse_loss_at_exact_location_without_partial_output(value):
    rows = [[""] * 27 for _ in range(3)]
    rows[2][26] = value
    out = BytesIO()
    with pytest.raises(ValueError, match=r"AA3 \(row 3, column 27\)"):
        xlsx.write(out, rows, Event())
    assert not out.getvalue()


def replace_part(data, name, old, new):
    result = BytesIO()
    with ZipFile(BytesIO(data)) as src, ZipFile(result, "w") as dst:
        assert name in src.namelist()
        for part in src.namelist():
            value = src.read(part)
            if part == name:
                assert old in value
                value = value.replace(old, new, 1)
            dst.writestr(part, value)
    return result.getvalue()


@pytest.mark.parametrize(
    "part,old,new",
    [
        (SST, b"000027", b"000072"),
        (SST, b'xml:space="preserve"', b'xml:space="default"'),
        (SST, b"</sst>", b"<si><t>Unselected</t></si></sst>"),
        (SHEET, b"<v>0</v>", b"<v>1</v>"),
        (SHEET, b"<v>0</v>", b"<f>1+1</f><v>0</v>"),
        (SHEET, b't="s"', b't="n"'),
        (SHEET, b'r="A1"', b'r="B2"'),
        (SHEET, b'<c r="E1" s="1"/>', b""),
        (SHEET, b"<row ", b'<row hidden="1" '),
        (SHEET, b"</sheetData>", b'<row r="7"/></sheetData>'),
        (SHEET, b"</worksheet>", b'<hyperlinks><hyperlink ref="A1"/></hyperlinks></worksheet>'),
        ("xl/workbook.xml", b'name="Table"', b'name="Other"'),
        ("xl/workbook.xml", b"</sheets>", b'<sheet name="Another"/></sheets>'),
        (
            "xl/workbook.xml",
            b"</workbook>",
            b"<definedNames><definedName>Other</definedName></definedNames></workbook>",
        ),
        ("xl/_rels/workbook.xml.rels", b'Id="rId2"', b'Id="rId2" TargetMode="External"'),
        ("_rels/.rels", b"xl/workbook.xml", b"https://example.invalid/a"),
        ("xl/styles.xml", b'formatCode="@"', b'formatCode="0"'),
        ("docProps/core.xml", b"</dc:creator>", b"Unselected</dc:creator>"),
    ],
)
def test_unexpected_values_structure_or_actions_fail_closed(part, old, new):
    changed = replace_part(make(), part, old, new)
    with pytest.raises(ValueError, match="verification"):
        xlsx.verify(changed, TABLE, Event())


def test_extra_files_corruption_and_unrelated_input_rejected():
    original = make()
    output = BytesIO(original)
    with ZipFile(output, "a") as archive:
        archive.writestr("xl/other.xml", b"<unexpected/>")
    for data in (None, b"", original[:-1], original + b"!", output.getvalue()):
        with pytest.raises(ValueError):
            xlsx.verify(data, TABLE, Event())
    with pytest.raises(ValueError):
        xlsx.verify(original, TABLE[::-1], Event())


@pytest.mark.parametrize("command", ["write", "verify"])
def test_cooperative_interruption(command):
    data = make()
    for when in (1, 4):

        class Stop:
            calls = 0

            def is_set(self):
                self.calls += 1
                return self.calls >= when

        stop = Stop()
        output = BytesIO()
        with pytest.raises(InterruptedError):
            if command == "write":
                xlsx.write(output, TABLE, stop)
            else:
                xlsx.verify(data, TABLE, stop)
        assert not output.getvalue()


def test_verify_before_writing_and_detect_short_write(monkeypatch):
    class Destination:
        def write(self, data):
            return len(data) - 1

    with pytest.raises(OSError):
        xlsx.write(Destination(), TABLE, Event())

    def reject(*args):
        raise ValueError("Rejected workbook")

    monkeypatch.setattr(xlsx, "verify", reject)
    output = BytesIO()
    with pytest.raises(ValueError, match="Rejected workbook"):
        xlsx.write(output, TABLE, Event())
    assert not output.getvalue()
