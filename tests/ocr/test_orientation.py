"""Check clockwise suggestions independently of the application's PDF renderer."""

import json
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
import reportlab
from PIL import ImageFont

from core.engine import Session
from core.ocr import OcrCancelled, OcrError, Word, orientation

from .targets import SAMPLES
from .test_overlay import scan_pdf


def _scan(lines, angle=0):
    font = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
    with patch.object(ImageFont, "truetype", return_value=ImageFont.truetype(str(font), 72)):
        return scan_pdf(lines, angle=angle, margin=5)[0]


def _pixels(source, correction):
    with pdfium.PdfDocument(source) as doc:
        # At 180 dpi all four orientations have integral raster dimensions.
        page = doc[0]
        bitmap = page.render(scale=2.5, rotation=correction)
        raster = bitmap.to_pil()
        return raster.size, raster.tobytes()


def _inspect(session, language="eng"):
    before = session.doc.tobytes(no_new_id=True)
    state = session.state()
    revision = session.revision
    native_dirty = session.doc.is_dirty
    progress = []
    data, pixmap = orientation.inspect(
        session, 0, language, Event(), lambda *args: progress.append(args)
    )
    assert progress == [(i, 4) for i in range(5)]
    assert session.state() == state and session.revision == revision
    assert session.doc.is_dirty == native_dirty
    assert session.doc.tobytes(no_new_id=True) == before
    assert data["width"] == pixmap.width and data["height"] == pixmap.height
    assert pixmap.width * pixmap.height <= 2_000_000
    assert max(pixmap.width, pixmap.height) <= 2800
    assert pixmap.n == 3 and pixmap.alpha == 0 and pixmap.stride == 3 * pixmap.width
    assert set(data) <= {"state", "clockwise", "reason", "evidence", "width", "height"}
    for item in data["evidence"]:
        assert set(item) == {"clockwise", "lines", "words", "letters", "median"}
        assert all(v is None or type(v) in (int, float) for v in item.values())
    json.dumps(data, allow_nan=False)
    return data, pixmap


@pytest.mark.parametrize(
    "language,ink_ccw,visible_cw",
    [("eng", 90, 0), ("spa", 270, 90), ("deu", 0, 180), ("fra", 180, 270)],
)
def test_real_ocr_matches_upright_reference(tmp_path, language, ink_ccw, visible_cw):
    upright = _scan(SAMPLES[language], ink_ccw)
    path = tmp_path / "scan.pdf"
    with pdf.open(stream=upright, filetype="pdf") as doc:
        doc[0].set_rotation((ink_ccw + visible_cw) % 360)
        doc.save(path)
    source = path.read_bytes()
    with closing(Session(path)) as session:
        data, pixmap = _inspect(session, language)
        assert data["state"] == ("review" if visible_cw else "upright")
        assert data["clockwise"] == -visible_cw % 360
        assert [entry["clockwise"] for entry in data["evidence"]] == [0, 90, 180, 270]
        gray = session.doc[0].get_pixmap(dpi=180, colorspace=pdf.csGRAY, annots=False)
        for channel in range(3):
            assert pixmap.samples[channel::3] == gray.samples
    assert path.read_bytes() == source
    assert _pixels(source, data["clockwise"]) == _pixels(upright, 0)


def test_orientation_tracks_unsaved_rotation_and_keeps_undo(tmp_path):
    path = tmp_path / "rotated.pdf"
    source = _scan(SAMPLES["eng"])
    path.write_bytes(source)
    with closing(Session(path)) as session:
        session.edit("rotate", 0, Event(), lambda *_: None, angle=90)
        data, _ = _inspect(session)
        assert data["clockwise"] == 270 and len(session.past) == 1
        session.edit("undo", 0, Event(), lambda *_: None)
        assert session.doc[0].rotation == 0 and not session.state()["dirty"]
    assert path.read_bytes() == source


