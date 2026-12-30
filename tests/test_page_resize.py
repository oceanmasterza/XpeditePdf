"""Verify sheet size, scale, navigation and clipping in independent readers."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.engine import Session
from core.recovery import _ops
from tests.test_page_crop import create, edit, visual


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "mode,unit", [("media", 1), ("shared", 1), ("inherited", 1.25), ("local", 2)]
)
def test_sheet_and_destinations(tmp_path, angle, mode, unit):
    path = tmp_path / "sheet.pdf"
    create(path, angle=angle, unit=unit, mode=mode)
    original = path.read_bytes()
    result = tmp_path / "new.pdf"
    with closing(Session(path)) as session:
        edit(session, "resize_page", width=60000, height=80000)
        assert tuple(session.doc[0].rect) == (0, 0, 600, 800)
        edit(session, "undo")
        edit(session, "redo")
    with closing(Session(path)) as reopened:
        (record,) = reopened.journal.scan()
        reopened.recover(record["id"], Event())
        reopened.save(result, Event())
    with PdfReader(result, strict=True) as reader:
        page, other = reader.pages
        width, height = (800, 600) if angle % 180 else (600, 800)
        assert page.rotation == angle
        assert list(page.mediabox) == list(page.cropbox) == [0, 0, width, height]
        assert "HELLO" in page.extract_text()
        assert other.extract_text().strip() == "Other sheet"
        assert page["/Annots"][1].get_object()["/Dest"][0] == other.indirect_reference
        box = (0, 0, 400, 300) if mode == "media" else (50, 40, 300, 200)
        left, bottom, w, h = box
        scale = min(width / w, height / h)
        dx = (width - w * scale) / 2 - left * scale
        dy = (height - h * scale) / 2 - bottom * scale
        dest = other["/Annots"][0].get_object()["/A"]["/D"]
        assert dest[0] == page.indirect_reference
        assert list(map(float, dest[2:4])) == pytest.approx(
            [180 * scale + dx, 160 * scale + dy], abs=0.001
        )
        assert list(map(float, page.trimbox)) == pytest.approx(
            [72 * scale + dx, 54 * scale + dy, 308 * scale + dx, 225 * scale + dy], abs=0.001
        )
        assert list(map(float, page["/Annots"][1].get_object()["/Rect"])) == pytest.approx(
            [172 * scale + dx, 154 * scale + dy, 213 * scale + dx, 172 * scale + dy], abs=0.001
        )
    with pdfium.PdfDocument(result) as saved, closing(saved[0]) as sheet:
        assert sheet.get_size() == (600, 800)
    assert visual(path, 1).tobytes() == visual(result, 1).tobytes()
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "change",
    [
        dict(width=True),
        dict(height=0),
        dict(height=1200.0),
        dict(page=-1),
        dict(width=1440001),
        dict(invalid=True),
    ],
)
def test_invalid(change):
    op = dict(kind="resize_page", page=0, width=60000, height=80000) | change
    for decode in (False, True):
        with pytest.raises(ValueError):
            _ops([op], decode=decode)


def test_hidden_artwork_stays_hidden(tmp_path):
    source = tmp_path / "cropped.pdf"
    result = tmp_path / "padded.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=500, height=300)
        page.draw_rect((5, 100, 75, 200), color=None, fill=(1, 0, 0))
        page.draw_rect((200, 100, 300, 200), color=None, fill=(0, 0, 1))
        page.set_cropbox(pdf.Rect(100, 0, 400, 300))
        doc.save(source)
    with closing(Session(source)) as session:
        edit(session, "resize_page", width=50000, height=30000)
        session.save(result, Event())
    image = visual(result, 0)
    assert image.getpixel((40, 150)) == (255, 255, 255)
    assert image.getpixel((240, 150)) == (0, 0, 255)


@pytest.mark.parametrize("large", [True, False])
@pytest.mark.parametrize("mutation", ["link", "art", "program"])
def test_damaged_stage(tmp_path, monkeypatch, large, mutation):
    from core import engine, snapshot, storage

    if large:
        if not storage._protected_staging(tmp_path):
            pytest.skip("Protected staging required")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    path = create(tmp_path / "source.pdf", angle=90, mode="inherited")
    result = tmp_path / "resized.pdf"
    write = snapshot.write

    def damage(document, target, cancel):
        with pdf.open(stream=document.tobytes(garbage=1), filetype="pdf") as wrong:
            if mutation == "link":
                link = wrong[1].annot_xrefs()[0][0]
                wrong.xref_set_key(link, "A/D", f"[{wrong.page_xref(0)} 0 R /Fit]")
            if mutation == "art":
                wrong.xref_set_key(wrong.page_xref(0), "ArtBox", "[5 5 50 50]")
            if mutation == "program":
                wrong.update_stream(wrong[0].get_contents()[0], b"q ")
            write(wrong, target, cancel)

    with closing(Session(path)) as session:
        edit(session, "resize_page", width=59528, height=84189)
        (journal,) = tmp_path.rglob("*.dpapi")
        before = journal.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(snapshot, "write", damage)
            with pytest.raises(ValueError, match="verification failed"):
                session.save(result, Event())
        assert not result.exists() and before == journal.read_bytes()
        session.save(result, Event())
    with pdfium.PdfDocument(result) as saved, closing(saved[0]) as sheet:
        assert sheet.get_size() == pytest.approx((595.28, 841.89), abs=0.001)


def test_cut_number_cannot_bypass_crop_warning(tmp_path):
    from tests.test_crop_amounts import cut, source

    path = source(tmp_path / "bill.pdf")
    with closing(Session(path)) as session:
        cut(session, 405)
        before = session.state()
        with pytest.raises(ValueError, match="cut through a number"):
            edit(session, "resize_page", width=60000, height=80000)
        assert session.state() == before and session.render(0, 1)[0]["crop_warning"]


def test_mark_resize_save_and_move(tmp_path):
    from tests.test_append import additional

    path = tmp_path / "mark.pdf"
    additional(path, "markup")
    result = tmp_path / "saved.pdf"
    with closing(Session(path)) as session:
        edit(session, "resize_page", index=1, width=72000, height=83250)
        edit(session, "move", index=1, target=0)
        session.save(result, Event())
    with PdfReader(path, strict=True) as original, PdfReader(result, strict=True) as saved:
        old = original.pages[1]["/Annots"][0].get_object()
        new = saved.pages[0]["/Annots"][0].get_object()
        assert new.raw_get("/P") == saved.pages[0].indirect_reference
        assert list(map(float, new["/QuadPoints"])) == pytest.approx(
            [
                (float(v) - (10 if i % 2 == 0 else 15)) * 2.25
                for i, v in enumerate(old["/QuadPoints"])
            ],
            abs=0.001,
        )


def test_unbalanced_graphics_refused(tmp_path):
    path = tmp_path / "unsafe.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((55, 55), "Body")
        doc.update_stream(page.get_contents()[0], b"Q")
        doc.save(path)
    with closing(Session(path)) as session:
        with pytest.raises(ValueError, match="isolate"):
            edit(session, "resize_page", width=60000, height=80000)
        assert not session.state()["dirty"] and not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_print_bounds_on_new_sheet(tmp_path, angle):
    from PIL import Image

    path = tmp_path / "art.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=200)
        page.draw_rect(page.rect, color=None, fill=(0, 0, 1))
        page.set_rotation(angle)
        doc.save(path)
    with closing(Session(path)) as session:
        edit(session, "resize_page", width=60000, height=60000)
        for preview in (True, False):
            meta, raw = session.render(0, 1, printing=True, preview=preview, fit_points=(500, 400))
            assert meta["size"] == [600, 600] and (meta["width"], meta["height"]) == (400, 400)
            image = Image.frombytes("RGB", (400, 400), raw)
            expected = (100, 0, 300, 400) if angle % 180 else (0, 100, 400, 300)
            assert (
                image.getchannel("R").point(lambda v: 255 if v < 128 else 0).getbbox() == expected
            )


def test_marked_page_and_cancelled_resize(session, monkeypatch, tmp_path):
    from core import page_resize
    from tests.test_mark_review import add, one

    first = add(session, 0, "Reviewed", "Field")
    before = session.state()
    (journal,) = tmp_path.rglob("*.dpapi")
    previous = journal.read_bytes()
    cancel = Event()
    real = page_resize._links

    def interrupt(*args):
        real(*args)
        cancel.set()

    with monkeypatch.context() as patch:
        patch.setattr(page_resize, "_links", interrupt)
        with pytest.raises(InterruptedError):
            session.edit("resize_page", 0, cancel, print, width=60000, height=80000)
    assert before == session.state() and journal.read_bytes() == previous
    edit(session, "resize_page", width=60000, height=80000)
    one(session, 0, first, "Reviewed")
    session.save(tmp_path / "marked.pdf", Event())
