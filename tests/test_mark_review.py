"""Ownership of PDF comments follows the creating edit and its live page."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core import engine
from core.engine import Session
from tests.test_shared_markup import visual
from tests.test_text_marks import COMMENT, WORDS, report, verify

FOREIGN = "mark-" + "a" * 32


def marks(session, index):
    result = session.marks(index, Event())
    for item in result["marks"]:
        assert isinstance(item["comment"], str)
        assert item["identifier"] is None or isinstance(item["identifier"], str)
    return result["marks"]


def change(session, kind, page, **opts):
    return session.edit(kind, page, Event(), lambda *_: None, **opts)


def add(session, page, comment, word="RAIL"):
    previous = {item["identifier"] for item in marks(session, page)}
    box = next(w[:4] for w in session.render(page, 1)[0]["words"] if w[4] == word)
    change(session, "markup", page, mark="underline", rects=[box], comment=comment)
    (item,) = [m for m in marks(session, page) if m["identifier"] not in previous | {None}]
    assert item["kind"] == "Underline" and item["comment"] == comment
    return item["identifier"]


def reject(session, page, identifier):
    state, before = session.state(), marks(session, page)
    with pytest.raises(ValueError):
        change(session, "comment", page, identifier=identifier, comment="Wrong target")
    with pytest.raises(ValueError):
        change(session, "remove_mark", page, identifier=identifier)
    assert session.state() == state and marks(session, page) == before


def one(session, index, identifier, comment):
    (item,) = marks(session, index)
    assert item["kind"] == "Underline"
    assert item["identifier"] == identifier and item["comment"] == comment


def test_foreign_marks_and_legacy_highlight_remain_read_only(tmp_path):
    source = tmp_path / "Existing annotations.pdf"
    comments = {
        "Highlight": "Foreign highlight",
        "Underline": COMMENT,
        "StrikeOut": "Remove station",
        "Squiggly": "Check dates",
        "Text": "Import <b>as plain text</b>",
    }
    with pdf.open() as doc:
        page = doc.new_page(width=320, height=320)
        for i, kind in enumerate(comments):
            origin = 40, 40 + i * 40
            page.insert_text(origin, kind, fontsize=15)
            if kind == "Text":
                annotation = page.add_text_annot((170, 180), comments[kind])
            else:
                create = getattr(page, f"add_{kind.lower()}_annot")
                annotation = create(page.search_for(kind))
            annotation.set_info(content=comments[kind], title="Earlier reviewer")
            annotation.update()
            # Neither a recognised ID shape nor duplicate /NM values imply ownership.
            doc.xref_set_key(annotation.xref, "NM", pdf.get_pdf_str(FOREIGN))
        page.add_rect_annot((215, 230, 280, 245))
        page.set_rotation(270)
        doc.new_page(width=320, height=320)
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        initial = session.state()
        items = marks(session, 0)
        assert len(items) == len(comments)
        assert {m["kind"]: m["comment"] for m in items} == comments
        assert all(m["identifier"] is None for m in items)
        assert not marks(session, 1) and not session.doc.is_dirty
        for identifier in (FOREIGN, None, ""):
            reject(session, 0, identifier)
        assert session.state() == initial
        box = session.render(0, 1)[0]["words"][0][:4]
        change(session, "highlight", 0, rects=[box])
        items = marks(session, 0)
        assert len(items) == len(comments) + 1
        assert all(m["identifier"] is None for m in items)
        assert any(m["kind"] == "Highlight" and m["comment"] == "" for m in items)
    # Windows must release the original immediately after iterating native annotations.
    released = source.rename(tmp_path / "Released.pdf")
    assert released.read_bytes() == original


def test_one_click_highlight_has_an_editable_identity_until_removed(tmp_path):
    source, output = tmp_path / "Districts.pdf", tmp_path / "Notes.pdf"
    report(source, 270)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        box = next(w[:4] for w in session.render(1, 1)[0]["words"] if w[4] == "RAIL")
        change(session, "highlight", 1, rects=[box], mark="highlight")
        (item,) = marks(session, 1)
        identifier = item["identifier"]
        assert identifier and item["kind"] == "Highlight" and item["comment"] == ""
        change(session, "comment", 1, identifier=identifier, comment=COMMENT)
        change(session, "remove_mark", 1, identifier=identifier)
        assert not marks(session, 1)
        reject(session, 1, identifier)
        change(session, "undo", 1)
        (restored,) = marks(session, 1)
        assert restored["identifier"] == identifier and restored["comment"] == COMMENT
        session.save(output, Event())
    verify(source, output, 270, "highlight", WORDS[:1], COMMENT)
    assert source.read_bytes() == original


def test_hidden_off_page_conditional_and_reply_comments_stay_out_of_review(tmp_path):
    source = tmp_path / "Visibility.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=390, height=380)
        layer = doc.add_ocg("Separate layer")
        first = page.add_text_annot((50, 60), "Visible")
        for i, flags in enumerate((1, 2, 32)):
            annotation = page.add_text_annot((50, 100 + 30 * i), f"Hidden {i}")
            annotation.set_flags(flags)
        reply = page.add_text_annot((50, 210), "Reply")
        doc.xref_set_key(reply.xref, "IRT", f"{first.xref} 0 R")
        conditional = page.add_text_annot((50, 250), "Other layer")
        doc.xref_set_key(conditional.xref, "OC", f"{layer} 0 R")
        page.add_text_annot((500, 500), "Beyond crop")
        page.set_rotation(90)
        doc.save(source)
    with closing(Session(source)) as session:
        (visible,) = marks(session, 0)
        assert visible["kind"] == "Text" and visible["comment"] == "Visible"
        assert visible["identifier"] is None
        data, _ = session.render(0, 1)
        assert data["note_bounds"] == [visible["rect"]]
        assert "Visible" not in str(data)
        for invalid in (-1, 1, False):
            with pytest.raises(ValueError):
                session.marks(invalid, Event())


def test_note_bounds_are_limited_to_first_128_annotations(tmp_path):
    path = tmp_path / "Crowded.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        for n in range(129):
            page.add_text_annot((40, 50 + n), f"Note {n}")
        doc.save(path)
    with closing(Session(path)) as session:
        data, _ = session.render(0, 1)
        items = marks(session, 0)
        assert len(items) == 129
        assert data["note_bounds"] == [item["rect"] for item in items[:128]]
        assert "note_bounds" not in session.render(0, 1, thumbnail=True)[0]


@pytest.mark.parametrize("independent", [False, True], ids=["native", "pypdf"])
def test_comment_clear_and_remove_preserve_pixels_and_original(tmp_path, monkeypatch, independent):
    if independent:
        # Exercise the strict file-backed reader normally used on very large files.
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    source = tmp_path / "Original.pdf"
    report(source, 90)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        identifier = add(session, 1, "First")
        appearance = None
        for name, kind, comment in (
            ("Original mark", None, "First"),
            ("Updated", "comment", COMMENT),
            ("Cleared", "comment", ""),
            ("Restored", "undo", COMMENT),
            ("Removed", "remove_mark", None),
            ("Restored again", "undo", COMMENT),
            ("Removed again", "redo", None),
        ):
            if kind == "comment":
                change(session, kind, 1, identifier=identifier, comment=comment)
            elif kind == "remove_mark":
                change(session, kind, 1, identifier=identifier)
            elif kind:
                change(session, kind, 1)
            if comment is None:
                assert not marks(session, 1)
                reject(session, 1, identifier)
            else:
                one(session, 1, identifier, comment)
            output = tmp_path / f"{name}.pdf"
            session.save(output, Event())
            chosen = () if comment is None else WORDS[:1]
            verify(source, output, 90, "underline", chosen, comment)
            if chosen:
                with closing(PdfReader(output, strict=True)) as reader:
                    note = reader.pages[1]["/Annots"][0].get_object()
                    assert note["/NM"] == identifier
                with closing(pdfium.PdfDocument(output)) as pdf_doc, closing(pdf_doc[1]) as page:
                    pixels = visual(page, True).tobytes()
                if appearance is None:
                    appearance = pixels
                assert pixels == appearance
                with closing(Session(output)) as reopened:
                    one(reopened, 1, None, comment)
                    reject(reopened, 1, identifier)
    assert source.read_bytes() == original


def test_identical_marks_reject_stale_ids_control_text_and_cancellation(tmp_path):
    source = tmp_path / "Similar.pdf"
    report(source, 0)
    with closing(Session(source)) as session:
        first, second = add(session, 1, "Check"), add(session, 1, "Check")
        assert first != second
        reject(session, 0, first)
        state = session.state()
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        for value in ("Check", " ", "Comment\x00end", "one\rtwo", None):
            with pytest.raises(ValueError):
                change(session, "comment", 1, identifier=first, comment=value)
        stop = Event()
        stop.set()
        with pytest.raises(InterruptedError):
            session.marks(1, stop)
        for operation, extra in (("comment", {"comment": "Changed"}), ("remove_mark", {})):
            with pytest.raises(InterruptedError):
                session.edit(operation, 1, stop, lambda *_: None, identifier=first, **extra)
        assert session.state() == state and journal.read_bytes() == checkpoint
        change(session, "comment", 1, identifier=second, comment=COMMENT)
        change(session, "remove_mark", 1, identifier=first)
        one(session, 1, second, COMMENT)
        reject(session, 1, first)


@pytest.mark.parametrize("drop", [0, 1])
def test_duplicate_shared_until_one_copy_remains_then_recovery(tmp_path, drop):
    source = tmp_path / "Source.pdf"
    report(source, 90)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        own = add(session, 1, "Check")
        change(session, "move", 1, target=0)
        one(session, 0, own, "Check")
        reject(session, 1, own)
        change(session, "duplicate", 0)
        for index in (0, 1):
            one(session, index, None, "Check")
            reject(session, index, own)
        # A mark created after duplication is not shared.
        local = add(session, 1 - drop, "New", "FIELD")
        change(session, "remove_mark", 1 - drop, identifier=local)
        change(session, "delete", drop)
        one(session, 0, own, "Check")
        change(session, "undo", 0)
        one(session, 0, None, "Check")
        one(session, 1, None, "Check")
        change(session, "redo", 0)
        change(session, "comment", 0, identifier=own, comment=COMMENT)
        change(session, "move", 0, target=1)
    with closing(Session(source)) as recovered:
        (entry,) = recovered.journal.scan()
        assert recovered.recover(entry["id"], Event())["dirty"]
        assert not marks(recovered, 0)
        one(recovered, 1, own, COMMENT)
        reject(recovered, 1, local)
        target = tmp_path / "Recovered.pdf"
        recovered.save(target, Event())
        verify(source, target, 90, "underline", WORDS[:1], COMMENT)
    assert source.read_bytes() == original


def test_appending_saved_copy_cannot_transfer_ownership(tmp_path):
    source, foreign = tmp_path / "Input.pdf", tmp_path / "Marked.pdf"
    report(source, 0)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        identifier = add(session, 1, "Current")
        session.save(foreign, Event())
        copied = foreign.read_bytes()
        change(session, "append", 0, path=str(foreign))
        one(session, 3, None, "Current")
        reject(session, 3, identifier)
        # Same /NM, same text and same index as the once-editable original.
        change(session, "delete", 1)
        change(session, "move", 2, target=1)
        one(session, 1, None, "Current")
        reject(session, 1, identifier)
    assert source.read_bytes() == original and foreign.read_bytes() == copied
