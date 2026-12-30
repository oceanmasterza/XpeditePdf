"""Reversing a span must follow physical pages, including in abandoned journals."""

from contextlib import closing
from threading import Event

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core import recovery
from core.engine import Session
from core.ocr import overlay
from tests.ocr.targets import SAMPLES
from tests.ocr.test_correction_review import check_position, correct
from tests.ocr.test_range_review import ALTERNATE, audit, batch, pair
from tests.test_mark_review import add, change, marks, one, reject
from tests.test_shared_markup import annotations, visual
from tests.test_text_marks import COMMENT, WORDS, report, verify


def recover(session):
    (record,) = session.journal.scan()
    state = session.recover(record["id"], Event())
    assert state["dirty"] and state["undo"] and not state["redo"]


def test_reverse_recover_change_and_remove_only_the_intended_marks(source, tmp_path):
    original = source.read_bytes()
    target = tmp_path / "Reversed reports.pdf"
    with closing(Session(source)) as session:
        # Identical word boxes and comments on both endpoints, distinct ownership.
        first = add(session, 0, "Check", "Field")
        last = add(session, 2, "Check", "Field")
        assert first != last
        change(session, "reverse", 1, first=0, last=2)
        one(session, 0, last, "Check")
        one(session, 2, first, "Check")
        reject(session, 0, first)
        reject(session, 2, last)
        change(session, "comment", 2, identifier=first, comment=COMMENT)
        change(session, "remove_mark", 0, identifier=last)

    with closing(Session(source)) as session:
        recover(session)
        assert not marks(session, 0) and not marks(session, 1)
        one(session, 2, first, COMMENT)
        change(session, "undo", 1)
        one(session, 0, last, "Check")
        change(session, "undo", 1)
        one(session, 2, first, "Check")
        change(session, "undo", 1)
        one(session, 0, first, "Check")
        one(session, 2, last, "Check")
        for _ in range(3):
            change(session, "redo", 1)
        one(session, 2, first, COMMENT)
        reject(session, 0, last)
        session.save(target, Event())
        assert not session.state()["dirty"]

    with (
        closing(PdfReader(source, strict=True)) as old,
        closing(PdfReader(target, strict=True)) as new,
        closing(pdfium.PdfDocument(source)) as before,
        closing(pdfium.PdfDocument(target)) as after,
    ):
        assert len(new.pages) == len(after) == 3
        for index, page in enumerate(new.pages):
            assert page.extract_text() == old.pages[2 - index].extract_text()
            notes = annotations(page)
            if index == 2:
                (note,) = notes
                assert note["/NM"] == first and note["/Contents"] == COMMENT
                assert note["/Subtype"] == "/Underline" and note["/AP"]["/N"].get_data()
                if "/P" in note:
                    assert note.raw_get("/P").idnum == page.indirect_reference.idnum
            else:
                assert not notes
            with closing(before[2 - index]) as initial, closing(after[index]) as final:
                clean = visual(initial, True).tobytes()
                assert visual(final, False).tobytes() == clean
                assert (visual(final, True).tobytes() != clean) == (index == 2)
    with closing(Session(target)) as reopened:
        one(reopened, 2, None, COMMENT)
        reject(reopened, 2, first)
    assert source.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))


def test_duplicate_inside_and_outside_span_stays_shared_until_delete(tmp_path):
    source, target = tmp_path / "Districts.pdf", tmp_path / "Verified.pdf"
    report(source, 90)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        identifier = add(session, 1, "Check")
        change(session, "duplicate", 1)
        change(session, "reverse", 2, first=0, last=1)
        assert not marks(session, 1)
        for index in (0, 2):
            one(session, index, None, "Check")
            reject(session, index, identifier)
        change(session, "delete", 2)
        one(session, 0, identifier, "Check")
        change(session, "comment", 0, identifier=identifier, comment=COMMENT)
        change(session, "reverse", 0, first=0, last=1)
        one(session, 1, identifier, COMMENT)
        session.save(target, Event())
    verify(source, target, 90, "underline", WORDS[:1], COMMENT)
    assert source.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))


