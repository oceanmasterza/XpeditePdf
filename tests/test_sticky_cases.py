"""Check native sticky-note anchors and their upright appearance in two renderers."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops
from pypdf import PdfReader

from core.engine import Session
from core.sticky import info

CROP = (19, 31, 211, 143)
COMMENT = "Revue (📌) 名称 نقطة Цена\nTérmino\u00a0HELIO <24/7> "


def sheet(path, angle, unit):
    with pdf.open() as document:
        page = document.new_page(width=240, height=180)
        document.xref_set_key(page.xref, "CropBox", "[" + " ".join(map(str, CROP)) + "]")
        document.xref_set_key(page.xref, "UserUnit", str(unit))
        page.set_rotation(angle)
        document.save(path)


def raw_anchor(angle, x, y):
    # Rotate the anchor point, not the enclosing square. A PDF /Text icon
    # with /NoRotate continues down and right on the displayed sheet.
    left, bottom, right, top = CROP
    return {
        0: (left + x, top - y),
        90: (left + y, bottom + x),
        180: (right - x, bottom + y),
        270: (right - y, top - x),
    }[angle]


def upright(image, x, y):
    # Four pixels per raw PDF unit. The yellow Note has four black horizontal
    # rules off centre, so a sideways or upside-down square will fail too.
    left, top = round(4 * x), round(4 * y)
    painted = ImageChops.difference(image, Image.new("RGB", image.size, "white")).getbbox()
    assert painted == pytest.approx((left, top, left + 64, top + 64), abs=1)
    for row in range(2, 14):
        expected = (0, 0, 0) if row in (4, 6, 8, 10) else (255, 255, 0)
        assert image.getpixel((left + 32, top + row * 4 + 2)) == expected


def live(session, unit, x, y, *, owned):
    (item,) = session.marks(0, Event())["marks"]
    assert item["kind"] == "Text" and item["comment"] == COMMENT
    assert bool(item["identifier"]) == owned
    assert item["rect"] == pytest.approx([v * unit for v in (x, y, x + 16, y + 16)], abs=0.002)
    data, samples = session.render(0, 4 / unit)
    upright(Image.frombytes("RGB", (data["width"], data["height"]), samples), x, y)
    return item["identifier"]


def saved(path, angle, unit, anchor, identifier, x, y):
    with closing(PdfReader(path, strict=True)) as reader:
        page = reader.pages[0]
        assert page.rotation == angle and float(page["/UserUnit"]) == unit
        assert tuple(page.cropbox) == CROP
        (ref,) = page["/Annots"]
        note = ref.get_object()
        assert note["/Subtype"] == "/Text" and note["/Name"] == "/Note"
        assert note["/F"] == 28  # Print, NoZoom and NoRotate, checked as stored.
        assert note["/NM"] == identifier and note["/Contents"] == COMMENT
        assert not {"/T", "/Popup", "/RC", "/IRT", "/QuadPoints"}.intersection(note)
        assert note.raw_get("/P") == page.indirect_reference
        left, top = anchor
        assert list(map(float, note["/Rect"])) == pytest.approx(
            (left, top - 16, left + 16, top), abs=0.002
        )
        appearance = note["/AP"]["/N"]
        assert appearance["/Subtype"] == "/Form" and appearance.get_data()
        assert list(appearance["/BBox"]) == [0, 0, 16, 16]
    # PDFium renders unscaled PDF units. Compare at the same raster density
    # as the Session render, including its own /UserUnit correction.
    with (
        closing(pdfium.PdfDocument(path)) as document,
        closing(document[0]) as page,
        closing(page.render(scale=4, draw_annots=False)) as plain,
        closing(page.render(scale=4, draw_annots=True)) as marked,
    ):
        assert plain.to_pil().convert("RGB").getextrema() == ((255, 255),) * 3
        upright(marked.to_pil().convert("RGB"), x, y)
    with closing(Session(path)) as reopened:
        live(reopened, unit, x, y, owned=False)


@pytest.mark.parametrize("unit", [0.5, 1, 1.25, 1.3, 2, 4])
@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_cropped_sticky_note_then_turn(tmp_path, angle, unit):
    source = tmp_path / "Sheet.pdf"
    sheet(source, angle, unit)
    original = source.read_bytes()
    x, y = 39.5, 34.25
    anchor = raw_anchor(angle, x, y)
    with closing(Session(source)) as session:
        point = [x * unit, y * unit]
        session.edit("note", 0, Event(), None, point=point, comment=COMMENT)
        point.clear()  # Replay must own its operands.
        identifier = live(session, unit, x, y, owned=True)
        placed = tmp_path / "Placed.pdf"
        session.save(placed, Event())
        saved(placed, angle, unit, anchor, identifier, x, y)

        session.edit("rotate", 0, Event(), None, angle=90)
        height = CROP[2] - CROP[0] if angle in (90, 270) else CROP[3] - CROP[1]
        x, y = height - y, x
        assert live(session, unit, x, y, owned=True) == identifier
        turned = tmp_path / "Turned.pdf"
        session.save(turned, Event())
        saved(turned, (angle + 90) % 360, unit, anchor, identifier, x, y)
    assert source.read_bytes() == original
    assert not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("unit", [0.9, 1.1, 1.3])
@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_decimal_units_accept_exact_margins_but_refuse_clipped_notes(tmp_path, angle, unit):
    source = tmp_path / "Edges.pdf"
    sheet(source, angle, unit)
    with closing(Session(source)) as session:
        geometry = info(session, Event(), index=0, revision=session.revision)
        edge = geometry["edge"]
        assert edge == pytest.approx(16 * unit)
        w, h = geometry["size"]
        right, bottom = w - edge, h - edge
        state = session.state()
        for point in (
            [edge - 0.01, h / 2],
            [right + 0.01, h / 2],
            [w / 2, edge - 0.01],
            [w / 2, bottom + 0.01],
        ):
            with pytest.raises(ValueError):
                session.edit("note", 0, Event(), None, point=point, comment=COMMENT)
            assert session.state() == state and not session.doc.is_dirty
        # The picker can land precisely on each limit. Converting its point
        # to unrotated native floats and back must still accept the position.
        for x in (edge, right):
            for y in (edge, bottom):
                session.edit("note", 0, Event(), None, point=[x, y], comment=COMMENT)
                (note,) = session.marks(0, Event())["marks"]
                assert note["rect"] == pytest.approx([x, y, x + edge, y + edge], abs=0.002)
                session.edit("undo", 0, Event(), None)
        assert not session.doc.is_dirty


@pytest.mark.parametrize("flags", [4, 28])
@pytest.mark.parametrize("size", [16, 32, 64])
def test_rect_larger_than_mupdf_icon_stays_visible_in_pdfium(tmp_path, flags, size):
    source, output = tmp_path / "Imported.pdf", tmp_path / "Turn.pdf"
    with pdf.open() as document:
        page = document.new_page(width=200, height=220)
        note = page.add_text_annot((18, 50), "Larger icon")
        note.delete_responses()
        document.xref_set_key(note.xref, "Rect", f"[18 {170 - size} {18 + size} 170]")
        document.xref_set_key(note.xref, "F", str(flags))
        document.save(source)

    def dimensions(path):
        with (
            closing(pdfium.PdfDocument(path)) as doc,
            closing(doc[0]) as page,
            closing(page.render(scale=1, draw_annots=True)) as picture,
        ):
            image = picture.to_pil().convert("RGB")
            x, y, right, bottom = ImageChops.difference(
                image, Image.new("RGB", image.size, "white")
            ).getbbox()
            return right - x, bottom - y

    before = source.read_bytes()
    assert dimensions(source) == (size, size)
    with closing(Session(source)) as session:
        if flags == 28 and size > 16:
            state = session.state()
            with pytest.raises(ValueError, match="note"):
                session.edit("rotate", 0, Event(), None, angle=180)
            assert state == session.state() and not list(tmp_path.rglob("*.dpapi"))
        else:
            session.edit("rotate", 0, Event(), None, angle=180)
            session.save(output, Event())
            assert dimensions(output) == (size, size)
    assert source.read_bytes() == before
