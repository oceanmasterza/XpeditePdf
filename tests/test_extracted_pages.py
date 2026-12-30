"""Excluded page objects reachable behind otherwise identical rendered sheets."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import retained
from core.engine import Session
from core.export import execute

MARKER = b"UNSELECTED-PAGE-ONLY-4719"


def make_source(path, carrier, compressed):
    with pdf.open() as doc:
        for index in range(3):
            page = doc.new_page()
            page.insert_text((38, 62), f"Page {index + 1}")
            if index != 1:
                (ref,) = page.get_contents()
                doc.update_stream(
                    ref, b"% " + MARKER + b"\n" + doc.xref_stream(ref), compress=False
                )
        doc.set_metadata({"title": "Page inventory"})
        excluded = doc.page_xref(0)
        related = f"{excluded} 0 R"
        page = doc[1]
        if carrier == "info":
            info = int(doc.xref_get_key(-1, "Info")[1].split()[0])
            doc.xref_set_key(info, "AssociatedPage", related)
        if carrier in ("markup", "stream", "array"):
            mark = page.add_rect_annot(pdf.Rect(44, 77, 110, 118))
            if carrier == "stream":
                related = f"{doc[0].get_contents()[0]} 0 R"
            if carrier == "array":
                ref = doc.get_new_xref()
                doc.update_object(ref, f"[{doc[0].get_contents()[0]} 0 R]")
                related = f"{ref} 0 R"
                doc.xref_set_key(excluded, "Contents", related)
            doc.xref_set_key(mark.xref, "ExData", f"<</Type/ExData/Related {related}>>")
        if carrier == "resources":
            resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
            doc.xref_set_key(resources, "Properties", f"<</AssociatedPage {related}>>")
        if carrier == "metadata":
            ref = doc.get_new_xref()
            doc.update_object(ref, f"<</Type/Metadata/Subtype/XML/Related {related}>>")
            doc.update_stream(ref, b"<owner>Project</owner>")
            doc.xref_set_key(page.xref, "Metadata", f"{ref} 0 R")
        if carrier == "tree":
            root = doc.xref_get_key(excluded, "Parent")[1]
            doc.xref_set_key(doc.pdf_catalog(), "Info", f"<</Related {root}>>")
        doc.save(path, garbage=1, use_objstms=int(compressed))


def output(session, dest, route):
    if route == "split":
        execute("split", session, Event(), lambda *_: None, path=dest, chunk_size=1)
    else:
        execute("export", session, Event(), lambda *_: None, path=dest, fmt="pdf", first=1, last=2)


@pytest.fixture
def route(request, monkeypatch):
    if request.param == "selection":
        monkeypatch.setattr(retained, "use_selection", lambda *_: True)
    return request.param


@pytest.mark.parametrize("route", ["extract", "selection", "split"], indirect=True)
@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize(
    "carrier", ["info", "metadata", "markup", "resources", "tree", "stream", "array", "control"]
)
def test_only_selected_page_objects_are_reachable(tmp_path, carrier, route, compressed):
    source = tmp_path / "Source.pdf"
    dest = tmp_path / ("Parts" if route == "split" else "Page.pdf")
    make_source(source, carrier, compressed)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        before = session.state()
        if carrier == "control":
            output(session, dest, route)
            path = dest / "Pages-002.pdf" if route == "split" else dest
            with path.open("rb") as f:
                parsed = PdfReader(f, strict=True)
                assert len(parsed.pages) == 1 and parsed.pages[0].extract_text().strip() == "Page 2"
                assert parsed.metadata.title == "Page inventory"
            with pdf.open(path) as doc:
                assert (
                    sum(
                        doc.xref_get_key(i, "Type")[1] == "/Page"
                        for i in range(1, doc.xref_length())
                    )
                    == 1
                )
                for i in range(1, doc.xref_length()):
                    if doc.xref_is_stream(i):
                        assert MARKER not in doc.xref_stream(i)
        else:
            with pytest.raises(ValueError, match="page tree"):
                output(session, dest, route)
            assert not dest.exists()
        assert before == session.state()
    assert source.read_bytes() == original
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("route", ["extract", "selection", "split", "save"], indirect=True)
@pytest.mark.parametrize("carrier", ["stream", "array", "info", "markup", "control"])
def test_removed_page_references_after_edit_and_replay(tmp_path, route, carrier):
    source = tmp_path / "History.pdf"
    dest = tmp_path / ("Parts" if route == "split" else "Remaining.pdf")
    make_source(source, carrier, True)
    original = source.read_bytes()
    with closing(Session(source)) as session:

        def apply(kind):
            session.edit(kind, 0, Event(), lambda *_: None)

        apply("delete")
        apply("undo")
        apply("redo")

        def publish():
            if route == "save":
                session.save(dest, Event())
            elif route == "split":
                execute("split", session, Event(), lambda *_: None, path=dest, chunk_size=2)
            else:
                execute(
                    "export",
                    session,
                    Event(),
                    lambda *_: None,
                    path=dest,
                    fmt="pdf",
                    first=0,
                    last=2,
                )

        before = session.state()
        (record,) = tmp_path.rglob("*.dpapi")
        protected = record.read_bytes()
        if carrier == "control":
            publish()
            path = dest / "Pages-001-002.pdf" if route == "split" else dest
            assert len(PdfReader(path, strict=True).pages) == 2
        else:
            with pytest.raises(ValueError, match="page tree"):
                publish()
            assert session.state() == before and protected == record.read_bytes()
            assert not dest.exists()
            apply("undo")
            assert len(session.doc) == 3
    assert not list(tmp_path.glob(".pdf-work-*"))
    assert source.read_bytes() == original


def test_retained_page_may_legitimately_share_contents(tmp_path):
    path = tmp_path / "Shared.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((44, 100), "Repeated instructions")
        doc.new_page()
        doc.xref_set_key(
            doc.page_xref(1), "Contents", doc.xref_get_key(doc.page_xref(0), "Contents")[1]
        )
        doc.save(path)
    with closing(Session(path)) as session:
        session.edit("delete", 0, Event(), lambda *_: None)
        for mode in ("extract", "save"):
            dest = tmp_path / (mode + ".pdf")
            if mode == "save":
                session.save(dest, Event())
            else:
                execute(
                    "export",
                    session,
                    Event(),
                    lambda *_: None,
                    path=dest,
                    fmt="pdf",
                    first=0,
                    last=1,
                )
            with pdf.open(dest) as check:
                assert len(check) == 1 and check[0].get_contents()


@pytest.mark.parametrize("route", ["extract", "selection", "split", "save"], indirect=True)
def test_old_text_stream_references_in_unsaved_revision(tmp_path, route):
    path = tmp_path / "Original.pdf"
    dest = tmp_path / ("Parts" if route == "split" else "Edited.pdf")
    make_source(path, "stream", False)
    initial = path.read_bytes()
    with closing(Session(path)) as session:
        rect = next(w[:4] for w in session.render(0, 1)[0]["words"] if w[4] == "Page")
        session.edit("replace", 0, Event(), lambda *_: None, value="Leaf", rects=[rect])
        assert "Leaf" in session.doc[0].get_text()
        state = session.state()
        with pytest.raises(ValueError, match="page tree"):
            if route == "save":
                session.save(dest, Event())
            else:
                output(session, dest, route)
        assert not dest.exists() and session.state() == state
        session.edit("undo", 0, Event(), lambda *_: None)
        assert "Page" in session.doc[0].get_text()
    assert path.read_bytes() == initial and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("field", ["DecodeParms", "Filter", "Index", "W", "Length"])
def test_previous_trailer_does_not_follow_a_new_range(tmp_path, field, monkeypatch):
    source = tmp_path / "Revision.pdf"
    dest = tmp_path / "Selection.pdf"
    make_source(source, "control", False)
    with pdf.open(source) as doc:
        (ref,) = doc[0].get_contents()
        doc.xref_set_key(-1, field, f"<</Related {ref} 0 R>>")
        doc.xref_set_key(doc.pdf_catalog(), "Lang", "(en)")
        doc.saveIncr()
    original = source.read_bytes()
    monkeypatch.setattr(retained, "use_selection", lambda *_: True)
    with closing(Session(source)) as session:
        assert "Related" in session.doc.xref_get_key(-1, field)[1]
        output(session, dest, "selection")
    with pdf.open(dest) as doc:
        assert doc.xref_get_key(doc.pdf_catalog(), "Lang") == ("string", "en")
        assert field not in doc.xref_get_keys(-1)
        for index in range(1, doc.xref_length()):
            if doc.xref_is_stream(index):
                assert MARKER not in doc.xref_stream(index)
    assert source.read_bytes() == original
