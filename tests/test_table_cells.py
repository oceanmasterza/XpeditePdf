"""Independently generated text grids, extracted cell values and drawing boundaries."""

from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
import reportlab
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from core.table_cells import extract
from core.word_layout import Table, layout
from tests.test_word_grid import _objects, _sheet

XS = [30, 132, 310, 452]
YS = [218, 182, 146, 110, 74]
ROWS = [
    ["Code", "Description", "Amount"],
    ["00123", 'Crème, "A"', "-1,234.56"],
    ["=1+2", "O'Neil & Sons", "+037.00"],
    ["@desk", "01/08/26", ""],
]


def invoice(case="normal", rows=ROWS, *, spacing=None, middle_offset=None):
    out = BytesIO()
    c = Canvas(out, pagesize=(480, 300), invariant=True)
    c.setFont("Helvetica-Bold", 10)
    # Aligned external text can be misidentified as the table header.
    for x, title in zip(XS, ("External", "Unrelated note", "Not a header")):
        c.drawString(x + 6, 224, title)
    if case == "shading":
        c.setFillColorRGB(0.87, 0.91, 0.96)
        c.rect(XS[0], YS[1], XS[-1] - XS[0], 36, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 0)
    c.setLineWidth(0.6)
    if case != "borderless":
        for x in XS:
            c.line(x, YS[-1], x, YS[int(case == "merged" and x == XS[1])])
        for y in YS:
            if case != "open" or y != YS[-1]:
                c.line(XS[0], y, XS[-1], y)
    c.setFont("Helvetica", 10)
    for r, row in enumerate(rows):
        for col, value in enumerate(row):
            if case == "merged" and (r, col) == (0, 1):
                continue
            x = XS[col] + 6
            if case == "cross" and (r, col) == (3, 1):
                x = XS[2] - 15
            y = YS[r] - (14 if "\n" in value else 21)
            if (r, col) == (1, 1) and middle_offset is not None:
                y = YS[r] - middle_offset
            for j, line in enumerate(value.split("\n")):
                c.drawString(x, y - j * 13, line, charSpace=spacing if (r, col) == (1, 1) else None)
    if case == "blend":
        c.setBlendMode("Screen")
        c.drawString(320, 89, "5678")
    if case == "hidden":
        text = c.beginText(317, 89)
        text.setTextRenderMode(3)
        text.textOut("Hidden")
        c.drawText(text)
    elif case == "covered":
        c.rect(135, 149, 165, 28, fill=1, stroke=0)
    elif case == "tick":
        c.line(320, 91, 327, 84)
        c.line(327, 84, 335, 103)
    elif case == "fill":
        c.rect(320, 84, 20, 18, fill=1, stroke=0)
    elif case == "picture":
        with Image.new("RGB", (20, 20), "#7850ca") as swatch:
            c.drawImage(ImageReader(swatch), 320, 84)
    elif case == "same line":
        c.drawString(210, 89, "Second")
    c.drawString(30, 40, "Outside total 4,250.98")
    c.showPage()
    c.save()
    return out.getvalue()


@pytest.mark.parametrize("case", ["normal", "shading"])
def test_exact_grid_literal_values_and_independent_bounds(case):
    data = invoice(case)
    with pdf.open(stream=data) as doc:
        before = _objects(doc)
        result = extract(doc[0], Event())
        assert result == [dict(box=[30, 82, 452, 226], rows=ROWS)]
        assert not doc.is_dirty and _objects(doc) == before
    with closing(pdfium.PdfDocument(data)) as other, closing(other[0]) as page:
        with closing(page.get_textpage()) as text:
            # PDFium adds a separator space before the next cell on a common baseline.
            verified = [
                [
                    text.get_text_bounded(x, YS[r + 1], XS[j + 1], y).rstrip(" ")
                    for j, x in enumerate(XS[:-1])
                ]
                for r, y in enumerate(YS[:-1])
            ]
            assert verified == result[0]["rows"]


