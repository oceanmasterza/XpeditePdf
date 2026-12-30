"""Synthetic presentation frames. No screen, speaker, printer or external files."""

from contextlib import closing
from threading import Event
from types import SimpleNamespace

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops, ImageStat

from core import ink, slides, worker
from core.engine import Session
from tests.print_reference import PAGES, RED, TEAL, WHITE, make_source
from tests.test_ink import _ticket


def show(session, index=0, cancel=None, **opts):
    request = dict(index=index, revision=session.revision, width=800, height=600)
    return slides.frame(session, cancel or Event(), **(request | opts))


def image(pix):
    assert isinstance(pix, pdf.Pixmap)
    assert not pix.alpha and pix.n == 3 and pix.stride == pix.width * 3
    assert pix.colorspace.name == "DeviceRGB"
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def reference(source, index, scale):
    with (
        closing(pdfium.PdfDocument(source)) as doc,
        closing(doc[index]) as page,
        closing(page.render(scale=scale, draw_annots=True)) as bmp,
    ):
        return bmp.to_pil().convert("RGB")


def test_whole_crop_all_rotations_and_screen_annotation_visibility(tmp_path):
    path = make_source(tmp_path / "Frames.pdf")
    original = path.read_bytes()
    with closing(Session(path)) as session:
        state = session.state()
        for index, (w, h, angle, _) in enumerate(PAGES):
            if angle % 180:
                w, h = h, w
            # Fit by width or height. Keep the extra screen space out of the frame.
            size = (2 * w, 2 * h)
            width, height = (size[0] + 79, size[1]) if index % 2 else (size[0], size[1] + 123)
            data, pix = show(session, index, width=width, height=height)
            assert data == dict(index=index, revision=0, width=size[0], height=size[1])
            seen = image(pix)
            expected = reference(path, index, 2)
            assert seen.size == expected.size == size
            diff = ImageChops.difference(seen, expected)
            assert max(ImageStat.Stat(diff).mean) < 3
            for frame in (seen, expected):
                upright = frame.rotate(angle, expand=True)
                # Screen-only red and ordinary teal, then print-only and hidden.
                for x, rgb in zip((0.2, 0.4, 0.6, 0.8), (RED, TEAL, WHITE, WHITE)):
                    at = (int(x * upright.width), int(0.68 * upright.height))
                    assert upright.getpixel(at) == pytest.approx(rgb, abs=2)
                for x in (0, upright.width - 1):
                    for y in (0, upright.height - 1):
                        assert upright.getpixel((x, y)) == pytest.approx((19, 35, 68), abs=2)
        assert session.state() == state and not session.doc.is_dirty
    assert path.read_bytes() == original


def test_present_current_unsaved_mark_and_rotation_then_undo(session):
    source = session.path.read_bytes()
    size = dict(width=900, height=792)
    _, first = show(session, **size)
    rect = session.doc[0].get_text("words")[0][:4]
    session.edit("highlight", 0, Event(), None, rects=[rect])
    _, highlighted = show(session, **size)
    changed = ImageChops.difference(image(first), image(highlighted)).getbbox()
    assert changed and changed[0] <= rect[0] and changed[2] >= rect[2]
    session.edit("rotate", 0, Event(), None, angle=90)
    before = session.state()
    assert before["dirty"]
    data, rotated = show(session, width=792, height=612)
    assert data == dict(index=0, revision=2, width=792, height=612)
    assert session.state() == before
    expected = reference(session.doc.tobytes(), 0, 1)
    assert max(ImageStat.Stat(ImageChops.difference(image(rotated), expected)).mean) < 2
    assert session.path.read_bytes() == source
    with pytest.raises(ValueError, match="changed"):
        show(session, _source=SimpleNamespace(document=session.doc))
    session.edit("undo", 0, Event(), None)
    assert show(session, **size)[1].digest == highlighted.digest
    session.edit("undo", 0, Event(), None)
    assert show(session, **size)[1].digest == first.digest


def test_closed_sticky_note_renders_only_icon_and_sends_no_comment(tmp_path):
    path = tmp_path / "Note.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=240, height=160)
        note = page.add_text_annot((50, 50), "Private comment", icon="Comment")
        note.update()
        doc.save(path)
    with closing(Session(path)) as session:
        data, pix = show(session, width=240, height=160)
        assert data == dict(index=0, revision=0, width=240, height=160)
        for seen in (image(pix), reference(path, 0, 1)):
            assert ImageChops.invert(seen).getbbox() == (50, 50, 66, 66)


