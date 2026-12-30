"""Read saved page numbers without using the application's layout or font helpers."""

from contextlib import closing
from ctypes import c_double, c_uint
from math import hypot
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth

from core.engine import Session

CROP = (21.25, 18.5, 351.75, 273.25)
SHEETS = [(0, 1), (90, 0.5), (180, 1.25), (270, 2)]


def displayed(x, y, angle, unit):
    """PDFium gives unrotated, unscaled origins relative to PDF user space."""
    left, bottom, right, top = CROP
    horizontal, vertical = {
        0: (x - left, top - y),
        90: (y - bottom, x - left),
        180: (right - x, y - bottom),
        270: (top - y, right - x),
    }[angle]
    return horizontal * unit, vertical * unit


def check_label(page, label, angle, unit, edge, side):
    width, height = CROP[2] - CROP[0], CROP[3] - CROP[1]
    if angle in (90, 270):
        width, height = height, width
    advance = stringWidth(label, "Helvetica", 11)
    available = width * unit - advance
    start = {"left": 24, "center": available / 2, "right": available - 24}[side]
    baseline = 32 if edge == "top" else height * unit - 32
    with closing(page.get_textpage()) as text:
        assert text.get_text_range() == label
        for i in range(len(label)):
            x, y = c_double(), c_double()
            assert pdfium.raw.FPDFText_GetCharOrigin(text, i, x, y)
            expected = start + stringWidth(label[:i], "Helvetica", 11)
            assert displayed(x.value, y.value, angle, unit) == pytest.approx(
                (expected, baseline), abs=0.01
            )
            matrix = pdfium.raw.FS_MATRIX()
            assert pdfium.raw.FPDFText_GetMatrix(text, i, matrix)
            scale = unit * hypot(matrix.c, matrix.d)
            assert pdfium.raw.FPDFText_GetFontSize(text, i) * scale == pytest.approx(11)
            rgba = [c_uint() for _ in range(4)]
            assert pdfium.raw.FPDFText_GetFillColor(text, i, *rgba)
            assert [v.value for v in rgba] == [0, 0, 0, 255]
    # Text origins alone would also accept vertically mirrored letters.
    with closing(page.render(scale=2 * width * unit / page.get_width())) as bitmap:
        ink = ImageChops.invert(bitmap.to_pil().convert("L")).getbbox()
        assert ink is not None
        left, top, right, bottom = (p / 2 for p in ink)
        assert left == pytest.approx(start, abs=2)
        assert right == pytest.approx(start + advance, abs=2)
        assert baseline - 11 <= top <= baseline - 6
        assert baseline - 1 <= bottom <= baseline + 3


@pytest.mark.parametrize("side", ["left", "center", "right"])
@pytest.mark.parametrize("edge", ["top", "bottom"])
def test_six_positions_in_physical_points(tmp_path, edge, side):
    src, dst = tmp_path / "pages.pdf", tmp_path / "labeled.pdf"
    with pdf.open() as doc:
        for angle, unit in SHEETS:
            page = doc.new_page(width=390, height=310)
            page.set_rotation(angle)
            doc.xref_set_key(page.xref, "CropBox", "[" + " ".join(map(str, CROP)) + "]")
            doc.xref_set_key(page.xref, "UserUnit", str(unit))
        doc.save(src)
    original = src.read_bytes()
    with closing(Session(src)) as session:
        session.edit(
            "number_pages",
            2,
            Event(),
            None,
            first=0,
            last=4,
            start=9,
            digits=3,
            prefix="Ref-",
            suffix="/A",
            position=f"{edge}-{side}",
        )
        session.save(dst, Event())
    assert src.read_bytes() == original
    with PdfReader(dst, strict=True) as reader, pdfium.PdfDocument(dst) as rendered:
        assert len(reader.pages) == len(rendered) == len(SHEETS)
        for i, (angle, unit) in enumerate(SHEETS):
            label = f"Ref-{i + 9:03}/A"
            page = reader.pages[i]
            assert page.rotation == angle
            assert page["/UserUnit"] == unit
            assert tuple(page.cropbox) == CROP
            assert page.extract_text().strip() == label
            (font_name,) = [args[0] for args, op in page.get_contents().operations if op == b"Tf"]
            font = page["/Resources"]["/Font"][font_name]
            assert font["/Subtype"] == "/Type1"
            assert font["/BaseFont"] == "/Helvetica"
            assert font["/Encoding"] == "/WinAnsiEncoding"
            with closing(rendered[i]) as sheet:
                check_label(sheet, label, angle, unit, edge, side)