def test_cell_line_breaks_spaces_and_bullets_are_literal_while_docx_reflows():
    rows = [row[:] for row in ROWS]
    rows[1][1] = "Project, west\nNo. 011"
    rows[2][1] = "  two  spaces "
    rows[3][1] = "• Include"
    with pdf.open(stream=invoice(rows=rows)) as doc:
        assert extract(doc[0], Event())[0]["rows"] == rows
        items, _ = layout(doc[0], Event())
        (table,) = [item for item in items if isinstance(item, Table)]
        (joined,) = table.rows[1][1]
        assert "".join(span["text"] for span in joined.spans) == "Project, west No. 011"
        assert table.rows[3][1][0].bullet
        assert extract(doc[0], Event())[0]["rows"] == rows


def test_blended_group_without_drawing_items_is_declined_cleanly():
    with pdf.open(stream=invoice("blend")) as doc:
        assert extract(doc[0], Event()) == []


def test_spaces_only_are_distinct_from_an_empty_cell():
    rows = [row[:] for row in ROWS]
    rows[1][1] = "    "
    rows[2][1] = " "
    with pdf.open(stream=invoice(rows=rows)) as doc:
        assert extract(doc[0], Event())[0]["rows"] == rows


@pytest.mark.parametrize("spacing", [1.7, 2, 3, 5])
def test_inferred_gaps_do_not_turn_an_identifier_into_separate_digits(spacing):
    rows = [row[:] for row in ROWS]
    rows[1][1] = "004721.390"
    data = invoice(rows=rows, spacing=spacing)
    with closing(pdfium.PdfDocument(data)) as other, closing(other[0]) as page:
        with closing(page.get_textpage()) as text:
            assert text.get_text_bounded(XS[1], YS[2], XS[2], YS[1]).strip() == rows[1][1]
    with pdf.open(stream=data) as doc, pytest.raises(ValueError, match="spacing"):
        extract(doc[0], Event())


@pytest.mark.parametrize("spacing", [-5.56, -5.5, -5, -4])
def test_lost_or_overlapping_repeated_digits_are_not_exported(spacing):
    rows = [row[:] for row in ROWS]
    rows[1][1] = "000111"
    data = invoice(rows=rows, spacing=spacing)
    with pdf.open(stream=data) as doc:
        assert any(
            "".join(chr(c[0]) for c in span["chars"]) == "000111" for span in doc[0].get_texttrace()
        )
        with pytest.raises(ValueError, match="spacing"):
            extract(doc[0], Event())


def test_blank_row_and_cell_are_not_inferred():
    rows = [row[:] for row in ROWS]
    rows[1] = ["", "", ""]
    with pdf.open(stream=invoice(rows=rows)) as doc:
        assert extract(doc[0], Event())[0]["rows"] == rows


def test_multiple_tables_in_reading_order():
    data = BytesIO()
    c = Canvas(data, pagesize=(480, 300), invariant=True)
    expected = []
    for x, y in [(30, 242), (250, 242), (30, 130)]:
        rows = [[f"{x}/{y}", "Rate"], ["01", "6.75"]]
        expected.append(dict(box=[x, 300 - y, x + 190, 370 - y], rows=rows))
    # Paint in reverse order. Each table contains the minimum 2 by 2 cells.
    for item in reversed(expected):
        x, top, _, _ = item["box"]
        y = 300 - top
        c.grid([x, x + 95, x + 190], [y, y - 35, y - 70])
        for r, row in enumerate(item["rows"]):
            for col, value in enumerate(row):
                c.drawString(x + 6 + 95 * col, y - 22 - r * 35, value)
    c.showPage()
    c.save()
    with pdf.open(stream=data.getvalue()) as doc:
        assert extract(doc[0], Event()) == expected


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_crop_userunit_indirect_or_inherited_rotation_untouched(angle):
    with pdf.open(stream=_sheet(angle)) as doc:
        page = doc[0]
        before = _objects(doc)
        assert extract(page, Event()) == [
            dict(box=[40, 80, 460, 230], rows=[[f"R{r}C{c}" for c in range(3)] for r in range(3)])
        ]
        assert page.rotation == angle and not hasattr(page, "table_settings")
        assert not doc.is_dirty and _objects(doc) == before


