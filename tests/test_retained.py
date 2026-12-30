"""Small retained-export fixtures. Only the image-size gate is lowered."""

from contextlib import closing
from copy import deepcopy
from threading import Event
from unittest.mock import patch

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core import retained, split, storage
from core.engine import Session
from core.export import execute
from tests.test_split import _pixels


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    if not storage._protected_staging(tmp_path):
        pytest.skip("The retained export path requires local NTFS staging")
    monkeypatch.setattr(retained, "IMAGE_THRESHOLD", 1)
    yield
    assert not list(tmp_path.glob(".pdf-work-*"))


def generate(path, *, crowded=False, packed=False):
    """One shared image and soft mask across three sheets, plus a text-only cover."""
    with pdf.open() as doc:
        ref = 0
        for number in range(4):
            page = doc.new_page(width=250, height=175)
            page.insert_text((18, 32), f"Survey sheet {number}")
            if not number:
                continue
            for i in range(18 if crowded else 1):
                x, y = 18 + (i % 6) * 36, 48 + (i // 6) * 38
                pix = pdf.Pixmap(pdf.csRGB, 8, 8, bytes((5 * i, 12 * i, 90, 165)) * 64, 1)
                image = page.insert_image(
                    (x, y, x + 28, y + 28), pixmap=pix, xref=ref if not i else 0
                )
                if not i:
                    ref = image
        doc.set_metadata({"title": "Image survey"})
        doc.xref_set_key(doc.pdf_catalog(), "Lang", "(en-US)")
        doc.xref_set_key(doc.pdf_catalog(), "PageMode", "/UseNone")
        doc.save(path, use_objstms=int(packed))


def contents(path):
    pages = []
    with closing(pdfium.PdfDocument(path)) as doc:
        for i in range(len(doc)):
            with closing(doc[i]) as page, closing(page.get_textpage()) as text:
                pages.append((text.get_text_bounded(), _pixels(doc, i)))
    return pages


def extract(session, dst, first, last, *, select=True, cancel=None, progress=lambda *_: None):
    doc = session.doc

    def live_state():
        return (
            session.state(),
            doc.is_dirty,
            doc.is_repaired,
            deepcopy((session.past, session.future)),
            doc.xref_object(-1),
            [
                (doc.xref_object(i), doc.xref_stream_raw(i) if doc.xref_is_stream(i) else None)
                for i in range(1, doc.xref_length())
            ],
            session.render(first, 1, native=True)[1].samples,
            {p: p.read_bytes() for p in dst.parent.rglob("*.dpapi")},
            session.path.read_bytes(),
        )

    original = live_state()
    with (
        patch.object(retained, "selected", wraps=retained.selected) as keep,
        patch.object(split, "copy_range", wraps=split.copy_range) as graft,
    ):
        try:
            result = execute(
                "export",
                session,
                cancel or Event(),
                progress,
                fmt="pdf",
                path=dst,
                first=first,
                last=last,
            )
            assert result == dict(pages=last - first)
        finally:
            assert session.doc is doc and original == live_state()
            assert (keep.call_count, graft.call_count) == ((1, 0) if select else (0, 1))


@pytest.mark.parametrize("crowded,packed", [(False, False), (False, True), (True, False)])
def test_masked_images_and_catalog(tmp_path, crowded, packed):
    source, dst = tmp_path / "source.pdf", tmp_path / "export.pdf"
    generate(source, crowded=crowded, packed=packed)
    ticks = []
    with closing(Session(source)) as session:
        assert len(session.doc.get_page_images(1)) == (18 if crowded else 1)
        assert session.doc.get_page_images(1)[0][1] > 0
        extract(session, dst, 1, 4, progress=lambda done, total: ticks.append((done, total)))
    assert ticks == [(0, 3), (1, 3), (2, 3), (3, 3)]
    expected = contents(source)[1:]
    assert [t for t, _ in expected] == [f"Survey sheet {i}" for i in (1, 2, 3)]
    assert contents(dst) == expected
    with (
        closing(PdfReader(source, strict=True)) as before,
        closing(PdfReader(dst, strict=True)) as after,
    ):
        assert after.metadata == before.metadata
        assert after.root_object["/Lang"] == "en-US"
        assert after.root_object["/PageMode"] == "/UseNone"
        assert after.trailer["/ID"][0] != before.trailer["/ID"][0]


@pytest.mark.parametrize("first", [0, 1])
def test_root_resources_only_survive_when_inherited(tmp_path, first):
    source, dst = tmp_path / "root.pdf", tmp_path / "export.pdf"
    generate(source)
    marker = b"discard-only-form-2178"
    with pdf.open(source) as doc:
        page = doc[0]
        root = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
        resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        form = doc.get_new_xref()
        doc.update_object(form, "<</Type/XObject/Subtype/Form/BBox[0 0 48 48]>>")
        doc.update_stream(form, b"% " + marker + b"\n0 1 0 rg 0 0 48 48 re f", compress=False)
        doc.xref_set_key(resources, "XObject", f"<</Cover {form} 0 R>>")
        doc.xref_set_key(root, "Resources", f"{resources} 0 R")
        page.this.pdf_page_from_fz_page().obj().pdf_dict_dels("Resources")
        (ref,) = page.get_contents()
        doc.update_stream(ref, doc.xref_stream(ref) + b"\n/Cover Do\n")
        doc.saveIncr()
    with closing(Session(source)) as session:
        extract(session, dst, first, 3)
    assert contents(dst) == contents(source)[first:3]
    with closing(PdfReader(dst, strict=True)) as reader:
        assert "/Resources" not in reader.root_object["/Pages"]
    with pdf.open(dst) as result:
        assert any(
            marker in result.xref_stream(ref)
            for ref in range(1, result.xref_length())
            if result.xref_is_stream(ref)
        ) == (first == 0)


@pytest.mark.parametrize("case", ["small", "shared", "text", "old", "trailer", "append", "path"])
def test_fallback(tmp_path, monkeypatch, case):
    source, dst = tmp_path / "source.pdf", tmp_path / "export.pdf"
    generate(source)
    if case == "trailer":
        with pdf.open(source) as doc:
            doc.xref_set_key(-1, "Extra", "(unknown)")
            doc.xref_set_key(doc.pdf_catalog(), "Lang", "(en)")
            doc.saveIncr()
    if case == "old":
        source.write_bytes(source.read_bytes().replace(b"%PDF-1.7", b"%PDF-1.4", 1))
    expected = contents(source)
    with closing(Session(source)) as session:
        if case == "trailer":
            assert "Extra" in session.doc.xref_get_keys(-1)
        if case == "small":
            monkeypatch.setattr(retained, "IMAGE_THRESHOLD", source.stat().st_size + 1)
        if case == "shared":
            # Three appearances count once, including their shared soft mask.
            image, mask = session.doc.get_page_images(1)[0][:2]
            size = sum(len(session.doc.xref_stream_raw(ref)) for ref in (image, mask))
            monkeypatch.setattr(retained, "IMAGE_THRESHOLD", size)
            assert retained.use_selection(session, 1, 4, Event())
            monkeypatch.setattr(retained, "IMAGE_THRESHOLD", size + 1)
        if case == "append":
            session.edit("append", 0, Event(), lambda *_: None, path=str(source))
            expected *= 2
        if case == "path":
            monkeypatch.setattr(storage, "_protected_staging", lambda _: False)
        last = 1 if case == "text" else len(expected)
        extract(session, dst, 0, last, select=False)
    assert contents(dst) == expected[:last]


def test_replay_keeps_dirty_branch_and_rebinds_markup(tmp_path, monkeypatch):
    source, dst = tmp_path / "source.pdf", tmp_path / "selected.pdf"
    generate(source)
    with closing(Session(source)) as session:

        def edit(kind, idx, **kwargs):
            session.edit(kind, idx, Event(), lambda *_: None, **kwargs)

        box = next(w[:4] for w in session.render(1, 1)[0]["words"] if w[4] == "Survey")
        edit("highlight", 1, rects=[box])
        edit("rotate", 1, angle=90)
        edit("duplicate", 1)
        edit("move", 4, target=1)
        edit("delete", 0)
        edit("undo", 0)
        assert session.future and list(tmp_path.rglob("*.dpapi"))
        extract(session, dst, 1, 4)
        graft = tmp_path / "grafted.pdf"
        with monkeypatch.context() as fallback:
            fallback.setattr(retained, "IMAGE_THRESHOLD", source.stat().st_size + 1)
            extract(session, graft, 1, 4, select=False)
        edit("redo", 0)
        assert len(session.doc) == 4
        deleted = tmp_path / "after-delete.pdf"
        extract(session, deleted, 0, 3)
    actual = contents(dst)
    assert actual == contents(graft) == contents(deleted)
    assert [text for text, _ in actual] == ["Survey sheet 3", "Survey sheet 1", "Survey sheet 1"]
    with closing(PdfReader(dst, strict=True)) as result:
        first, second = result.pages[1:3]
        assert first.rotation == second.rotation == 90
        assert first["/Annots"][0] != second["/Annots"][0]
        for page in (first, second):
            mark = page["/Annots"][0].get_object()
            assert mark["/Subtype"] == "/Highlight"
            assert mark.raw_get("/P") == page.indirect_reference


@pytest.mark.parametrize("reason", ["link", "annotation", "properties"])
def test_unsafe_leaf_refused_before_selection(tmp_path, reason):
    source, dst = tmp_path / "source.pdf", tmp_path / "output.pdf"
    generate(source)
    with pdf.open(source) as doc:
        page = doc[1]
        if reason == "link":
            page.insert_link(
                {
                    "kind": pdf.LINK_GOTO,
                    "page": 0,
                    "from": pdf.Rect(10, 10, 84, 35),
                    "to": pdf.Point(0, 0),
                }
            )
        elif reason == "annotation":
            page.add_text_annot((14, 74), "Review")
        else:
            doc.xref_set_key(page.xref, "Unsupported", "true")
        doc.saveIncr()
    with closing(Session(source)) as session, pytest.raises(ValueError, match=reason):
        # A whole-document range bypasses the partial range reference check.
        # Require the retained path to enforce the same leaf restrictions.
        extract(session, dst, 0, 4)
    assert not dst.exists()


@pytest.mark.parametrize("stage", ["selection", "verify", "final", "collision"])
def test_rollback(tmp_path, monkeypatch, stage):
    source, dst = tmp_path / "source.pdf", tmp_path / "output.pdf"
    generate(source)
    cancel = Event()

    def progress(done, total):
        if (stage == "selection" and done == 1) or (stage == "final" and done == total):
            cancel.set()
        if stage == "collision" and done == total:
            dst.write_bytes(b"owner")

    if stage == "verify":
        release = retained.release_images

        def interrupt(*args):
            release(*args)
            cancel.set()

        monkeypatch.setattr(retained, "release_images", interrupt)
    with closing(Session(source)) as session:
        session.edit("rotate", 1, Event(), lambda *_: None, angle=90)
        with pytest.raises(FileExistsError if stage == "collision" else InterruptedError):
            extract(session, dst, 1, 4, cancel=cancel, progress=progress)
    if stage == "collision":
        assert dst.read_bytes() == b"owner"
    else:
        assert cancel.is_set() and not dst.exists()
