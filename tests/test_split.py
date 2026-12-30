"""Windows split publication, independent text/visual checks and rollback."""

import json
from contextlib import closing
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from benchmarks.large import make_pdf
from core import split as splitter
from core.engine import Session
from core.export import execute
from core.split import split, write_range


def _pixels(document, index):
    page = document[index]
    try:
        bitmap = page.render(scale=1.25, draw_annots=True)
        try:
            pixels = bitmap.to_pil().convert("RGB")
            return pixels.size, pixels.tobytes()
        finally:
            bitmap.close()
    finally:
        page.close()


@pytest.mark.parametrize(
    ("chunk_size", "names"),
    [
        (1, ["Pages-001.pdf", "Pages-002.pdf", "Pages-003.pdf"]),
        (2, ["Pages-001-002.pdf", "Pages-003.pdf"]),
        (3, ["Pages-001-003.pdf"]),
        (10, ["Pages-001-003.pdf"]),
    ],
)
def test_split_order_navigation_and_raster(session, source, tmp_path, chunk_size, names):
    original, state = source.read_bytes(), session.state()
    dest = tmp_path / "Résumé — parts"
    signals = []

    def progress(done, total):
        assert not dest.exists()
        signals.append([done, total])

    result = split(session, str(dest), chunk_size, Event(), progress)
    assert json.loads(json.dumps(result)) == {"files": len(names), "pages": 3, "path": str(dest)}
    assert [path.name for path in sorted(dest.iterdir())] == names
    assert signals == [[0, 3], [1, 3], [2, 3], [3, 3]]
    reader = PdfReader(source, strict=True)
    current = 0
    with pdfium.PdfDocument(source) as reference:
        for name in names:
            path = dest / name
            segment = PdfReader(path, strict=True)
            assert segment.metadata == reader.metadata
            assert segment.root_object["/PageMode"] == reader.root_object["/PageMode"] == "/UseNone"
            assert len(segment.pages) == min(chunk_size, 3 - current)
            with pdfium.PdfDocument(path) as actual:
                for offset, page in enumerate(segment.pages):
                    assert page.extract_text() == reader.pages[current].extract_text()
                    assert _pixels(actual, offset) == _pixels(reference, current)
                    current += 1
    assert current == 3
    assert source.read_bytes() == original and session.state() == state
    assert not session.doc.is_dirty and not list(tmp_path.glob(".pdf-work-*"))


def test_split_uses_unsaved_page_order_rotation_and_highlight(session, source, tmp_path):
    before = source.read_bytes()
    rect = next(w[:4] for w in session.render(1, 1)[0]["words"] if w[4] == "library")
    session.edit("highlight", 1, Event(), print, rects=[rect])
    session.edit("rotate", 1, Event(), print, angle=90)
    session.edit("move", 2, Event(), print, target=0)
    state = session.state()
    (journal,) = tmp_path.rglob("*.dpapi")
    checkpoint = journal.read_bytes()
    expected = session.doc.tobytes()
    dest = tmp_path / "parts"
    split(session, dest, 2, Event(), lambda *_: None)
    first, second = sorted(dest.iterdir())
    pages = PdfReader(first, strict=True).pages
    assert "report 3" in pages[0].extract_text() and "report 1" in pages[1].extract_text()
    page = PdfReader(second, strict=True).pages[0]
    assert page.rotation == 90 and "report 2" in page.extract_text()
    mark = page["/Annots"][0].get_object()
    assert mark["/Subtype"] == "/Highlight"
    assert mark.raw_get("/P") == page.indirect_reference
    with pdfium.PdfDocument(expected) as current, pdfium.PdfDocument(second) as out:
        assert _pixels(out, 0) == _pixels(current, 2)
    assert journal.read_bytes() == checkpoint
    assert state["dirty"] and session.state() == state and source.read_bytes() == before
    session.edit("undo", 2, Event(), print)
    assert session.doc[1].rotation == 90


