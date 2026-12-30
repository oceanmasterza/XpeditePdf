"""Check incoming PDF navigation using independent strict reads of the published graph."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pypdfium2.raw as raw
import pytest
from pypdf import PdfReader

from core.insertion import inspect
from tests.test_append import edit


def linked(path, variant=None):
    with pdf.open() as doc:
        for n in range(5):
            doc.new_page().insert_text((60, 70), f"Survey {n}")
        for src, dest in ((1, 3), (2, 2), (3, 1)):
            doc[src].insert_link(
                dict(
                    kind=pdf.LINK_GOTO,
                    page=dest,
                    to=pdf.Point(35, 70),
                    **{"from": pdf.Rect(10, 20, 80, 90)},
                )
            )
        ref = doc[2].annot_xrefs()[0][0]
        doc.xref_set_key(ref, "A", "null")
        doc.xref_set_key(ref, "Dest", f"[{doc.page_xref(2)} 0 R /Fit]")
        link = doc[1].annot_xrefs()[0][0]
        if variant == "outside":
            doc.xref_set_key(link, "A/D", f"[{doc.page_xref(4)} 0 R /Fit]")
        if variant == "next":
            doc.xref_set_key(link, "A/Next", "<</S /GoTo /D (elsewhere)>>")
        if variant == "named":
            doc.xref_set_key(link, "A/D", "(missing)")
        if variant == "conflict":
            doc.xref_set_key(link, "Dest", f"[{doc.page_xref(2)} 0 R /Fit]")
        if variant == "action":
            doc.xref_set_key(link, "AA", "<<>>")
        if variant == "extra":
            doc.xref_set_key(link, "A/F", "(file.pdf)")
        doc.save(path)


def insert(session, path):
    info = inspect(session, Event(), path=str(path), revision=session.revision)
    return edit(session, "insert_pdf", path=str(path), at=1, base_count=3, first=1, last=4, **info)


@pytest.mark.parametrize("append", [True, False])
def test_internal_links(session, tmp_path, append):
    path = tmp_path / "linked.pdf"
    linked(path)
    original = path.read_bytes()
    if append:
        edit(session, "append", path=str(path))
        start = 4
    else:
        insert(session, path)
        start = 1
    edit(session, "undo")
    edit(session, "redo")
    result = tmp_path / "saved.pdf"
    session.save(result, Event())
    with PdfReader(result, strict=True) as saved:
        assert len(saved.pages) == (8 if append else 6)
        for i in range(3):
            page = saved.pages[start + i]
            link = page["/Annots"][0].get_object()
            assert link.raw_get("/P") == page.indirect_reference
            dest = link["/Dest"] if i == 1 else link["/A"]["/D"]
            assert dest[0] == saved.pages[start + 2 - i].indirect_reference
            assert dest[1:] == (["/Fit"] if i == 1 else ["/XYZ", 35, 772, 0])
        if not append:
            assert all("Survey 4" not in p.extract_text() for p in saved.pages)
    with pdfium.PdfDocument(result) as check:
        for i in range(3):
            with closing(check[start + i]) as page:
                link = raw.FPDFLink_GetLinkAtPoint(page, 45, 790)
                assert link
                dest = raw.FPDFLink_GetDest(check, link)
                assert dest and raw.FPDFDest_GetDestPageIndex(check, dest) == start + 2 - i
    with pdf.open(result) as reopened:
        assert [reopened[start + i].get_links()[0]["page"] for i in range(3)] == [
            start + 2,
            start + 1,
            start,
        ]
        assert sum(
            reopened.xref_get_key(n, "Type") == ("name", "/Page")
            for n in range(1, reopened.xref_length())
        ) == len(reopened)
    assert path.read_bytes() == original


@pytest.mark.parametrize("variant", ["outside", "next", "named", "conflict", "action", "extra"])
def test_link_refusal_preserves_last_edit(session, tmp_path, variant):
    path = tmp_path / "linked.pdf"
    linked(path, variant)
    state = edit(session, "rotate", angle=90)
    (journal,) = tmp_path.rglob("*.dpapi")
    before = journal.read_bytes()
    with pytest.raises(ValueError, match="link"):
        insert(session, path)
    assert session.state() == state and journal.read_bytes() == before


@pytest.mark.parametrize("large", [False, True])
def test_misrouted_link_blocks_publication(session, tmp_path, monkeypatch, large):
    from core import engine, snapshot, storage

    if large:
        if not storage._protected_staging(tmp_path):
            pytest.skip("Protected staging required")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    path = tmp_path / "linked.pdf"
    linked(path)
    insert(session, path)
    session.edit("move", 1, Event(), print, target=4)
    result = tmp_path / "verified.pdf"
    (journal,) = tmp_path.rglob("*.dpapi")
    before = journal.read_bytes()
    write = snapshot.write

    def misroute(document, target, cancel):
        with pdf.open(stream=document.tobytes(garbage=1), filetype="pdf") as wrong:
            ref = wrong[4].annot_xrefs()[0][0]
            wrong.xref_set_key(ref, "A/D", f"[{wrong.page_xref(0)} 0 R /Fit]")
            write(wrong, target, cancel)

    with monkeypatch.context() as patch:
        patch.setattr(snapshot, "write", misroute)
        with pytest.raises(ValueError, match="imported links"):
            session.save(result, Event())
    assert not result.exists() and journal.read_bytes() == before
    session.save(result, Event())
    with pdf.open(result) as saved:
        assert saved[4].get_links()[0]["page"] == 2


def test_delete_target_and_self_link(session, tmp_path):
    path = tmp_path / "linked.pdf"
    linked(path)
    before = insert(session, path)
    with pytest.raises(ValueError, match="imported link"):
        session.edit("delete", 3, Event(), print)
    assert before == session.state()
    session.edit("delete", 2, Event(), print)
    result = tmp_path / "verified.pdf"
    session.save(result, Event())
    with pdf.open(result) as saved:
        assert saved[1].get_links()[0]["page"] == 2