ALIASES = ("/AstraNumber0", "/AstraNumber1", "/helv", "/Helvetica", "/F0")
PROGRAM = (
    b"q 0.2 0.3 0.9 rg 40 62 78 38 re f Q\n"
    b"0.9 0.07 0.2 rg BT /AstraNumber1 14 Tf 1 0 0 1 100 112 Tm (Legacy) Tj ET\n"
    b"1.3 0 0 .8 27 -4 cm 15 80 90 110 re W n\n"
    b"BT 3 Tr 200 Tz 5 Tc ET % The last stream ends mid-comment"
)


def shared_source(path, inherited):
    """Shared contents, font dictionary and resources, all indirect."""
    with pdf.open() as doc:

        def indirect(object_text):
            ref = doc.get_new_xref()
            doc.update_object(ref, object_text)
            return f"{ref} 0 R"

        for _ in range(3):
            doc.new_page(width=360, height=240)
        face = indirect("<</Type/Font/Subtype/Type1/BaseFont/Courier/Encoding/WinAnsiEncoding>>")
        fonts = indirect("<<" + " ".join(f"{name} {face}" for name in ALIASES) + ">>")
        resources = indirect(f"<</Font {fonts} /ProcSet [/PDF /Text]>>")
        program = indirect("<<>>")
        doc.update_stream(int(program.split()[0]), PROGRAM)
        parent = doc.xref_get_key(doc.page_xref(0), "Parent")[1]
        if inherited:
            doc.xref_set_key(int(parent.split()[0]), "Resources", resources)
        local = "" if inherited else f"/Resources {resources}"
        for i in range(3):
            doc.update_object(
                doc.page_xref(i),
                f"<</Type/Page/Parent {parent}/MediaBox [0 0 360 240] "
                f"/Contents {program} {local}>>",
            )
        doc.save(path)


def image_and_text(doc, index):
    with (
        closing(doc[index]) as page,
        closing(page.get_textpage()) as text,
        closing(page.render(scale=2)) as bitmap,
    ):
        return bitmap.to_pil().convert("RGB"), text.get_text_range()


@pytest.mark.parametrize("inherited", [False, True])
def test_shared_resources_and_live_clip_stay_isolated(tmp_path, inherited):
    src, dst = tmp_path / "shared.pdf", tmp_path / "copy.pdf"
    shared_source(src, inherited)
    original = src.read_bytes()
    prefix, suffix = "Case (A)\\", " / 3"
    label = prefix + "0000" + suffix
    with closing(Session(src)) as session:
        session.edit(
            "number_pages",
            0,
            Event(),
            None,
            first=1,
            last=2,
            start=0,
            digits=4,
            prefix=prefix,
            suffix=suffix,
            position="bottom-left",
        )
        session.edit("undo", 0, Event(), None)
        assert label not in session.doc[1].get_text()
        session.edit("redo", 0, Event(), None)
        assert label in session.doc[1].get_text()
        session.save(dst, Event())
    assert src.read_bytes() == original
    with (
        PdfReader(dst, strict=True) as reader,
        pdfium.PdfDocument(src) as source,
        pdfium.PdfDocument(dst) as result,
    ):
        for i in range(3):
            sheet = reader.pages[i]
            fonts = sheet["/Resources"]["/Font"]
            assert all(fonts[key]["/BaseFont"] == "/Courier" for key in ALIASES)
            assert len(fonts) == len(ALIASES) + (i == 1)
            untouched, before = image_and_text(source, i)
            numbered, after = image_and_text(result, i)
            assert before == "Legacy"
            change = ImageChops.difference(untouched, numbered).getbbox()
            if i != 1:
                assert sheet["/Contents"].get_data() == PROGRAM
                assert change is None and after == before
                continue
            assert label in sheet.extract_text()
            assert label in after and "Legacy" in after
            assert change is not None
            left, top, right, bottom = change
            assert (
                46 <= left <= 52 and abs(right - 2 * (24 + stringWidth(label, "Helvetica", 11))) < 4
            )
            assert 390 <= top < 416 <= bottom <= 425