def test_existing_annotation_parent_boxes_metadata_and_transparency(tmp_path):
    source = tmp_path / "annotated.pdf"
    dest = tmp_path / "result"
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page(width=450, height=600)
        page.insert_text((70, 140), "Original highlight geometry")
        page.add_highlight_annot(page.search_for("highlight"))
        page.set_cropbox(pdf.Rect(10, 10, 430, 580))
        page.set_bleedbox(pdf.Rect(20, 30, 380, 510))
        page.set_trimbox(pdf.Rect(25, 40, 375, 500))
        page.set_artbox(pdf.Rect(30, 50, 370, 490))
        page.set_rotation(270)
        doc.xref_set_key(page.xref, "Group", "<</S/Transparency/CS/DeviceRGB>>")
        doc.xref_set_key(page.xref, "UserUnit", "1.25")
        doc.xref_set_key(doc.pdf_catalog(), "Lang", "(en-GB)")
        doc.xref_set_key(doc.pdf_catalog(), "Info", "<</Producer(Private)/Other(Documentation)>>")
        doc.set_xml_metadata('<x:xmpmeta xmlns:x="adobe:ns:meta/">Example</x:xmpmeta>')
        doc.set_metadata({"title": "Technical drawing", "author": "Sample"})
        doc.save(source)
    before = source.read_bytes()
    with closing(Session(source)) as session:
        doc = session.doc
        xref = doc.page_annot_xrefs(1)[0][0]
        original = doc.xref_object(xref)
        assert "/P " in original and not doc.is_dirty
        split(session, dest, 1, Event(), lambda *_: None)
        assert doc.xref_object(xref) == original and not doc.is_dirty
        single = tmp_path / "one.pdf"
        write_range(session, single, 1, 2, Event(), lambda *_: None)
        assert doc.xref_object(xref) == original and not doc.is_dirty
    expected = PdfReader(source, strict=True)
    for path in (single, dest / "Pages-002.pdf"):
        result = PdfReader(path, strict=True)
        page = result.pages[0]
        assert result.root_object["/Lang"] == "en-GB"
        assert result.root_object["/Info"] == expected.root_object["/Info"]
        assert result.metadata == expected.metadata
        assert (
            result.root_object["/Metadata"].get_data()
            == expected.root_object["/Metadata"].get_data()
        )
        for key in (
            "MediaBox",
            "CropBox",
            "BleedBox",
            "ArtBox",
            "TrimBox",
            "Rotate",
            "UserUnit",
            "Group",
        ):
            assert page["/" + key] == expected.pages[1]["/" + key]
        mark = page["/Annots"][0].get_object()
        assert mark.raw_get("/P") == page.indirect_reference
        assert mark["/QuadPoints"] == expected.pages[1]["/Annots"][0].get_object()["/QuadPoints"]
        with pdfium.PdfDocument(source) as current, pdfium.PdfDocument(path) as out:
            assert _pixels(out, 0) == _pixels(current, 1)
    assert source.read_bytes() == before


def test_large_split_keeps_inherited_fonts_and_order(tmp_path):
    source, dest = tmp_path / "book.pdf", tmp_path / "book"
    make_pdf(source, 1001)
    signals = []
    with closing(Session(source)) as session:
        result = execute(
            "split",
            session,
            Event(),
            lambda done, total: signals.append((done, total)),
            path=str(dest),
            chunk_size=500,
        )
    assert result["files"] == 3 and result["pages"] == 1001
    assert signals[0] == (0, 1001) and signals[-1] == (1001, 1001)
    assert signals == sorted(set(signals))
    names = ["Pages-0001-0500.pdf", "Pages-0501-1000.pdf", "Pages-1001.pdf"]
    assert [p.name for p in sorted(dest.iterdir())] == names
    for name, start, stop in zip(names, [1, 501, 1001], [500, 1000, 1001], strict=True):
        doc = PdfReader(dest / name, strict=True)
        assert len(doc.pages) == stop + 1 - start
        for page, expected in ((doc.pages[0], start), (doc.pages[-1], stop)):
            assert f"Field report ID{expected:06d}" in page.extract_text()
            assert page.mediabox.width == 612 and page.mediabox.height == 792


@pytest.mark.parametrize("name", ["NUL", "parts.", "parts:bad", "bad*", "blank "])
def test_reserved_windows_names_do_not_start(session, tmp_path, name):
    with pytest.raises(ValueError, match="valid new folder"):
        split(session, tmp_path / name, 1, Event(), pytest.fail)


def test_missing_parent_is_not_created(session, tmp_path):
    parent = tmp_path / "missing"
    with pytest.raises(FileNotFoundError):
        split(session, parent / "parts", 2, Event(), pytest.fail)
    assert not parent.exists()


def test_range_staging_refuses_existing_file(session, tmp_path):
    existing = tmp_path / "reserved.pdf"
    existing.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        write_range(session, existing, 1, 2, Event(), lambda *_: None)
    assert existing.read_bytes() == b"original"


@pytest.mark.parametrize("n", [None, -1, 0, True, False, "2", 1.5])
def test_invalid_chunk_size_does_not_start(session, tmp_path, n):
    with pytest.raises(ValueError, match="positive"):
        split(session, tmp_path / "parts", n, Event(), pytest.fail)
    assert not (tmp_path / "parts").exists()


