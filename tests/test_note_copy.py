"""A note's incoming links can live outside the requested PDF page range."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import page_copy
from core.engine import Session
from core.export import execute
from core.split import split


def register(path, link, other):
    with pdf.open() as doc:
        for i in range(5):
            doc.new_page(width=300, height=180).insert_text((25, 36), f"Survey {i}")
        for index, value in ((1, "Follow up"), (2, "Independent")):
            page = doc[index]
            note = page.add_text_annot((45, 80), value)
            note.delete_responses()
            # Identifiers need only be unique within each page.
            doc.xref_set_key(note.xref, "NM", "(common-name)")
            if index == 1:
                linked = note.xref
        page = doc[other]
        # Neither the page nor the original note points to this response.
        response = doc.get_new_xref()
        kind = "Popup" if link == "Parent" else "Square"
        doc.update_object(
            response,
            f"<</Type/Annot/Subtype/{kind}/Rect[35 20 180 50]/P {page.xref} 0 R"
            f"/{link} {linked} 0 R/Contents(Review)>>",
        )
        array = doc.get_new_xref()
        doc.update_object(array, f"[{response} 0 R]")
        doc.xref_set_key(page.xref, "Annots", f"{array} 0 R")
        doc.save(path, garbage=1)
    return path.read_bytes()


def export(session, destination, first, last, cancel=None):
    return execute(
        "export",
        session,
        cancel or Event(),
        lambda *_: None,
        path=str(destination),
        fmt="pdf",
        first=first,
        last=last,
    )


@pytest.mark.parametrize("link", ["Parent", "IRT"])
@pytest.mark.parametrize("other", [0, 3])
def test_cross_page_response_prevents_detached_copies(tmp_path, link, other):
    source, output = tmp_path / "Survey.pdf", tmp_path / "Range.pdf"
    original = register(source, link, other)
    with closing(Session(source)) as session:
        before = session.edit("rotate", 4, Event(), None, angle=90)
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        reason = f"note linked to a reply or popup on page {other + 1}"
        with pytest.raises(ValueError, match=reason):
            session.edit("duplicate", 1, Event(), None)
        assert session.state() == before
        with pytest.raises(ValueError, match=reason):
            export(session, output, 1, 3)
        assert not output.exists() and not list(tmp_path.glob(".pdf-work-*"))
        assert session.state() == before and journal.read_bytes() == checkpoint
    assert source.read_bytes() == original


@pytest.mark.parametrize("link", ["Parent", "IRT"])
def test_unrelated_thread_and_equal_names_do_not_prevent_copy(tmp_path, link):
    source, output = tmp_path / "Survey.pdf", tmp_path / "Independent.pdf"
    saved = tmp_path / "Together.pdf"
    original = register(source, link, 0)
    with closing(Session(source)) as session:
        session.edit("duplicate", 2, Event(), None)
        export(session, output, 2, 4)
        session.save(saved, Event())
    with closing(PdfReader(output, strict=True)) as reader:
        assert len(reader.pages) == 2
        refs = [page["/Annots"][0] for page in reader.pages]
        assert refs[0] != refs[1]
        for page, ref in zip(reader.pages, refs, strict=True):
            note = ref.get_object()
            assert note["/Contents"] == "Independent" and note["/NM"] == "common-name"
            assert note.raw_get("/P") == page.indirect_reference
    with closing(PdfReader(saved, strict=True)) as reader:
        response = reader.pages[0]["/Annots"][0].get_object()
        assert response.raw_get("/" + link) == reader.pages[1]["/Annots"][0]
    assert source.read_bytes() == original


@pytest.mark.parametrize("link", ["Parent", "IRT"])
def test_complete_batch_refuses_a_late_response(tmp_path, source, link):
    linked = tmp_path / "Survey.pdf"
    original = register(linked, link, 3)
    copies, parts = tmp_path / "Copy.pdf", tmp_path / "Parts"
    with closing(Session(linked)) as session:
        with pytest.raises(ValueError, match="annotation"):
            export(session, copies, 0, 5)
        with pytest.raises(ValueError, match="annotation"):
            split(session, parts, 1, Event(), lambda *_: None)
    with closing(Session(source)) as session:
        state = session.state()
        with pytest.raises(ValueError, match="annotation"):
            session.edit("append", 0, Event(), None, path=str(linked))
        assert session.state() == state
    assert not copies.exists() and not parts.exists() and not list(tmp_path.glob(".pdf-work-*"))
    assert linked.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))


def test_only_selected_notes_need_an_outside_walk(tmp_path, monkeypatch):
    source = tmp_path / "Survey.pdf"
    original = register(source, "IRT", 3)
    walks = []
    visit = page_copy._listed

    def watch(native, first, last, cancel):
        walks.append((first, last))
        if first == 0:
            cancel.set()
        yield from visit(native, first, last, cancel)

    monkeypatch.setattr(page_copy, "_listed", watch)
    with closing(Session(source)) as session:
        export(session, tmp_path / "Plain.pdf", 4, 5)
        assert walks == [(4, 5)]
        before = session.state()
        target = tmp_path / "Cancelled.pdf"
        with pytest.raises(InterruptedError):
            export(session, target, 2, 3)
        assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))
        assert session.state() == before and not session.doc.is_dirty
    assert source.read_bytes() == original
