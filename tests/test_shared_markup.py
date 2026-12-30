"""Edits must not spread through a shared /Annots array or an existing mark."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth

from core.engine import Session
from tests.test_highlight_user_unit import display

MEDIA = (0, 0, 320, 220)
# Origins in PDF coordinates, independently of the application's word boxes.
TEXT = (("HELLO", 60, 130, 0), ("WORLD", 112, 92, 90))


def marker(doc, name, x):
    """A printable green square with a real appearance and no page backlink."""
    appearance = doc.get_new_xref()
    doc.update_object(
        appearance, "<< /Type /XObject /Subtype /Form /BBox [0 0 16 16] /Resources <<>> >>"
    )
    doc.update_stream(appearance, b"0 .55 .3 rg 0 0 16 16 re f")
    mark = doc.get_new_xref()
    doc.update_object(
        mark,
        f"<< /Type /Annot /Subtype /Square /Rect [{x} 28 {x + 16} 44] /F 4 "
        f"/NM ({name}) /Contents (Keep {name}) /AP << /N {appearance} 0 R >> >>",
    )
    return mark


def fixture(path, layout):
    with pdf.open() as doc:
        for label, x, baseline, angle in TEXT:
            page = doc.new_page(width=MEDIA[2], height=MEDIA[3])
            page.insert_text((x, MEDIA[3] - baseline), label, fontname="helv", fontsize=14)
            page.set_rotation(angle)
        common = [] if layout == "empty" else [marker(doc, "shared", 230)]
        if layout == "multiple":
            common.append(marker(doc, "another", 260))
        for i in range(2):
            if i == 0 or layout == "different":
                refs = common.copy()
                if layout == "different":
                    refs.append(marker(doc, f"only-{i}", 260 + 20 * i))
                array = doc.get_new_xref()
                doc.update_object(array, "[" + " ".join(f"{ref} 0 R" for ref in refs) + "]")
            doc.xref_set_key(doc.page_xref(i), "Annots", f"{array} 0 R")
        doc.save(path)

    # Confirm the alias exists on disk before the editor opens the file.
    with closing(PdfReader(path, strict=True)) as reader:
        a, b = reader.pages
        shared = a.raw_get("/Annots").idnum == b.raw_get("/Annots").idnum
        assert shared == (layout != "different")
        if common:
            assert a["/Annots"][0].idnum == b["/Annots"][0].idnum
        if layout == "different":
            assert a["/Annots"][1].idnum != b["/Annots"][1].idnum


def geometry(index):
    label, x, y, angle = TEXT[index]
    # Helvetica at 14 pt. These are the ascent and descent used by the Reader.
    rect = (x, y - 0.299 * 14, x + stringWidth(label, "Helvetica", 14), y + 1.075 * 14)
    return rect, display(rect, MEDIA, angle)


def annotations(page):
    return [ref.get_object() for ref in page["/Annots"]] if "/Annots" in page else []


def existing(items):
    return [
        (
            note["/NM"],
            note["/Contents"],
            note["/F"],
            list(note["/Rect"]),
            note["/AP"]["/N"].get_data(),
        )
        for note in items
        if note["/Subtype"] == "/Square"
    ]


def visual(page, marked):
    with closing(page.render(scale=2, draw_annots=marked)) as raster:
        return raster.to_pil().convert("RGB")


def verify(source, output, target):
    with (
        closing(PdfReader(source, strict=True)) as before,
        closing(PdfReader(output, strict=True)) as after,
        closing(pdfium.PdfDocument(source)) as base,
        closing(pdfium.PdfDocument(output)) as result,
    ):
        assert len(after.pages) == len(result) == 2
        for i, (label, _, _, angle) in enumerate(TEXT):
            old, new = before.pages[i], after.pages[i]
            assert new.rotation == angle
            assert old.extract_text().strip() == new.extract_text().strip() == label
            original = annotations(old)
            marks = annotations(new)
            assert existing(marks) == existing(original)
            assert len(marks) == len(original) + int(i == target)
            raw, shown = geometry(i)
            if i == target:
                (highlight,) = [item for item in marks if item["/Subtype"] == "/Highlight"]
                left, bottom, right, top = raw
                assert list(map(float, highlight["/QuadPoints"])) == pytest.approx(
                    [left, top, right, top, left, bottom, right, bottom], abs=0.002
                )
                assert highlight["/AP"]["/N"].get_data()
                if "/P" in highlight:
                    assert highlight.raw_get("/P").idnum == new.indirect_reference.idnum
            with closing(base[i]) as original_page, closing(result[i]) as saved_page:
                with (
                    closing(original_page.get_textpage()) as old_text,
                    closing(saved_page.get_textpage()) as new_text,
                ):
                    assert old_text.get_text_bounded() == new_text.get_text_bounded() == label
                    for pos in range(len(label)):
                        glyph = new_text.get_charbox(pos)
                        assert glyph == old_text.get_charbox(pos)
                        assert raw[0] <= glyph[0] < glyph[2] <= raw[2]
                        assert raw[1] <= glyph[1] < glyph[3] <= raw[3]
                clean = visual(original_page, False)
                previous = visual(original_page, True)
                assert bool(ImageChops.difference(previous, clean).getbbox()) == bool(original)
                assert ImageChops.difference(clean, visual(saved_page, False)).getbbox() is None
                changed = ImageChops.difference(previous, visual(saved_page, True)).getbbox()
                if i != target:
                    assert changed is None
                else:
                    # Include the end caps painted outside the text quadrilateral.
                    assert changed is not None
                    assert [n / 2 for n in changed] == pytest.approx(shown, abs=5)


def history(session, source, original, index, folder):
    for operation, marked in (("edited", index), ("undo", None), ("redo", index)):
        if operation != "edited":
            session.edit(operation, index, Event(), lambda *_: None)
        output = folder / f"{operation}.pdf"
        assert not session.save(output, Event())["dirty"]
        verify(source, output, marked)
        assert source.read_bytes() == original


@pytest.mark.parametrize(
    ("layout", "index", "recover"),
    [
        ("empty", 0, False),
        ("empty", 1, True),
        ("one", 0, True),
        ("multiple", 1, False),
        ("different", 0, True),
    ],
)
def test_highlight_never_reaches_another_sheet(tmp_path, layout, index, recover):
    source = tmp_path / "original.pdf"
    fixture(source, layout)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        _, shown = geometry(index)
        (word,) = session.render(index, 1)[0]["words"]
        assert word[:4] == pytest.approx(shown, abs=0.002)
        state = session.edit("highlight", index, Event(), lambda *_: None, rects=[shown])
        assert state["dirty"] and state["undo"]
        if not recover:
            history(session, source, original, index, tmp_path)
    if recover:
        with closing(Session(source)) as session:
            (entry,) = session.journal.scan()
            assert session.recover(entry["id"], Event())["dirty"]
            history(session, source, original, index, tmp_path)
    assert source.read_bytes() == original
