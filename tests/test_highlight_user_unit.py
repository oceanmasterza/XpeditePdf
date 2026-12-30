"""Verify scaled display coordinates and saved highlights independently of app matrices."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader

from core.engine import Session


def display(rect, crop, angle):
    """Raw PDF coordinates to clockwise rotated, top-left crop coordinates."""
    left, bottom, right, top = rect
    x0, y0, x1, y1 = crop
    if angle == 0:
        return [left - x0, y1 - top, right - x0, y1 - bottom]
    if angle == 90:
        return [bottom - y0, left - x0, top - y0, right - x0]
    if angle == 180:
        return [x1 - right, bottom - y0, x1 - left, top - y0]
    return [y1 - top, x1 - right, y1 - bottom, x1 - left]


def visual(path):
    with (
        closing(pdfium.PdfDocument(path)) as doc,
        closing(doc[0]) as page,
        closing(page.render(scale=2, draw_annots=True)) as image,
        closing(page.get_textpage()) as text,
    ):
        assert text.get_text_bounded() == "HELLO"
        return image.to_pil().convert("RGB"), [text.get_charbox(i) for i in range(5)]


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "unit,crop",
    [
        (2, (0, 0, 320, 220)),
        (2, (17, 20, 300, 201)),
        (1.25, (17, 20, 300, 201)),
    ],
)
def test_scaled_highlight_round_trip(tmp_path, angle, unit, crop):
    src, dst = tmp_path / "source.pdf", tmp_path / "marked.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=320, height=220)
        page.insert_text((60, 90), "HELLO", fontname="helv", fontsize=14)
        doc.xref_set_key(page.xref, "CropBox", "[" + " ".join(map(str, crop)) + "]")
        doc.xref_set_key(page.xref, "UserUnit", str(unit))
        page.set_rotation(angle)
        doc.save(src)
    original = src.read_bytes()
    # Base-14 Helvetica at 14 pt, baseline 130 in bottom-left PDF coordinates.
    # HELLO advances 722+667+556+556+778 thousandths of an em.
    left, bottom, right, top = raw = (60, 130 - 0.299 * 14, 60 + 3.279 * 14, 130 + 1.075 * 14)
    target = display(raw, crop, angle)
    shown = [unit * v for v in target]
    w, h = crop[2] - crop[0], crop[3] - crop[1]
    if angle in (90, 270):
        w, h = h, w
    with closing(Session(src)) as session:
        data, _ = session.render(0, 1, native=True)
        assert data["size"] == pytest.approx([w * unit, h * unit])
        [word] = data["words"]
        assert word[4] == "HELLO" and word[:4] == pytest.approx(shown, abs=0.002)
        for query in ("HELLO", "hello"):
            result = session.find(0, query, 1, Event(), lambda *_: None)
            assert result["index"] == 0 and len(result["hits"]) == 1
            assert result["hits"][0] == pytest.approx(shown, abs=0.002)
        # Do not feed the app's own output back into its inverse. Two wrong
        # transforms could otherwise cancel each other and hide this bug.
        session.edit("highlight", 0, Event(), lambda *_: None, rects=[shown])
        session.save(dst, Event())
    assert src.read_bytes() == original
    with closing(PdfReader(dst, strict=True)) as result:
        page = result.pages[0]
        assert page.rotation == angle and float(page["/UserUnit"]) == unit
        assert tuple(page.cropbox) == crop
        [ref] = page["/Annots"]
        mark = ref.get_object()
        assert mark["/Subtype"] == "/Highlight"
        assert list(map(float, mark["/QuadPoints"])) == pytest.approx(
            [left, top, right, top, left, bottom, right, bottom], abs=0.002
        )
    before, old_boxes = visual(src)
    after, new_boxes = visual(dst)
    assert old_boxes == new_boxes
    for x0, y0, x1, y1 in new_boxes:
        assert left <= x0 < x1 <= right and bottom <= y0 < y1 <= top
    # Compare the painted position in the independent renderer. Round caps
    # can extend a few units beyond the ends of a 14 pt highlight.
    changes = ImageChops.difference(before, after).getbbox()
    assert changes
    sx, sy = after.width / w, after.height / h
    painted = [v / s for v, s in zip(changes, (sx, sy, sx, sy))]
    assert painted == pytest.approx(target, abs=5)