def test_failed_checkpoint_preserves_page_order_and_pending_redo(source, tmp_path, monkeypatch):
    def fail_write(*_):
        raise OSError("Synthetic storage failure")

    original = source.read_bytes()
    with closing(Session(source)) as session:
        identifier = add(session, 0, "Pending", "Field")
        change(session, "comment", 0, identifier=identifier, comment=COMMENT)
        change(session, "undo", 0)
        (journal,) = tmp_path.rglob("*.dpapi")
        before, checkpoint = session.state(), journal.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(recovery, "_atomic_write", fail_write)
            with pytest.raises(recovery.RecoveryError):
                change(session, "reverse", 0, first=0, last=2)
        assert session.state() == before and journal.read_bytes() == checkpoint
        one(session, 0, identifier, "Pending")
        assert not marks(session, 2)
        change(session, "redo", 0)
        one(session, 0, identifier, COMMENT)
        change(session, "undo", 0)
        change(session, "undo", 0)
    assert source.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))


def test_interior_reversal_preserves_both_corrected_scans_and_bookends(tmp_path, monkeypatch):
    def bookends(doc):
        # Inserting directly at 0 creates a page numbering scheme in MuPDF.
        doc.new_page().insert_text((36, 48), "Front")
        doc.new_page().insert_text((36, 48), "Back")
        doc.move_page(2, 0)

    source = pair(tmp_path, modify=bookends)
    original = source.read_bytes()
    front, a, b, back = audit(source)
    assert front[1] == "Front" and back[1] == "Back" and not a[1] and not b[1]
    target = tmp_path / "Reviewed invoices.pdf"
    with closing(Session(source)) as session:
        cover = add(session, 0, "Front note", "Front")
        assert batch(session, 1, 2)["ocr_report"]["recognized"] == [2, 3]
        monkeypatch.setattr(overlay, "recognize", lambda *_a, **_kw: pytest.fail("repeated OCR"))
        correct(session, 1, (2, "8079"))
        change(session, "comment", 0, identifier=cover, comment=COMMENT)
        first, last = session.ocr_words(1), session.ocr_words(2)
        assert last["words"][2]["text"] == "1234"
        change(session, "reverse", 0, first=1, last=2)
        assert (session.ocr_words(1), session.ocr_words(2)) == (last, first)
        correct(session, 1, (2, "9042"))
        revised = session.ocr_words(1)
        assert revised["words"][2] == dict(last["words"][2], corrected=True, text="9042")

    with closing(Session(source)) as session:
        recover(session)
        one(session, 0, cover, COMMENT)
        assert (session.ocr_words(1), session.ocr_words(2)) == (revised, first)
        change(session, "undo", 3)
        assert session.ocr_words(1) == last
        change(session, "undo", 3)
        assert (session.ocr_words(1), session.ocr_words(2)) == (first, last)
        for index in (0, 3):
            with pytest.raises(ValueError):
                correct(session, index, (2, "8888"))
        change(session, "redo", 3)
        change(session, "redo", 3)
        assert (session.ocr_words(1), session.ocr_words(2)) == (revised, first)
        change(session, "remove_mark", 0, identifier=cover)
        session.save(target, Event())

    text_a = " ".join(SAMPLES["eng"]).replace("7821", "8079")
    text_b = " ".join(ALTERNATE).replace("1234", "9042")
    assert audit(target) == [front, (b[0], text_b), (a[0], text_a), back]
    check_position(target, 1, revised["words"][2])
    check_position(target, 2, first["words"][2])
    with closing(PdfReader(target, strict=True)) as reader:
        assert [p.rotation for p in reader.pages] == [0, 270, 90, 0]
        assert [" ".join(p.extract_text().split()) for p in reader.pages] == [
            "Front",
            text_b,
            text_a,
            "Back",
        ]
    assert source.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))
