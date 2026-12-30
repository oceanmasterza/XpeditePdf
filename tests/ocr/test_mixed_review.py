"""A page number or hidden field is not proof that the body is searchable."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from PySide6.QtWidgets import QLabel

from apps.recognition import OcrResults
from core.engine import Session
from core.ocr import OcrCancelled, batch
from tests.test_text_choice import app as app


def make(path):
    with pdf.open() as doc:
        image = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 16, 16), False)
        image.clear_with(170)
        for size, rotation in [(50, 0), (199, 0), (200, 90), (300, 270)]:
            page = doc.new_page(width=400, height=400)
            page.insert_image((0, 0, size, size), pixmap=image)
            page.insert_text((10, 390), "Footer")
            page.set_rotation(rotation)
        doc.save(path)
    return path


def review(path):
    original = path.read_bytes()
    with closing(Session(path)) as session:
        before = session.state()
        result = session.edit("ocr_range", 1, Event(), lambda *_: None, last=3, language="eng")
        report = result.pop("ocr_report")
        assert report["existing"] == [2, 3, 4] and not report["recognized"]
        assert result == before and not session.past
        assert [p.rotation for p in session.doc] == [0, 0, 90, 270]
    assert path.read_bytes() == original
    return report


def test_range_result_warning_does_not_count_a_row_twice(app, tmp_path):
    report = review(make(tmp_path / "Mixed.pdf"))
    assert report["mixed"] == [3, 4]
    dialog = OcrResults(None, 2, report)
    model = dialog.table.model()
    assert model.rowCount() == 3
    assert model.index(0, 1).data() == "Skipped · Existing text"
    assert model.index(1, 1).data() == "Skipped · Text + image"
    assert any("image" in label.text() for label in dialog.findChildren(QLabel))
    dialog.table.selectRow(2)
    assert dialog.page_index() == 3
    dialog.reject()


@pytest.mark.parametrize(
    "failure",
    [ValueError, pdf.mupdf.FzErrorLimit, pdf.mupdf.FzErrorArgument, pdf.mupdf.FzErrorUnsupported],
)
def test_failed_image_check_keeps_existing_text_skipped(tmp_path, monkeypatch, failure):
    def unsupported(*_):
        raise failure("No display list")

    monkeypatch.setattr(batch.m, "fz_run_page_contents", unsupported)
    result = review(make(tmp_path / "Unknown.pdf"))
    assert result["unclassified"] == [2, 3, 4]
    assert "mixed" not in result


def test_stop_while_examining_image_coverage(tmp_path, monkeypatch):
    cancel = Event()

    def stopped(*_):
        cancel.set()

    monkeypatch.setattr(batch.m, "fz_run_page_contents", stopped)
    with closing(Session(make(tmp_path / "Cancel.pdf"))) as session:
        before = session.state()
        with pytest.raises(OcrCancelled):
            session.edit("ocr_range", 0, cancel, lambda *_: None, last=3, language="eng")
        assert session.state() == before and not session.past


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("stencil", [False, True])
def test_tiled_scans_and_masks(rotation, stencil):
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.insert_text((10, 590), "Footer")
        image = pdf.Pixmap(pdf.csGRAY, pdf.IRect(0, 0, 8, 8), False)
        image.clear_with(170)
        for offset in range(0, 600, 120):
            ref = page.insert_image(
                (0, offset, 400, offset + 120), pixmap=image, keep_proportion=False
            )
        if stencil:
            doc.xref_set_key(ref, "ImageMask", "true")
            doc.xref_set_key(ref, "ColorSpace", "null")
            doc.xref_set_key(ref, "BitsPerComponent", "1")
            doc.update_stream(ref, bytes([170] * 8))
        page.set_rotation(rotation)
        assert batch._large_image(page, Event())


def test_overlapping_images_count_once():
    boxes = [(0, 0, 100, 20), (0, 1, 100, 21)]
    assert not batch._covers_quarter(boxes, 10000)
    assert batch._covers_quarter(boxes + [(0, 21, 100, 25)], 10000)


def test_too_many_distinct_images_request_review():
    with pdf.open() as doc:
        page = doc.new_page()
        image = pdf.Pixmap(pdf.csGRAY, pdf.IRect(0, 0, 8, 8), False)
        image.clear_with(170)
        ref = 0
        for i in range(129):
            ref = page.insert_image((i, 0, i + 1, 1), pixmap=image, xref=ref)
        with pytest.raises(ValueError, match="Incomplete image"):
            batch._large_image(page, Event())
