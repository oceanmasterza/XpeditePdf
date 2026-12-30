"""Page navigation shares review visibility without fetching comment contents."""

import os
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core import mark_review, page_source
from core.engine import Session
from tests.test_page_source import STOP, Script
from tests.test_page_source import linked_manual as linked_manual
from tests.test_page_source import manual as manual
from tests.test_page_source import opened as opened
from tests.test_password_worker import specimen, submit


def seek(index, direction=1):
    return dict(action="find_marks", index=index, direction=direction)


def test_skip_current_hidden_replies_layers_and_off_sheet_ink(tmp_path, monkeypatch):
    path = tmp_path / "Notes.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        first = page.add_text_annot((20, 60), "Start").xref
        page = doc.new_page()
        for i, flags in enumerate((1, 2, 32)):
            page.add_text_annot((20, 50 + i * 30), "Hidden").set_flags(flags)
        page.add_text_annot((900, 900), "Outside")
        page.add_rect_annot((30, 200, 50, 250))
        reply = page.add_text_annot((70, 150), "Reply")
        doc.xref_set_key(reply.xref, "IRT", f"{first} 0 R")
        layer = doc.add_ocg("Optional")
        conditional = page.add_text_annot((20, 160), "Layer")
        doc.xref_set_key(conditional.xref, "OC", f"{layer} 0 R")
        for x in (36, 43):
            page = doc.new_page(width=200, height=250)
            page.add_ink_annot([[[x, 100], [x, 116]]])
            page.set_cropbox(pdf.Rect(40, 50, 180, 210))
            page.set_rotation(270)
        doc.new_page()
        page = doc.new_page()
        page.add_highlight_annot(pdf.Rect(30, 75, 110, 105))
        doc.save(path)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        assert [i for i in range(6) if session.marks(i, Event())["marks"]] == [0, 3, 5]

    def unexpected(*args):
        pytest.fail("Navigation attempted to read comment contents or project edit history")

    monkeypatch.setattr(mark_review, "project", unexpected)
    monkeypatch.setattr(pdf.Annot, "info", property(unexpected))
    monkeypatch.setattr(pdf.mupdf, "pdf_annot_contents", unexpected)
    job = Script(path, seek(0), seek(3), seek(5), seek(5, -1), seek(3, -1), seek(0, -1), STOP)
    assert job.run()[1:] == [
        dict(data={"index": index}, pixels=False) for index in (3, 5, None, 3, 0, None)
    ]
    assert path.read_bytes() == original


def test_dense_native_walk_stops_at_first_visible_note_and_checks_cancellation(
    tmp_path, monkeypatch
):
    path = tmp_path / "Dense.pdf"
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page()
        refs = []
        for i in range(2048):
            xref = doc.get_new_xref()
            flags = 0 if i in (1000, 2000) else pdf.PDF_ANNOT_IS_HIDDEN
            doc.update_object(
                xref,
                f"<</Type/Annot/Subtype/Text/Rect[10 10 32 32]/F {flags}"
                f"/NM(id-{i})/Contents(Note {i})>>",
            )
            refs.append(f"{xref} 0 R")
        doc.xref_set_key(page.xref, "Annots", "[" + " ".join(refs) + "]")
        doc.save(path)

    def unexpected(*args):
        pytest.fail("An unedited page should not need an xref list or a second lookup")

    cancel = Event()
    steps = 0
    advance = pdf.mupdf.PdfAnnot.pdf_next_annot

    def walk(annotation):
        nonlocal steps
        steps += 1
        if steps == 200:
            cancel.set()
        return advance(annotation)

    monkeypatch.setattr(pdf.Page, "annot_xrefs", unexpected)
    monkeypatch.setattr(pdf.Page, "load_annot", unexpected)
    monkeypatch.setattr(pdf.mupdf.PdfAnnot, "pdf_next_annot", walk)
    with closing(Session(path)) as session:
        with pytest.raises(InterruptedError):
            mark_review.find_marks(session, 0, 1, cancel, lambda *_: None)
        assert steps == 200
        cancel.clear()
        assert mark_review.find_marks(session, 0, 1, cancel, lambda *_: None) == {"index": 1}
        assert steps == 200 + 1000
        marks = session.marks(1, cancel)["marks"]
        assert [mark["comment"] for mark in marks] == ["Note 1000", "Note 2000"]
        assert all(mark["identifier"] is None for mark in marks)
        assert steps == 200 + 1000 + 2048


