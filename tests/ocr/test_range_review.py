"""Adversarial range checks against generated documents and independent readers."""

import hashlib
import io
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session
from core.ocr import OcrCancelled, OcrError, overlay
from core.recovery import RecoveryError

from .targets import SAMPLES, scan
from .test_overlay import scan_pdf

ALTERNATE = ("Invoice number 1234", "The final amount is 850 dollars")


def edit(session, kind, page, **opts):
    return session.edit(kind, page, Event(), lambda *_: None, **opts)


def batch(session, first=0, last=1):
    return edit(session, "ocr_range", first, last=last, language="eng")


def pair(tmp_path, *, modify=None):
    path = tmp_path / "control.pdf"
    with pdf.open() as merged:
        for lines, angle, margin in [(SAMPLES["eng"], 90, 18), (ALTERNATE, 270, 12)]:
            data, _ = scan_pdf(lines, angle, margin)
            with pdf.open(stream=data, filetype="pdf") as page:
                merged.insert_pdf(page)
        if modify:
            modify(merged)
        merged.save(path)
    return path


def audit(path):
    """Compare visible pages and normalized extraction independently of MuPDF."""
    pages = []
    with pdfium.PdfDocument(path) as document:
        for page in document:
            image = page.render(scale=2, draw_annots=True)
            text = page.get_textpage().get_text_range()
            pages.append((hashlib.sha256(image.buffer).digest(), " ".join(text.split())))
    return pages


def test_range_tracks_reordered_cropped_pages_and_preserves_boundaries(tmp_path, monkeypatch):
    path = pair(tmp_path)
    before = path.read_bytes()
    original = audit(path)
    out = tmp_path / "changed.pdf"
    with closing(Session(path)) as session:
        edit(session, "move", 1, target=0)
        edit(session, "duplicate", 0)
        edit(session, "duplicate", 2)
        state = batch(session, 1, 2)
        report = state["ocr_report"]
        assert report["recognized"] == [2, 3]
        assert not report["existing"] and not report["blank"]
        assert len(report["scores"]) == 2 and all(0 <= s <= 100 for s in report["scores"])
        assert not session.doc[0].get_text() and not session.doc[3].get_text()
        assert session.doc[1].search_for("Invoice number 1234")
        assert session.doc[2].search_for("Invoice number 7821")
        edit(session, "delete", 0)
        monkeypatch.setattr(overlay, "recognize", lambda *_a, **_kw: pytest.fail("repeat OCR"))
        edit(session, "undo", 0)
        edit(session, "undo", 0)
        assert len(session.doc) == 4 and not any(p.get_text() for p in session.doc)
        edit(session, "redo", 0)
        edit(session, "redo", 0)
        session.save(out, Event())
    assert path.read_bytes() == before
    assert audit(out) == [
        (original[1][0], " ".join(ALTERNATE)),
        (original[0][0], " ".join(SAMPLES["eng"])),
        original[0],
    ]
    assert [p.rotation for p in PdfReader(out, strict=True).pages] == [270, 90, 90]


def test_nonwhite_page_with_no_recognized_words_is_not_blank(tmp_path, monkeypatch):
    path = pair(tmp_path)
    delegate = overlay.recognize
    calls = []

    def missed_scan(*args, **kwargs):
        calls.append(True)
        return delegate(*args, **kwargs) if len(calls) == 1 else []

    monkeypatch.setattr(overlay, "recognize", missed_scan)
    with closing(Session(path)) as session:
        before = session.state()
        with pytest.raises((ValueError, OcrError)):
            batch(session)
        assert len(calls) == 2
        assert session.state() == before and not any(page.get_text() for page in session.doc)
    assert not list(tmp_path.rglob("*.dpapi"))


def test_bad_geometry_does_not_discard_prior_work_or_redo(tmp_path):
    def displaced(doc):
        doc.xref_set_key(doc[1].xref, "UserUnit", "2")

    path = pair(tmp_path, modify=displaced)
    before = path.read_bytes()
    with closing(Session(path)) as session:
        edit(session, "duplicate", 0)
        edit(session, "delete", 1)
        edit(session, "undo", 1)
        prior = session.state()
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        with pytest.raises((ValueError, OcrError), match=r"(?i)unit|geometry"):
            batch(session, 1, 2)
        assert journal.read_bytes() == checkpoint
        assert session.state() == prior and not any(p.get_text() for p in session.doc)
        edit(session, "redo", 1)
        assert len(session.doc) == 2
    assert path.read_bytes() == before


def test_late_overlay_failure_rolls_back_and_leaves_prior_checkpoint(tmp_path, monkeypatch):
    path = pair(tmp_path)
    apply = overlay.apply
    calls = []

    def fail_second(page, words):
        apply(page, words)
        calls.append(page.number)
        if len(calls) == 2:
            raise OcrError("Cannot verify second layer")

    with closing(Session(path)) as session:
        edit(session, "duplicate", 1)
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        before = session.state()
        monkeypatch.setattr(overlay, "apply", fail_second)
        with pytest.raises((ValueError, OcrError)):
            batch(session)
        assert calls == [0, 1]
        assert journal.read_bytes() == checkpoint
        assert session.state() == before
        assert not any(p.get_text() for p in session.doc)


def test_checkpoint_failure_rejects_entire_prepared_batch(tmp_path, monkeypatch):
    path = pair(tmp_path)
    with closing(Session(path)) as session:
        before = session.state()

        def fail(*args, **kwargs):
            raise RecoveryError("No space")

        monkeypatch.setattr(session.journal, "write", fail)
        with pytest.raises(RecoveryError, match="No space"):
            batch(session)
        assert session.state() == before and not any(p.get_text() for p in session.doc)


