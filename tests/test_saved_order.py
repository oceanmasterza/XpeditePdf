"""Verify the object at each page position before publishing a structural edit."""

from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import engine, page_order, snapshot, storage
from tests.test_append import edit


def arrange(session, source, kind):
    params = {
        "reverse": {"first": 0, "last": 2},
        "move": {"target": 1},
        "duplicate": {},
        "delete": {},
        "append": {"path": str(source)},
    }
    edit(session, kind, **params[kind])


@pytest.mark.parametrize("large", [False, True])
@pytest.mark.parametrize("kind", ["reverse", "move", "duplicate", "delete", "append"])
def test_wrong_order_in_stage_keeps_journal_and_refuses_publication(
    tmp_path, session, source, monkeypatch, kind, large
):
    original = source.read_bytes()
    if large:
        if not storage._protected_staging(tmp_path):
            pytest.skip("Large-file inspection requires protected staging")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    arrange(session, source, kind)
    out = tmp_path / f"{kind}.pdf"
    before = session.state()
    (journal,) = tmp_path.rglob("*.dpapi")
    checkpoint = journal.read_bytes()
    actual_write = snapshot.write

    def wrong_order(document, target, cancel):
        # The compromised copy is disposable. The reviewed revision must
        # still contain the original ordering during and after rejection.
        with pdf.open(stream=document.tobytes(garbage=1), filetype="pdf") as other:
            other.move_page(0, -1)
            assert len(document) == len(other)
            assert all(a.rotation == b.rotation == 0 for a, b in zip(document, other))
            assert document.page_xref(0) != other.page_xref(0)
            actual_write(other, target, cancel)

    with monkeypatch.context() as patch:
        patch.setattr(snapshot, "write", wrong_order)
        with pytest.raises(ValueError, match="page order"):
            session.save(out, Event())
    assert session.state() == before and journal.read_bytes() == checkpoint
    assert not out.exists() and not list(tmp_path.rglob(".pdf-work-*"))
    refs = [session.doc.page_xref(i) for i in range(len(session.doc))]
    session.save(out, Event())
    assert [p.indirect_reference.idnum for p in PdfReader(out, strict=True).pages] == refs
    assert not journal.exists() and source.read_bytes() == original


@pytest.mark.parametrize("large", [False, True], ids=["native", "pypdf"])
@pytest.mark.parametrize("when", ["reviewed", "staged"])
def test_cancel_order_check_preserves_recovery(tmp_path, session, source, monkeypatch, when, large):
    if large:
        if not storage._protected_staging(tmp_path):
            pytest.skip("Large-file inspection requires protected staging")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    original = source.read_bytes()
    arrange(session, source, "reverse")
    out = tmp_path / "cancelled.pdf"
    before = session.state()
    (journal,) = tmp_path.rglob("*.dpapi")
    checkpoint = journal.read_bytes()
    key = "_large" if large and when == "staged" else "_native"
    records = getattr(page_order, key)
    cancel = Event()

    def interrupt(doc, stop):
        for record in records(doc, stop):
            yield record
            if (doc is session.doc) == (when == "reviewed"):
                stop.set()

    with monkeypatch.context() as patch:
        patch.setattr(page_order, key, interrupt)
        with pytest.raises(InterruptedError, match="Cancelled"):
            session.save(out, cancel)
    assert cancel.is_set() and session.state() == before and journal.read_bytes() == checkpoint
    assert not out.exists() and not list(tmp_path.rglob(".pdf-work-*"))
    refs = [session.doc.page_xref(i) for i in range(len(session.doc))]
    session.save(out, Event())
    assert [p.indirect_reference.idnum for p in PdfReader(out, strict=True).pages] == refs
    assert not journal.exists() and source.read_bytes() == original
