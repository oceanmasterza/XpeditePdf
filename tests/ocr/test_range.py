"""Acceptance checks for atomic, reversible OCR over a mixed page range."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.engine import Session
from core.ocr import OcrCancelled, OcrError, overlay
from core.recovery import _ops

from .targets import SAMPLES
from .test_overlay import scan_pdf


def mixed_pdf(path):
    with pdf.open() as document:
        document.new_page(width=400, height=110).insert_text((20, 60), "Existing text")
        for angle in [0, 90]:
            scan, _ = scan_pdf(SAMPLES["eng"], angle=angle)
            with pdf.open(stream=scan, filetype="pdf") as image:
                document.insert_pdf(image)
            document.new_page(width=400, height=110)
        page = document[2]
        raster = page.get_pixmap()
        page.insert_image(page.rect, stream=raster.tobytes())
        document.save(path)
    return path


def ignore(*args):
    pass


def read_independent(path):
    with pdfium.PdfDocument(path) as document:
        for index in range(len(document)):
            page = document[index]
            yield (
                page.render(scale=2).to_pil().tobytes(),
                " ".join(page.get_textpage().get_text_range().split()),
            )


def test_range_recovery_original_and_search(tmp_path, monkeypatch):
    path = mixed_pdf(tmp_path / "mixed.pdf")
    initial = path.read_bytes()
    before = list(read_independent(path))
    cancel = Event()
    with closing(Session(path)) as session:
        result = session.edit("ocr_range", 0, cancel, ignore, last=4, language="eng")
        report = result["ocr_report"]
        assert report["recognized"] == [2, 4]
        assert report["existing"] == [1]
        assert report["blank"] == [3, 5]
        assert len(report["scores"]) == 2 and all(50 <= score <= 100 for score in report["scores"])
        assert result["revision"] == len(session.past) == 1 and result["dirty"]
    monkeypatch.setattr(overlay, "recognize", lambda *a, **kw: pytest.fail("reran OCR"))
    output = tmp_path / "searchable.pdf"
    with closing(Session(path)) as session:
        [record] = session.journal.scan()
        recovered = session.recover(record["id"], cancel)
        assert recovered["dirty"] and recovered["undo"]
        assert session.find(0, "Invoice number", 1, cancel, ignore)["index"] == 1
        assert session.find(2, "Invoice number", 1, cancel, ignore)["index"] == 3
        undo = session.edit("undo", 0, cancel, ignore)
        assert not undo["dirty"] and not undo["undo"]
        assert not session.find(0, "Invoice", 1, cancel, ignore)["hits"]
        redo = session.edit("redo", 0, cancel, ignore)
        assert redo["dirty"] and redo["undo"]
        session.save(output, cancel)
    assert not list(tmp_path.rglob("*.dpapi"))
    assert path.read_bytes() == initial
    after = list(read_independent(output))
    expected = " ".join(SAMPLES["eng"])
    assert [x[0] for x in before] == [x[0] for x in after]
    assert [x[1] for x in after] == ["Existing text", expected, "", expected, ""]
    assert [" ".join(p.extract_text().split()) for p in PdfReader(output, strict=True).pages] == [
        x[1] for x in after
    ]


def test_cancel_midrange_and_noop_preserve_redo(tmp_path):
    cancel = Event()
    path = mixed_pdf(tmp_path / "mixed.pdf")
    with closing(Session(path)) as session:
        session.edit("rotate", 0, cancel, ignore, angle=90)
        state = session.edit("undo", 0, cancel, ignore)

        def stop(done, total):
            if done >= 2:
                cancel.set()

        with pytest.raises(OcrCancelled):
            session.edit("ocr_range", 0, cancel, stop, last=4, language="eng")
        assert session.state() == state
        assert not session.doc[1].get_text()
        cancel.clear()
        skipped = session.edit("ocr_range", 0, cancel, ignore, last=0, language="eng")
        assert skipped.pop("ocr_report") == dict(recognized=[], existing=[1], blank=[], scores=[])
        assert skipped == state and not list(tmp_path.rglob("*.dpapi"))
        session.edit("redo", 0, cancel, ignore)
        assert session.doc[0].rotation == 90


def test_layers_follow_structure_and_partial_interval(tmp_path):
    cancel = Event()
    with closing(Session(mixed_pdf(tmp_path / "mixed.pdf"))) as session:
        result = session.edit("ocr_range", 1, cancel, ignore, last=2, language="eng")
        assert result["ocr_report"]["recognized"] == [2]
        assert not session.doc[3].get_text()
        for action, page, options in [
            ("move", 1, dict(target=4)),
            ("duplicate", 4, {}),
            ("delete", 0, {}),
            ("move", 4, dict(target=0)),
            ("duplicate", 1, {}),
            ("delete", 5, {}),
        ]:
            session.edit(action, page, cancel, ignore, **options)
            assert session._searchable_pages() == {
                p.number for p in session.doc if p.search_for("Invoice")
            }
        assert session._searchable_pages() == {0}
        session.save(tmp_path / "moved.pdf", cancel)


@pytest.mark.parametrize(("first", "last"), [(-1, 0), (1, 0), (0, 3), (0, 1.5), (False, 1)])
def test_bounds(session, first, last):
    with pytest.raises(ValueError, match="range"):
        session.edit("ocr_range", first, Event(), ignore, last=last, language="eng")
    assert not session.state()["dirty"]


def test_preflight_stops_before_recognizing_unsupported_geometry(tmp_path, monkeypatch):
    path = mixed_pdf(tmp_path / "mixed.pdf")
    source = tmp_path / "custom.pdf"
    with pdf.open(path) as document:
        document.xref_set_key(document[3].xref, "UserUnit", "2")
        document.save(source)
    monkeypatch.setattr(overlay, "recognize", lambda *a, **kw: pytest.fail("ran before preflight"))
    with closing(Session(source)) as session:
        with pytest.raises(OcrError, match="Page 4.*custom page units"):
            session.edit("ocr_range", 1, Event(), ignore, last=3, language="eng")
        assert not session.state()["dirty"]


def test_invalid_recovery_page_list():
    records = [
        {
            "kind": "ocr_range",
            "page": 0,
            "last": 5,
            "layers": [dict(page=2, words=[{}]), dict(page=2, words=[{}])],
        }
    ]
    with pytest.raises(ValueError, match="Invalid OCR"):
        _ops(records, decode=True)
