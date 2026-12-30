"""Reading an appearance must never commit a temporary page orientation."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest

from core.engine import Session
from core.ocr import OcrError
from tests.test_split import _pixels


def fixture(path, mode):
    with pdf.open() as doc:
        page = doc.new_page(width=430, height=230)
        page.insert_text((20, 70), "Rotation safety test.")
        if mode == "inherited":
            parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
            doc.xref_set_key(parent, "Rotate", "90")
            doc.update_object(page.xref, doc.xref_object(page.xref).replace("/Rotate 0", ""))
        elif mode == "indirect":
            value = doc.get_new_xref()
            doc.update_object(value, "270")
            doc.xref_set_key(page.xref, "Rotate", f"{value} 0 R")
        else:
            page.set_rotation(180)
        doc.new_page(width=430, height=230)
        doc.save(path)


@pytest.mark.parametrize("mode", ["inherited", "indirect", "explicit"])
@pytest.mark.parametrize("operation", ["ocr", "ocr_range", "skip"])
def test_failed_trace_or_skipped_page_has_original_rotation(tmp_path, monkeypatch, mode, operation):
    source, dest = tmp_path / "rotated.pdf", tmp_path / "copy.pdf"
    fixture(source, mode)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        state = session.state()
        ref = session.doc.page_xref(0)
        raw = session.doc.xref_get_key(ref, "Rotate")
        rotation = session.doc[0].rotation
        assert rotation
        if operation == "skip":
            result = session.edit("ocr_range", 0, Event(), print, last=0, language="eng")
            assert result["ocr_report"]["existing"] == [1]
        else:

            def fail(*_):
                assert session.doc[0].rotation == 0
                raise RuntimeError("Native trace interrupted")

            with monkeypatch.context() as patch:
                patch.setattr(pdf.mupdf, "fz_run_page", fail)
                with pytest.raises((RuntimeError, OcrError), match="Native trace interrupted"):
                    session.edit(operation, 0, Event(), print, last=0, language="eng")
        assert session.state() == state and session.doc[0].rotation == rotation
        assert session.doc.xref_get_key(ref, "Rotate") == raw
        session.save(dest, Event())
    with pdfium.PdfDocument(source) as reference, pdfium.PdfDocument(dest) as saved:
        assert _pixels(saved, 0) == _pixels(reference, 0)
        assert _pixels(saved, 1) == _pixels(reference, 1)
    assert source.read_bytes() == original
    assert not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("mode", ["inherited", "indirect", "explicit"])
@pytest.mark.parametrize("method", ["text_trace", "paint_log"])
def test_read_only_painting_and_device_failures(tmp_path, monkeypatch, mode, method):
    from core import page_objects

    path = tmp_path / "rotated.pdf"
    fixture(path, mode)
    baseline = path.read_bytes()
    with pdf.open(path) as doc, pdf.open(path) as control:
        page = doc[0]
        key = doc.xref_get_key(page.xref, "Rotate")
        rotation = page.rotation
        native = "get_texttrace" if method == "text_trace" else "get_bboxlog"
        inspect = getattr(page_objects, method)
        assert inspect(page) == getattr(control[0], native)()
        assert doc.xref_get_key(page.xref, "Rotate") == key

        def interrupted(*args):
            assert page.rotation == 0
            raise RuntimeError("Simulated device close failure")

        with monkeypatch.context() as patch:
            patch.setattr(pdf.mupdf, "fz_close_device", interrupted)
            with pytest.raises(RuntimeError, match="close failure"):
                inspect(page)
        assert page.rotation == rotation
        assert doc.xref_get_key(page.xref, "Rotate") == key
        assert inspect(page) == getattr(control[0], native)()
    assert path.read_bytes() == baseline


def test_pending_edits_and_checkpoint_survive_failed_ocr_read(tmp_path, monkeypatch):
    src, copy = tmp_path / "edited.pdf", tmp_path / "finished.pdf"
    fixture(src, "inherited")
    original = src.read_bytes()
    with closing(Session(src)) as session:
        start = session.edit("rotate", 1, Event(), print, angle=90)
        (draft,) = tmp_path.rglob("*.dpapi")
        baseline = draft.read_bytes()

        def fail(*_):
            raise RuntimeError("Page read failed")

        with monkeypatch.context() as patch:
            patch.setattr(pdf.mupdf, "fz_run_page", fail)
            with pytest.raises(OcrError, match="Page read failed"):
                session.edit("ocr_range", 0, Event(), print, last=1, language="eng")
        assert start["dirty"] and start == session.state()
        assert draft.read_bytes() == baseline
        assert session.doc[0].rotation == 90 and session.doc[1].rotation == 90
        session.save(copy, Event())
        assert not draft.exists()
    with pdfium.PdfDocument(src) as first, pdfium.PdfDocument(copy) as last:
        assert _pixels(first, 0) == _pixels(last, 0)
        assert first[1].get_rotation() == 0 and last[1].get_rotation() == 90
    assert original == src.read_bytes()