def test_sparse_scan_withholds_turn(tmp_path):
    path = tmp_path / "sparse.pdf"
    path.write_bytes(_scan(("Invoice 7821",)))
    with closing(Session(path)) as session:
        data, _ = _inspect(session)
        assert data["state"] == "uncertain" and data["reason"] == "weak"
        assert data["clockwise"] is None


@pytest.mark.parametrize(
    "dimensions,shade,state,reason",
    [((565.66, 565.66), 1, "blank", "white"), ((6480, 144), 0.6, "uncertain", "contrast")],
)
def test_bounded_preview_excludes_annotation_ink(tmp_path, dimensions, shade, state, reason):
    path = tmp_path / "sheet.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=dimensions[0], height=dimensions[1])
        page.draw_rect(page.rect, fill=(shade,), color=None)
        mark = page.add_rect_annot(pdf.Rect(20, 20, 100, 100))
        mark.set_colors(fill=(1, 0, 0))
        mark.update()
        page.set_rotation(90)
        doc.save(path)
    with closing(Session(path)) as session, patch.object(orientation, "recognize") as engine:
        data, pixmap = _inspect(session)
        assert data["state"] == state and data["reason"] == reason
        assert data["clockwise"] is None and data["evidence"] == []
        assert len(set(pixmap.samples)) == 1
        engine.assert_not_called()


@pytest.fixture
def ink(tmp_path):
    path = tmp_path / "ink.pdf"
    with pdf.open() as doc:
        doc.new_page(width=100, height=140).draw_rect((20, 15, 90, 120))
        doc.save(path)
    with closing(Session(path)) as session:
        yield session


def test_confident_vertical_text_and_conflicting_headings(ink, monkeypatch):
    horizontal, vertical = [], []
    for line in range(2):
        for n in range(3):
            token = (1, 1, line)
            horizontal.append(Word("Private", n * 60, line * 20, 48, 12, 96, token))
            vertical.append(Word("Private", line * 20, n * 60, 12, 48, 96, token))
    passes = iter([horizontal, vertical, [], [], horizontal, vertical, horizontal, []])
    monkeypatch.setattr(orientation, "recognize", lambda *a, **k: next(passes))
    data, _ = _inspect(ink)
    assert data["state"] == "upright" and data["evidence"][1]["letters"] == 0
    data, _ = _inspect(ink)
    assert data["reason"] == "conflict" and data["clockwise"] is None


@pytest.mark.parametrize("stop", [0, 2, 4])
def test_cancellation_never_returns_partial_evidence(ink, stop):
    cancel = Event()

    def progress(done, total):
        assert total == 4
        if done == stop:
            cancel.set()

    with patch.object(orientation, "recognize", return_value=[]) as engine:
        with pytest.raises(OcrCancelled):
            orientation.inspect(ink, 0, "eng", cancel, progress)
        assert engine.call_count == stop
    assert not ink.past and not ink.doc.is_dirty


def test_passes_share_one_timeout(ink, monkeypatch):
    clock = [0]
    budgets = []

    def run(*args, timeout, **kwargs):
        budgets.append(timeout)
        clock[0] += 7
        return []

    monkeypatch.setattr(orientation, "monotonic", lambda: clock[0])
    monkeypatch.setattr(orientation, "recognize", run)
    with pytest.raises(OcrError, match="timed out"):
        _inspect(ink)
    assert budgets == [20, 13, 6]
    assert not ink.doc.is_dirty


def test_hidden_text_refused_before_ocr_on_rotated_sheet(tmp_path):
    path = tmp_path / "searchable.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 55), "Existing OCR", render_mode=3)
        page.set_rotation(90)
        doc.save(path)
    with closing(Session(path)) as session, patch.object(orientation, "recognize") as engine:
        with pytest.raises(OcrError, match="already has text"):
            _inspect(session)
        assert session.doc[0].rotation == 90 and not session.doc.is_dirty
        engine.assert_not_called()
