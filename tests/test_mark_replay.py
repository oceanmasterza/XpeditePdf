"""A text page can be reused only within one uninterrupted run of marks."""

from threading import Event

import pytest

from core import markup
from tests.test_mark_review import change, marks


def box(session, index, text):
    return next(w[:4] for w in session.render(index, 1)[0]["words"] if w[4] == text)


def add(session, index, text):
    change(session, "markup", index, mark="highlight", rects=[box(session, index, text)])


def test_candidate_scope_and_invalidation(session, source, monkeypatch):
    original = source.read_bytes()
    add(session, 0, "Field")
    add(session, 0, "report")
    change(session, "replace", 0, rects=[box(session, 0, "library")], value="club")
    add(session, 0, "club")
    add(session, 1, "library")
    add(session, 0, "number.")
    change(session, "rotate", 0, angle=90)
    add(session, 0, "invoice")
    add(session, 0, "check")
    loads = []
    extract = markup.word_index

    def record(page, cancel):
        loads.append((page.number, page.rotation))
        return extract(page, cancel)

    monkeypatch.setattr(markup, "word_index", record)
    last = marks(session, 0)[-1]["identifier"]
    for _ in range(2):
        loads.clear()
        change(session, "comment", 0, identifier=last, comment="Verify")
        expected = [(0, 0), (0, 0), (1, 0), (0, 0), (0, 90)]
        assert loads == expected and marks(session, 0)[-1]["comment"] == "Verify"
        change(session, "undo", 0)
        assert loads == expected * 2
    assert source.read_bytes() == original


def test_interrupt_repeated_marks_keeps_live_state(session, source, tmp_path, monkeypatch):
    original = source.read_bytes()
    for word in ("library", "today.", "number."):
        add(session, 0, word)
    prior = marks(session, 0)
    state = session.state()
    (journal,) = tmp_path.rglob("*.dpapi")
    data = journal.read_bytes()
    applied = []
    apply = markup.apply

    def stop(page, op, cancel, table):
        apply(page, op, cancel, table)
        applied.append(op["identifier"])
        if len(applied) == 2:
            cancel.set()

    monkeypatch.setattr(markup, "apply", stop)
    with pytest.raises(InterruptedError):
        session.edit(
            "comment", 0, Event(), None, identifier=prior[0]["identifier"], comment="Draft"
        )
    assert applied == [m["identifier"] for m in prior[:2]]
    assert session.state() == state and marks(session, 0) == prior
    assert journal.read_bytes() == data and source.read_bytes() == original
