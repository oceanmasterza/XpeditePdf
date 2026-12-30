"""Page permutations, replay, selection lineage and independently rendered output."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core.engine import Session
from core.history import reindex
from core.recovery import _ops
from tests.test_append import branches, edit
from tests.test_reverse import order, verified


@pytest.mark.parametrize(
    "copy,at,expected",
    [
        (False, 0, [1, 3, 0, 2]),
        (False, 1, [0, 1, 3, 2]),
        (False, 2, [0, 2, 1, 3]),
        (True, 0, [1, 3, 0, 1, 2, 3]),
        (True, 2, [0, 1, 1, 3, 2, 3]),
        (True, 4, [0, 1, 2, 3, 1, 3]),
    ],
)
def test_branch_selection(tmp_path, copy, at, expected):
    source = tmp_path / "branches.pdf"
    branches(source)
    before = source.read_bytes()
    result = tmp_path / "pages.pdf"
    with closing(Session(source)) as session:
        original = order(session.doc)
        selection = [1, 3]
        state = edit(session, "reorder", selected=selection, copy=copy, at=at, base_count=4)
        selection.clear()
        assert state["count"] == len(expected) and len(set(order(session.doc))) == len(expected)
        if not copy:
            assert order(session.doc) == tuple(original[i] for i in expected)
        edit(session, "undo")
        assert order(session.doc) == original
        edit(session, "redo")
    with closing(Session(source)) as restored:
        (record,) = restored.journal.scan()
        restored.recover(record["id"], Event())
        restored.save(result, Event())
    verified(source, result, expected)
    assert before == source.read_bytes()


def test_history_all_subsets():
    for count in range(1, 9):
        for mask in range(1, 1 << count):
            selected = [n for n in range(count) if (mask >> n) & 1]
            for copy in (True, False):
                rest = [n for n in range(count) if copy or n not in selected]
                for at in range(len(rest) + 1):
                    op = dict(
                        kind="reorder",
                        page=0,
                        base_count=count,
                        selected=selected,
                        copy=copy,
                        at=at,
                    )
                    expected = rest[:at] + selected + rest[at:]
                    if expected == list(range(count)):
                        with pytest.raises(ValueError):
                            reindex({0: 0}, op)
                        continue
                    assert reindex({i: i for i in range(count)}, op) == dict(enumerate(expected))
                    assert reindex({0: "first"}, op) == {
                        i: "first" for i, n in enumerate(expected) if not n
                    }


@pytest.mark.parametrize(
    "change",
    [
        dict(page=True),
        dict(selected=[]),
        dict(selected=[True]),
        dict(selected=[0, 0]),
        dict(selected=[1, 0]),
        dict(selected=[-1]),
        dict(selected=[3]),
        dict(at=2),
        dict(at=-1),
        dict(at=False),
        dict(copy=1),
        dict(extra=True),
    ],
)
def test_invalid(change):
    op = dict(kind="reorder", page=0, base_count=3, selected=[0, 2], copy=False, at=1) | change
    for decode in (False, True):
        with pytest.raises(ValueError):
            _ops([op], decode=decode)


def test_navigation(tmp_path):
    source = tmp_path / "source.pdf"
    with pdf.open() as doc:
        for n in range(5):
            doc.new_page().insert_text((40, 80), str(n))
        doc[0].insert_link({"kind": pdf.LINK_GOTO, "from": pdf.Rect(10, 20, 90, 95), "page": 3})
        doc.set_toc([[1, "Third", 3], [1, "Fourth", 4]])
        doc.save(source)
    result = tmp_path / "ordered.pdf"
    with closing(Session(source)) as session:
        edit(session, "reorder", base_count=5, selected=[0, 3], at=2, copy=False)
        session.save(result, Event())
    with pdf.open(result) as saved:
        assert saved[2].get_links()[0]["page"] == 3
        assert saved.get_toc() == [[1, "Third", 2], [1, "Fourth", 4]]


def test_cancel_second_copy(session, tmp_path, monkeypatch):
    from core import page_copy

    old = edit(session, "rotate", angle=90)
    (journal,) = tmp_path.rglob("*.dpapi")
    before = journal.read_bytes()
    cancel = Event()
    real = page_copy.duplicate_page

    def interrupt(*args, **kwargs):
        real(*args, **kwargs)
        cancel.set()

    monkeypatch.setattr(page_copy, "duplicate_page", interrupt)
    with pytest.raises(InterruptedError):
        session.edit("reorder", 0, cancel, print, base_count=3, selected=[0, 2], at=1, copy=True)
    assert session.state() == old and journal.read_bytes() == before


@pytest.mark.parametrize("copy,at", [(False, 1), (True, 1), (True, 3)])
def test_progress_cancel_at_completion(session, tmp_path, copy, at):
    before = session.state()
    updates = []
    cancel = Event()

    def report(done, total):
        updates.append((done, total))
        if done == total:
            cancel.set()

    with pytest.raises(InterruptedError):
        session.edit("reorder", 0, cancel, report, selected=[0, 2], at=at, copy=copy, base_count=3)
    total = updates[-1][1]
    assert updates[0] == (0, total) and updates[-1] == (total, total)
    assert updates == sorted(updates) and total > 0
    assert not list(tmp_path.rglob("*.dpapi"))
    assert before == session.state()


@pytest.mark.parametrize("copy", [False, True])
def test_page_marks_after_recovery(source, tmp_path, copy):
    from pypdf import PdfReader

    from tests.test_mark_review import add, change, one, reject

    output = tmp_path / "review.pdf"
    with closing(Session(source)) as session:
        first = add(session, 0, "First", "Field")
        last = add(session, 2, "Last", "Field")
        change(session, "reorder", 1, selected=[0, 2], at=1, base_count=3, copy=copy)
    with closing(Session(source)) as restored:
        (item,) = restored.journal.scan()
        restored.recover(item["id"], Event())
        reject(restored, 1, last)
        if copy:
            reject(restored, 1, first)
            reject(restored, 2, last)
        else:
            one(restored, 1, first, "First")
            one(restored, 2, last, "Last")
            change(restored, "comment", 1, identifier=first, comment="Updated")
        restored.save(output, Event())
    with PdfReader(output, strict=True) as saved:
        comments = []
        refs = set()
        for page in saved.pages:
            for item in page.get("/Annots", []):
                annotation = item.get_object()
                assert annotation.raw_get("/P") == page.indirect_reference
                assert item.idnum not in refs
                refs.add(item.idnum)
                comments.append(annotation["/Contents"])
        assert comments == (["First", "First", "Last", "Last"] if copy else ["Updated", "Last"])