def test_read_protected_pdf_without_copy_print_or_text_transport(tmp_path, source, monkeypatch):
    path = tmp_path / "Read only.pdf"
    with pdf.open(source) as original:
        original.save(path, encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="sample", permissions=0)
    with closing(Session(path)) as session:
        state = session.state()
        assert not state["can_print"] and not state["can_copy"]
        for method in ("get_text", "get_textpage", "get_texttrace"):
            monkeypatch.setattr(pdf.Page, method, lambda *_a, **_k: pytest.fail("Extracted text"))
        data, pix = show(session, width=612, height=792)
        assert data == dict(index=0, revision=0, width=612, height=792)
        assert image(pix).convert("L").getextrema() == (0, 255)
        assert session.state() == state


def test_borrowed_initial_document_when_main_xref_is_suspended(session):
    expected = show(session, 1)[1].digest
    with pdf.open(session.path) as other:
        session.doc.close()
        source = SimpleNamespace(document=other)
        assert show(session, 1, _source=source)[1].digest == expected
        assert not other.is_closed


@pytest.mark.parametrize(
    "changes",
    [
        dict(index=-1),
        dict(index=True),
        dict(index=3),
        dict(index=1.0),
        dict(revision=False),
        dict(revision=-1),
        dict(revision=1),
        dict(revision=0.0),
        dict(width=0),
        dict(height=-1),
        dict(width=True),
        dict(height="128"),
        dict(height=2**31),
        dict(width=1.5),
    ],
)
def test_bad_request_never_draws(session, monkeypatch, changes):
    monkeypatch.setattr(pdf.Page, "get_pixmap", lambda *a, **k: pytest.fail("Unwanted render"))
    with pytest.raises(ValueError):
        show(session, **changes)


def test_nonprinting_ink_refused_before_render(tmp_path, monkeypatch):
    source = tmp_path / "Nonmarking.pdf"
    source.write_bytes(_ticket(True))
    monkeypatch.setattr(pdf.Page, "get_pixmap", lambda *a, **k: pytest.fail("Unsafe render"))
    with closing(Session(source)) as session, pytest.raises(ValueError, match="nonprinting ink"):
        show(session)


@pytest.mark.parametrize("phase", ["preset", "ink", "draw", "before", "after", "revision"])
def test_cancel_or_changed_source_never_returns_a_frame(session, monkeypatch, phase):
    cancel = Event()
    draw = pdf.Page.get_pixmap
    seen = []

    def interrupted(*args, **kwargs):
        seen.append(True)
        pix = draw(*args, **kwargs)
        if phase == "draw":
            cancel.set()
        elif phase == "after":
            session.stamp = None
        elif phase == "revision":
            session.revision += 1
        return pix

    monkeypatch.setattr(pdf.Page, "get_pixmap", interrupted)
    if phase == "before":
        session.stamp = None
    elif phase == "preset":
        cancel.set()
    elif phase == "ink":
        monkeypatch.setattr(ink, "require_raster", lambda _: cancel.set())
    error = {"revision": ValueError, "before": RuntimeError, "after": RuntimeError}
    with pytest.raises(error.get(phase, InterruptedError)):
        show(session, cancel=cancel)
    assert bool(seen) == (phase in ("draw", "after", "revision"))


def test_fractional_fit_and_native_caps(tmp_path):
    path = tmp_path / "Plan.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=557.75, height=729.25)
        page.set_cropbox((9.25, 18.125, 530.125, 677.5))
        page.set_rotation(270)
        doc.new_page(width=10000, height=100)
        doc.save(path)
    with closing(Session(path)) as session:
        _, pix = show(session, width=713, height=801)
        assert pix.width == 713 and pix.height == pytest.approx(713 * 520.875 / 659.375, abs=1)
        _, pix = show(session, width=15360, height=8640)
        assert 11_980_000 < pix.width * pix.height <= 12_000_000
        assert worker.strip_height(pix.width, pix.height) > 0
        _, pix = show(session, 1, width=15360, height=8640)
        assert (pix.width, pix.height) == (8192, 82)