def test_cancel_between_overlay_commits_stops_replay(tmp_path, monkeypatch):
    path = pair(tmp_path)
    cancel = Event()
    apply = overlay.apply
    seen = []

    def stop(page, words):
        apply(page, words)
        seen.append(page.number)
        cancel.set()

    with closing(Session(path)) as session:
        before = session.state()
        monkeypatch.setattr(overlay, "apply", stop)
        with pytest.raises((InterruptedError, OcrCancelled)):
            session.edit("ocr_range", 0, cancel, lambda *_: None, last=1, language="eng")
        assert seen == [0]
        assert session.state() == before and not any(p.get_text() for p in session.doc)


def test_shared_scan_replacement_cannot_leave_old_invisible_text(tmp_path):
    path = tmp_path / "shared.pdf"
    data = scan(SAMPLES["eng"])[0]
    sheet = ImageReader(io.BytesIO(data))
    canvas = Canvas(str(path), pagesize=(408, 115.2), invariant=True)
    for _ in range(2):
        canvas.drawImage(sheet, 0, 0, 408, 115.2)
        canvas.showPage()
    canvas.save()
    replacement = tmp_path / "new.png"
    replacement.write_bytes(scan(ALTERNATE)[0])
    # The edited page has no text. Its shared image is also on another OCR page.
    with closing(Session(path)) as session:
        batch(session, 1, 1)
        assert session.doc[1].search_for("7821") and not session.doc[0].get_text()
        xref = session.doc[0].get_images()[0][0]
        assert xref == session.doc[1].get_images()[0][0]
        before = session.state()
        with pytest.raises(ValueError, match=r"(?i)invisible|OCR|hidden"):
            edit(session, "image", 0, xref=xref, path=str(replacement))
        assert session.state() == before
        edit(session, "undo", 1)
        edit(session, "image", 0, xref=xref, path=str(replacement))
        assert not session.state()["redo"]
        output = tmp_path / "safe.pdf"
        session.save(output, Event())
    assert not any(text for _, text in audit(output))


def test_shared_page_object_cannot_change_outside_the_selected_range(tmp_path):
    path = pair(tmp_path, modify=lambda doc: doc.copy_page(0))
    with closing(Session(path)) as session:
        assert session.doc[0].xref == session.doc[2].xref
        initial = session.state()
        try:
            batch(session, 0, 0)
        except (OcrError, ValueError):
            assert session.state() == initial
            assert not session.doc[0].get_text()
        else:
            # A future implementation may safely detach repeated page references.
            assert session.doc[0].search_for("Invoice number 7821")
        assert not session.doc[2].get_text()


def test_zero_opacity_existing_text_must_not_go_stale(tmp_path):
    path = tmp_path / "invisible.pdf"
    scan_data, _ = scan_pdf(SAMPLES["eng"])
    with pdf.open(stream=scan_data, filetype="pdf") as document:
        document[0].insert_text((20, 32), "Invoice number 7821", fill_opacity=0)
        document.save(path)
    replacement = tmp_path / "new.png"
    replacement.write_bytes(scan(ALTERNATE)[0])
    with closing(Session(path)) as session:
        assert batch(session, 0, 0)["ocr_report"]["existing"] == [1]
        xref = session.doc[0].get_images()[0][0]
        with pytest.raises(ValueError, match=r"(?i)invisible|OCR|hidden"):
            edit(session, "image", 0, xref=xref, path=str(replacement))
        assert not session.state()["dirty"]


def test_four_scans_with_shared_reportlab_font_resources(tmp_path):
    path = tmp_path / "ordinary-four-pages.pdf"
    canvas = Canvas(str(path), pagesize=(408, 115.2), invariant=True)
    image = ImageReader(io.BytesIO(scan(SAMPLES["eng"])[0]))
    for _ in range(4):
        canvas.drawImage(image, 0, 0, 408, 115.2)
        canvas.showPage()
    canvas.save()
    initial = audit(path)
    output = tmp_path / "indexed-four-pages.pdf"
    with closing(Session(path)) as session:
        assert (
            len({session.doc.xref_get_key(page.xref, "Resources/Font") for page in session.doc})
            == 1
        )
        assert batch(session, 0, 3)["ocr_report"]["recognized"] == [1, 2, 3, 4]
        session.save(output, Event())
    assert audit(output) == [(digest, " ".join(SAMPLES["eng"])) for digest, _ in initial]


def test_replacing_image_would_reveal_covered_searchable_data(tmp_path):
    path = tmp_path / "covered.pdf"
    raw, _ = scan_pdf(SAMPLES["eng"])
    with pdf.open(stream=raw, filetype="pdf") as document:
        document[0].insert_text((28, 35), "Invoice number 7821", overlay=False)
        document.save(path)
    original = tmp_path / "reference.pdf"
    original.write_bytes(raw)
    [(old_pixels, old_text)] = audit(path)
    assert old_pixels == audit(original)[0][0] and "7821" in old_text
    replacement = tmp_path / "replacement.png"
    replacement.write_bytes(scan(ALTERNATE)[0])
    with closing(Session(path)) as session:
        xref = session.doc[0].get_images()[0][0]
        with pytest.raises(ValueError):
            edit(session, "image", 0, xref=xref, path=str(replacement))
        assert not session.state()["dirty"]


def test_exact_white_detection_reads_last_short_chunk():
    pixmap = pdf.Pixmap(pdf.csGRAY, pdf.IRect(0, 0, 600, 600), False)
    pixmap.clear_with(255)
    assert overlay._is_white(pixmap, Event())
    pixmap.set_pixel(599, 599, (254,))
    assert not overlay._is_white(pixmap, Event())