def test_occupied_scaled_rotated_margin_aborts_whole_range(tmp_path):
    src, dst = tmp_path / "occupied.pdf", tmp_path / "retry.pdf"
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page(width=390, height=310)
        # At 90 degrees and 0.5 UserUnit this appears at displayed x=24..44,
        # y=126..136. The requested bottom baseline is y=133.25 points.
        page.draw_rect((273.25, 203.5, 293.25, 243.5), color=None, fill=(0, 0, 1))
        doc.xref_set_key(page.xref, "CropBox", "[" + " ".join(map(str, CROP)) + "]")
        doc.xref_set_key(page.xref, "UserUnit", "0.5")
        page.set_rotation(90)
        doc.save(src)
    original = src.read_bytes()
    options = dict(first=0, last=2, start=9, digits=3, prefix="Ref-", suffix="/A")
    with closing(Session(src)) as session:
        state = session.state()
        with pytest.raises(ValueError, match=r"Page 2.*occupied"):
            session.edit("number_pages", 0, Event(), None, position="bottom-left", **options)
        assert session.state() == state and not session.doc[0].get_text()
        assert not list(tmp_path.rglob("*.dpapi"))
        session.edit("number_pages", 0, Event(), None, position="top-right", **options)
        session.save(dst, Event())
    assert src.read_bytes() == original
    with pdfium.PdfDocument(src) as source, pdfium.PdfDocument(dst) as result:
        before, _ = image_and_text(source, 1)
        after, text = image_and_text(result, 1)
        assert text == "Ref-010/A"
        assert before.getpixel((120, 520)) == (0, 0, 255)
        delta = ImageChops.difference(before, after).getbbox()
        assert delta is not None and delta[3] < 150


@pytest.mark.parametrize(
    "program",
    [
        b"/Span <</ActualText ()>> BDC BT /helv 11 Tf 3 Tr 1 0 0 1 24 32 Tm (ABCDEF) Tj ET EMC",
        b"q 0 0 4 4 re W n BT /helv 11 Tf 1 0 0 1 24 32 Tm (ABCDEF) Tj ET Q",
    ],
    ids=["empty-actualtext", "clipped-text"],
)
def test_blank_margin_cannot_mask_selectable_footer(tmp_path, program):
    # Default extraction can honour empty replacement text or a clipping
    # path, while another reader selects the glyphs at the label's origin.
    src = tmp_path / "hidden.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=360, height=240)
        page.insert_font(fontname="helv")
        ref = doc.get_new_xref()
        doc.update_object(ref, "<<>>")
        doc.update_stream(ref, program)
        page.set_contents(ref)
        doc.save(src)
    original = src.read_bytes()
    with PdfReader(src, strict=True) as reader, pdfium.PdfDocument(src) as source:
        assert reader.pages[0].extract_text().strip() == "ABCDEF"
        pixels, text = image_and_text(source, 0)
        assert text == "ABCDEF"
        assert ImageChops.invert(pixels).getbbox() is None
    with closing(Session(src)) as session:
        with pytest.raises(ValueError, match="occupied"):
            session.edit(
                "number_pages",
                0,
                Event(),
                None,
                first=0,
                last=1,
                start=9876,
                digits=1,
                prefix="P.",
                suffix="",
                position="bottom-left",
            )
        assert not session.state()["dirty"]
    assert src.read_bytes() == original