@pytest.mark.parametrize(
    "case", ["open", "merged", "cross", "hidden", "covered", "tick", "picture", "fill", "same line"]
)
def test_ambiguous_or_non_text_content_is_never_published(case):
    with pdf.open(stream=invoice(case)) as doc:
        before = _objects(doc)
        with pytest.raises(ValueError):
            extract(doc[0], Event())
        assert not doc.is_dirty and _objects(doc) == before


def test_no_clear_grid_and_clipped_column():
    with pdf.open(stream=invoice("borderless")) as doc:
        assert extract(doc[0], Event()) == []
    with pdf.open(stream=invoice()) as doc:
        doc[0].set_cropbox(pdf.Rect(10, 15, 335, 282))
        with pytest.raises(ValueError):
            extract(doc[0], Event())


def mapped_invoice(codepoint):
    # Replace the @ glyph's Unicode mapping without altering the source artwork.
    with pdf.open(stream=invoice()) as doc:
        ref = next(font[0] for font in doc[0].get_fonts() if font[3] == "Helvetica")
        stream = doc.get_new_xref()
        doc.update_object(stream, "<<>>")
        doc.update_stream(
            stream,
            f"""/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /Adobe-Identity-UCS def
/CMapType 2 def
1 begincodespacerange
<00> <FF>
endcodespacerange
1 beginbfchar
<40> <{codepoint:04X}>
endbfchar
endcmap
CMapName currentdict /CMap defineresource pop
end end
""".encode(),
        )
        doc.xref_set_key(ref, "ToUnicode", f"{stream} 0 R")
        return doc.tobytes()


@pytest.mark.parametrize("codepoint", [9, 13, 0x202E, 0x2068, 0x200B, 0x05D0])
def test_unsupported_control_or_direction_is_refused(codepoint):
    with pdf.open(stream=mapped_invoice(codepoint)) as doc, pytest.raises(ValueError):
        extract(doc[0], Event())


def test_simple_mapped_printable_character_is_accepted():
    with pdf.open(stream=mapped_invoice(ord("@"))) as doc:
        assert extract(doc[0], Event())[0]["rows"] == ROWS


@pytest.mark.parametrize("subset", [False, True])
def test_embedded_font_with_identity_h_or_single_byte_subset(subset):
    font = "TableVera"
    fontfile = str(Path(reportlab.__file__).parent / "fonts" / "Vera.ttf")
    rows = [["Code", "Customer"], ["001", "Café 10"]]
    if subset:
        if font not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(font, fontfile))
        out = BytesIO()
        c = Canvas(out, pagesize=(480, 300), invariant=True)
        c.grid([30, 130, 230], [250, 215, 180])
        c.setFont(font, 10)
        for r, row in enumerate(rows):
            for col, value in enumerate(row):
                c.drawString(36 + 100 * col, 230 - 35 * r, value)
        c.showPage()
        c.save()
        data = out.getvalue()
    else:
        with pdf.open() as doc:
            page = doc.new_page(width=480, height=300)
            for r, row in enumerate(rows):
                for col, value in enumerate(row):
                    x, y = 30 + 100 * col, 50 + 35 * r
                    page.draw_rect((x, y, x + 100, y + 35))
                    page.insert_text((x + 6, y + 20), value, fontname=font, fontfile=fontfile)
            data = doc.tobytes()
    with pdf.open(stream=data) as doc:
        before = _objects(doc)
        assert extract(doc[0], Event()) == [dict(box=[30, 50, 230, 120], rows=rows)]
        assert not doc.is_dirty and _objects(doc) == before


@pytest.mark.parametrize("initial", [False, True])
def test_cancellation_before_or_during_detection(monkeypatch, initial):
    cancel = Event()
    calls = []
    if initial:
        cancel.set()
    find = pdf.Page.find_tables

    def interrupted(page, **opts):
        result = find(page, **opts)
        calls.append(page.rotation)
        cancel.set()
        return result

    monkeypatch.setattr(pdf.Page, "find_tables", interrupted)
    with pdf.open(stream=_sheet(90)) as doc:
        before = _objects(doc)
        with pytest.raises(InterruptedError):
            extract(doc[0], cancel)
        assert calls == ([] if initial else [0])
        assert not doc.is_dirty and _objects(doc) == before
