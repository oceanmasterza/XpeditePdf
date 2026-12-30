from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.engine import Session
from core.history import reindex
from core.insertion import inspect
from tests.test_append import additional, edit
from tests.test_split import _pixels


def options(session, extra):
    additional(extra, "markup")
    info = inspect(session, Event(), path=str(extra), revision=session.revision)
    return dict(path=str(extra), first=0, last=2, at=1, base_count=len(session.doc), **info)


@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("at", [0, 1, 3])
def test_order_and_appearance(session, source, tmp_path, first, at):
    extra = tmp_path / "extra.pdf"
    args = options(session, extra)
    args.update(first=first, at=at)
    originals = source.read_bytes(), extra.read_bytes()
    assert edit(session, "insert_pdf", **args)["count"] == 5 - first
    assert edit(session, "undo")["count"] == 3
    assert edit(session, "redo")["count"] == 5 - first
    result = tmp_path / "result.pdf"
    session.save(result, Event())
    merged = PdfReader(result, strict=True)
    order = [(source, i) for i in range(3)]
    order[at:at] = [(extra, i) for i in range(first, 2)]
    with pdfium.PdfDocument(result) as saved:
        for i, (path, index) in enumerate(order):
            with pdfium.PdfDocument(path) as original:
                assert _pixels(saved, i) == _pixels(original, index)
    page = merged.pages[at + 1 - first]
    assert page["/Annots"][0].get_object().raw_get("/P") == page.indirect_reference
    assert originals == (source.read_bytes(), extra.read_bytes())


@pytest.mark.parametrize(
    "change",
    [
        dict(at=True),
        dict(at=4),
        dict(first=-1),
        dict(last=0),
        dict(last=3),
        dict(base_count=4),
        dict(source_count=3),
        dict(stamp=[0] * 4),
        dict(unknown=0),
    ],
)
def test_invalid_review(session, tmp_path, change):
    args = options(session, tmp_path / "extra.pdf")
    before = session.state()
    with pytest.raises(ValueError):
        edit(session, "insert_pdf", **(args | change))
    assert session.state() == before


def test_replay(source, tmp_path):
    extra = tmp_path / "extra.pdf"
    with closing(Session(source)) as old:
        args = options(old, extra)
        edit(old, "insert_pdf", **args)
        assert reindex({0: "a", 1: "b", 2: "c"}, old.past[-1]) == {0: "a", 3: "b", 4: "c"}
    with closing(Session(source)) as new:
        (item,) = new.journal.scan()
        new.recover(item["id"], Event())
        assert len(new.doc) == 5 and "Extra page" in new.doc[2].get_text()
        edit(new, "undo")
        before = new.state()
        extra.write_bytes(extra.read_bytes() + b"\n")
        with pytest.raises(ValueError, match="changed"):
            edit(new, "redo")
        assert new.state() == before


def test_existing_destinations(tmp_path):
    base = tmp_path / "nav.pdf"
    with pdf.open() as doc:
        for i in range(3):
            doc.new_page().insert_text((50, 70), str(i))
        doc[0].insert_link({"kind": pdf.LINK_GOTO, "page": 2, "from": pdf.Rect(0, 0, 90, 90)})
        doc.set_toc([[1, "Last", 3]])
        doc.save(base)
    result = tmp_path / "result.pdf"
    with closing(Session(base)) as session:
        edit(session, "insert_pdf", **options(session, tmp_path / "extra.pdf"))
        session.save(result, Event())
    with pdf.open(result) as saved:
        assert saved.get_toc() == [[1, "Last", 5]]
        assert saved[0].get_links()[0]["page"] == 4


@pytest.mark.parametrize("feature", ["link", "layer", "profile", "comment"])
def test_refuse_unsupported_import(session, tmp_path, feature):
    path = tmp_path / "unsupported.pdf"
    additional(path, feature)
    state = session.state()
    with pytest.raises(ValueError):
        info = inspect(session, Event(), path=str(path), revision=session.revision)
        edit(session, "insert_pdf", first=1, last=2, at=1, base_count=3, path=str(path), **info)
    assert session.state() == state
    assert not list(tmp_path.rglob("*.dpapi"))


def test_cancel_midway(session, tmp_path, monkeypatch):
    from core import page_copy

    args = options(session, tmp_path / "extra.pdf")
    state = edit(session, "rotate", angle=90)
    (checkpoint,) = tmp_path.rglob("*.dpapi")
    before = checkpoint.read_bytes()
    cancel = Event()
    original = page_copy._annotations

    def stop(*args):
        original(*args)
        cancel.set()

    monkeypatch.setattr(page_copy, "_annotations", stop)
    with pytest.raises(InterruptedError):
        session.edit("insert_pdf", 0, cancel, print, **args)
    assert session.state() == state and session.doc[0].rotation == 90
    assert checkpoint.read_bytes() == before


def test_multiple_sources_version(source, tmp_path):
    from core.revisions import _describe
    from core.versions import manage

    with closing(Session(source)) as old:
        one = options(old, tmp_path / "first.pdf")
        edit(old, "insert_pdf", **(one | dict(last=1)))
        two = options(old, tmp_path / "second.pdf")
        edit(old, "insert_pdf", **(two | dict(first=1, at=3)))
        assert _describe(old.past[-1]) == ["Insert pages", "4"]
        manage(old, Event(), revision=old.revision, command="keep", label="Selected")
        (row,) = manage(old, Event(), revision=old.revision)["rows"]
    with closing(Session(source)) as new:
        manage(new, Event(), revision=new.revision, command="restore", token=row["id"])
        assert len(new.doc) == 5
        assert "Initial page" in new.doc[1].get_text()
        assert "Extra page" in new.doc[3].get_text()
        result = tmp_path / "selections.pdf"
        new.save(result, Event())
    with PdfReader(result, strict=True) as saved:
        assert len(saved.pages) == 5
        assert "Initial page" in saved.pages[1].extract_text()
        assert "Extra page" in saved.pages[3].extract_text()


def test_source_replaced_after_inspection(session, tmp_path):
    path = tmp_path / "extra.pdf"
    args = options(session, path)
    state = session.state()
    replacement = tmp_path / "replacement.pdf"
    additional(replacement, "markup")
    replacement.replace(path)
    with pytest.raises(ValueError, match="changed"):
        edit(session, "insert_pdf", **args)
    assert session.state() == state and not list(tmp_path.rglob("*.dpapi"))