def test_navigation_follows_pending_edit_and_undo(source):
    job = Script(
        source,
        seek(0),
        dict(action="edit", kind="note", index=1, point=[55, 65], comment="Draft"),
        seek(0),
        dict(action="edit", kind="undo", index=1),
        seek(0),
        STOP,
    )
    assert [r["data"] for r in job.run()[1::2]] == [
        {"index": None},
        {"index": 1},
        {"index": None},
    ]


@pytest.mark.parametrize(
    "index,direction", [(True, 1), (-1, 1), (3, -1), (0, True), (0, 0), (0, 1.0)]
)
def test_reject_bad_request(session, index, direction):
    with pytest.raises(ValueError):
        mark_review.find_marks(session, index, direction, Event(), pytest.fail)


def test_copy_and_password_restrictions(tmp_path):
    path = tmp_path / "Restricted.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.new_page().add_text_annot((36, 36), "Private")
        doc.save(path, encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="author", permissions=0)
    assert "restricts copying" in Script(path, seek(0), STOP).run()[-1]["error"]
    path, value, _ = specimen(tmp_path, "owner")
    assert "reading only" in Script(path, submit(value), seek(0), STOP).run()[-1]["error"]


@pytest.mark.parametrize("at", [0, 1, 2])
def test_cancellation_suppresses_result_even_after_last_page(session, monkeypatch, at):
    clock = iter(range(10))
    monkeypatch.setattr(mark_review, "monotonic", lambda: next(clock))
    cancel = Event()
    seen = []

    def progress(done, total):
        assert total == 2
        seen.append(done)
        if done == at:
            cancel.set()

    with pytest.raises(InterruptedError):
        mark_review.find_marks(session, 0, 1, cancel, progress)
    assert seen == list(range(at + 1))


def test_source_rechecked_after_progress(session, monkeypatch):
    def changed():
        raise RuntimeError("Source changed")

    def progress(done, total):
        if done == total:
            monkeypatch.setattr(session, "unchanged", changed)

    with pytest.raises(RuntimeError, match="Source changed"):
        mark_review.find_marks(session, 0, 1, Event(), progress)


@pytest.mark.skipif(os.name != "nt", reason="Windows file cursor")
def test_buffered_search_borrows_one_source_and_throttles_progress(
    linked_manual, opened, monkeypatch
):
    checks = []
    original = page_source.PageSource.check

    def check(self, *, progress=False):
        if progress:
            checks.append(self)
        original(self, progress=progress)

    monkeypatch.setattr(page_source.PageSource, "check", check)
    monkeypatch.setattr(mark_review, "monotonic", lambda: 0.0)
    job = Script(linked_manual, seek(0), seek(24999, -1), seek(9999), STOP)
    assert [r["data"] for r in job.run()[1:]] == [
        {"index": 9999},
        {"index": 9999},
        {"index": None},
    ]
    (view,) = opened
    assert checks == [view] * 6 and view.document.is_closed
    assert job.ack.value == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows file cursor")
def test_cursor_failure_suppresses_result(linked_manual, opened, monkeypatch):
    original = page_source.PageSource.check

    def fail(self, *, progress=False):
        if progress:
            raise page_source.SourceError("Read failed")
        original(self)

    monkeypatch.setattr(page_source.PageSource, "check", fail)
    job = Script(linked_manual, seek(0), STOP)
    assert job.run()[1:] == [dict(source_failed=True)]
    assert opened[0].document.is_closed and not job.ack.value
