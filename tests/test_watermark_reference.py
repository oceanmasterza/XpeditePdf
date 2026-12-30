"""Verify full saved-page appearance, selective removal and replay independently."""

from contextlib import closing
from math import atan2, degrees
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader

from core.engine import Session
from tests.test_append import edit
from tests.test_furniture_reference import _ANGLES, _CROP, _source
from tests.test_number_pages_independent import image_and_text


def change(session, **options):
    return edit(session, "number_pages", **dict({"first": 1, "last": 5}, **options))


@pytest.mark.parametrize("angle,opacity", [(0, 5), (30, 20), (45, 60)])
def test_reopen_and_selectively_remove(tmp_path, angle, opacity):
    src, marked, partial, clean = [
        tmp_path / f"{name}.pdf" for name in ("original", "marked", "partial", "clean")
    ]
    _source(src)
    before = src.read_bytes()
    with closing(Session(src)) as live:
        change(live, position="top-left", template="Header {page}")
        change(live, watermark="DRAFT", angle=angle, opacity=opacity)
        change(live, position="bottom-right", template="End")
        live.save(marked, Event())
    preserved = marked.read_bytes()
    with closing(Session(marked)) as live:
        change(live, remove="watermark", first=0, last=4)
        change(live, remove="header", first=0, last=6)
        edit(live, "undo")
        assert "Header" in live.doc[1].get_text()
        edit(live, "redo")
        live.save(partial, Event())
    with closing(Session(partial)) as live:
        change(live, remove="footer")
        change(live, remove="watermark")
        live.save(clean, Event())
    assert src.read_bytes() == before and marked.read_bytes() == preserved
    with (
        PdfReader(marked, strict=True) as check,
        pdfium.PdfDocument(src) as original,
        pdfium.PdfDocument(marked) as result,
        pdfium.PdfDocument(partial) as some,
        pdfium.PdfDocument(clean) as restored,
    ):
        for i, rotation in enumerate(_ANGLES):
            page = check.pages[i]
            assert page.rotation == rotation and tuple(page.cropbox) == _CROP
            image, body = image_and_text(original, i)
            changed, text = image_and_text(result, i)
            remaining, labels = image_and_text(some, i)
            final, restored_text = image_and_text(restored, i)
            assert body == restored_text and ImageChops.difference(final, image).getbbox() is None
            if not 1 <= i < 5:
                assert ImageChops.difference(image, changed).getbbox() is None
                assert ImageChops.difference(image, remaining).getbbox() is None
                continue
            assert "Header" in text and "End" in text
            assert "Header" not in labels and "End" in labels
            assert ("DRAFT" in labels) == (i == 4)
            matrices = []

            def visit(text, cm, tm, font, size):
                if "DRAFT" in text:
                    matrices.append(tm)

            assert "DRAFT" in page.extract_text(visitor_text=visit)
            (matrix,) = matrices
            direction = degrees(atan2(matrix[1], matrix[0])) - rotation
            assert (direction - angle + 180) % 360 - 180 == pytest.approx(0, abs=0.01)
            states = page["/Resources"]["/ExtGState"]
            assert [float(st["/ca"]) for st in states.values()] == pytest.approx([opacity / 100])
            box = (0, 100, image.width, image.height - 100)
            delta = ImageChops.difference(changed, image).crop(box)
            assert delta.getbbox()
            assert max(hi for lo, hi in delta.getextrema()) == pytest.approx(
                255 * 0.65 * opacity / 100, abs=3
            )
            if i < 4:
                assert ImageChops.difference(remaining, image).crop(box).getbbox() is None
            else:
                assert ImageChops.difference(remaining, changed).crop(box).getbbox() is None


def test_readd_subset_and_ignore_legacy_numbers(tmp_path):
    src = tmp_path / "base.pdf"
    _source(src)
    with closing(Session(src)) as live:
        change(live, position="top-left", prefix="No ", suffix="", digits=1, start=1)
        with pytest.raises(ValueError, match="No matching"):
            change(live, remove="header")
        change(live, watermark="FIRST", angle=0, opacity=30)
        with pytest.raises(ValueError, match="watermark"):
            change(live, watermark="SECOND", angle=30, opacity=20)
        change(live, remove="watermark", first=2, last=4)
        change(live, watermark="SECOND", angle=30, opacity=20, first=2, last=4)
        assert "No 2" in live.doc[2].get_text()
        assert "FIRST" in live.doc[1].get_text()
        assert "SECOND" in live.doc[2].get_text() and "FIRST" not in live.doc[2].get_text()


def test_altered_program_refused(tmp_path):
    src, path, changed = [tmp_path / f"{name}.pdf" for name in ("initial", "created", "changed")]
    _source(src)
    with closing(Session(src)) as live:
        change(live, watermark="TEST", angle=0, opacity=30)
        live.save(path, Event())
    with pdf.open(path) as doc:
        ref = doc[2].get_contents()[-1]
        doc.update_stream(ref, doc.xref_stream(ref) + b"\n0 0 10 10 re f\n")
        doc.save(changed)
    original = changed.read_bytes()
    with closing(Session(changed)) as live:
        with pytest.raises(ValueError, match="verify"):
            change(live, remove="watermark")
        assert not live.state()["dirty"] and "TEST" in live.doc[1].get_text()
    assert changed.read_bytes() == original


def test_removal_cancellation_preserves_recovered_state(tmp_path):
    source = tmp_path / "Review.pdf"
    _source(source)
    original = source.read_bytes()
    with closing(Session(source)) as live:
        change(live, watermark="Draft", opacity=25, angle=0)
        change(live, remove="watermark", first=2, last=3)
    with closing(Session(source)) as live:
        (entry,) = live.journal.scan()
        live.recover(entry["id"], Event())
        assert "Draft" in live.doc[1].get_text() and "Draft" not in live.doc[2].get_text()
        before = live.state()
        (journal,) = tmp_path.rglob("*.dpapi")
        data = journal.read_bytes()
        cancel = Event()

        def stop(done, total):
            if done == total:
                cancel.set()

        with pytest.raises(InterruptedError):
            live.edit("number_pages", 0, cancel, stop, first=1, last=5, remove="watermark")
        assert journal.read_bytes() == data
        assert before == live.state()
        assert "Draft" in live.doc[1].get_text()
    assert source.read_bytes() == original