@pytest.mark.parametrize("cancel_at", [-1, 0, 1, 2, 3])
def test_cancel_never_publishes(session, tmp_path, cancel_at):
    target = tmp_path / "parts"
    cancel = Event()
    if cancel_at < 0:
        cancel.set()

    def progress(done, _):
        if done == cancel_at:
            cancel.set()

    with pytest.raises(InterruptedError):
        split(session, target, 2, cancel, progress)
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("race", [False, True])
@pytest.mark.parametrize("occupied", ["file", "empty", "populated"])
def test_never_clobber_even_in_publication_race(session, tmp_path, race, occupied):
    target = tmp_path / "chosen"

    def competing_writer():
        if occupied == "file":
            target.write_bytes(b"existing")
        else:
            target.mkdir()
            if occupied == "populated":
                (target / "Pages-001.pdf").write_bytes(b"existing")

    if not race:
        competing_writer()

    def progress(done, total):
        if race and done == total:
            competing_writer()

    with pytest.raises(FileExistsError):
        split(session, target, 1, Event(), progress)
    if occupied == "empty":
        assert target.is_dir() and not list(target.iterdir())
    else:
        existing = target if occupied == "file" else target / "Pages-001.pdf"
        assert existing.read_bytes() == b"existing"
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("failure", ["write", "verification", "source", "rename"])
def test_failure_after_first_part_rolls_back(session, tmp_path, monkeypatch, failure):
    target = tmp_path / "parts"
    state = session.state()
    seen = []

    def fail(*_):
        raise OSError("injected failure")

    def progress(done, total):
        seen.append(done)
        if done == 1:
            if failure == "write":
                monkeypatch.setattr(splitter.os, "fsync", fail)
            elif failure == "verification":

                def corrupted(path):
                    Path(path).write_bytes(b"%PDF-1.7\nbroken")
                    return pdf.open(path)

                monkeypatch.setattr(splitter, "open_pdf", corrupted)
            elif failure == "source":
                monkeypatch.setattr(session, "unchanged", fail)
            else:
                monkeypatch.setattr(splitter.os, "rename", fail)

    with pytest.raises((OSError, pdf.FileDataError, ValueError)):
        split(session, target, 1, Event(), progress)
    assert 1 in seen and session.state() == state
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize(
    ("feature", "error"),
    [
        ("bookmark", "bookmarks"),
        ("link", "link"),
        ("unresolved_link", "link"),
        ("uri", "link"),
        ("labels", "labels"),
        ("attachment", "attachments"),
        ("layer", "layers"),
        ("tagged", "accessibility tags"),
        ("form", "Forms"),
        ("encrypted", "Protected"),
        ("note", "annotation"),
        ("automatic", "properties"),
        ("aliased", "unique page object"),
        ("pdf2", "PDF versions"),
    ],
)
def test_unsupported_pdf_has_specific_error_and_no_partial_output(tmp_path, feature, error):
    source, target = tmp_path / "unsupported.pdf", tmp_path / "parts"
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page()
        opts = {}
        rect = pdf.Rect(25, 25, 110, 70)
        if feature == "bookmark":
            doc.set_toc([[1, "Chapter", 2]])
        elif feature == "link":
            page.insert_link({"kind": pdf.LINK_GOTO, "from": rect, "page": 0})
        elif feature == "uri":
            page.insert_link({"kind": pdf.LINK_URI, "from": rect, "uri": "https://example.org/"})
        elif feature == "unresolved_link":
            doc.xref_set_key(
                page.xref, "Annots", "[<</Subtype/Link/Rect[0 0 50 25]/Dest/missing>>]"
            )
        elif feature == "labels":
            doc.set_page_labels([{"startpage": 0, "prefix": "Part", "style": "r"}])
        elif feature == "attachment":
            doc.embfile_add("extra.txt", b"private payload")
        elif feature == "layer":
            doc.add_ocg("Design")
        elif feature == "tagged":
            doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", "<</Type/StructTreeRoot>>")
        elif feature == "form":
            widget = pdf.Widget()
            widget.field_name = "entry"
            widget.field_type = pdf.PDF_WIDGET_TYPE_TEXT
            widget.rect = rect
            page.add_widget(widget)
        elif feature == "encrypted":
            opts = dict(encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="test-owner", user_pw="")
        elif feature == "note":
            page.add_text_annot((50, 50), "Private note")
        elif feature == "automatic":
            doc.xref_set_key(page.xref, "AA", "<<>>")
        elif feature == "aliased":
            doc.xref_set_key(
                int(doc.xref_get_key(doc.pdf_catalog(), "Pages")[1].split()[0]),
                "Kids",
                f"[{page.xref} 0 R {page.xref} 0 R]",
            )
        doc.save(source, **opts)
    if feature == "pdf2":
        source.write_bytes(source.read_bytes().replace(b"%PDF-1.7", b"%PDF-2.0", 1))
    original = source.read_bytes()
    with closing(Session(source)) as session:
        with pytest.raises(ValueError, match=error):
            split(session, target, 1, Event(), lambda *_: None)
    assert original == source.read_bytes() and not target.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))
