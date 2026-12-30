"""Compare only visible page pairs, leaving both PDFs and any active edits untouched."""

import json
import os
from contextlib import closing
from io import BytesIO
from threading import Event
from time import sleep

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core import compare
from core.engine import Session
from core.workspace_stamp import stamp_at
from tests.test_ink import _ticket

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows selected-file identity")


def field_notes(path, revised=False):
    """Two editions of an inspection log with no changes to the cover artwork."""
    stream = BytesIO()
    paper = Canvas(stream, pagesize=(288, 192), invariant=True)
    paper.setTitle("Final" if revised else "Draft")
    sheets = ["Cover", "Status", "Method", "Beacon", "Plan", "Scan", "East", "West", "Map", "Key"]
    if revised:
        sheets[6:8] = ["West", "East"]
    for label in sheets:
        paper.setFillColorRGB(0.05, 0.25, 0.35)
        paper.rect(0, 148, 288, 44, stroke=0, fill=1)
        paper.setFillColorRGB(1, 1, 1)
        paper.setFont("Helvetica-Bold", 15)
        paper.drawString(20, 165, f"Survey 814  /  {label}")
        paper.setFillColorRGB(0, 0, 0)
        paper.setFont("Helvetica-Bold" if revised and label == "Method" else "Helvetica", 12)
        paper.drawString(20, 110, "Closed" if revised and label == "Status" else "Open")
        if label == "Beacon":
            image = Image.new("RGB", (32, 24), "red" if revised else "blue")
            paper.drawImage(ImageReader(image), 112, 72, width=64, height=48)
        elif label == "Plan" and revised:
            paper.rect(92, 80, 0.75, 0.75, stroke=0, fill=1)
        elif label == "Scan" and revised:
            text = paper.beginText(20, 62)
            text.setTextRenderMode(3)
            text.textOut("Invisible transcription")
            paper.drawText(text)
        paper.showPage()
    paper.save()
    with pdf.open(stream=stream.getvalue(), filetype="pdf") as doc:
        if revised:
            doc[8].set_rotation(180)
            doc[9].set_cropbox((0, 0, 280, 184))
        doc.save(path, deflate=revised)
    return path.read_bytes()


def scan(session, path, progress=None, cancel=None, **changes):
    options = dict(path=str(path), revision=session.revision)
    return compare.scan(session, cancel or Event(), progress, **(options | changes))


def show(session, path, report, index, cancel=None):
    args = dict(
        path=str(path),
        revision=report["revision"],
        stamp=report["stamp"],
        index=index,
        code=report["codes"][index],
    )
    meta, pix = compare.preview(session, cancel or Event(), **args)
    assert set(meta) == {"revision", "index", "code", "width", "height", "left", "right", "boxes"}
    assert (meta["revision"], meta["index"], meta["code"]) == (
        session.revision,
        index,
        args["code"],
    )
    assert json.loads(json.dumps(meta)) == meta
    assert meta["width"] == pix.width <= 3072 and meta["height"] == pix.height <= 1536
    assert pix.width % 2 == 0 and pix.n == 3 and not pix.alpha and pix.stride == 3 * pix.width
    return meta, pix


def test_pair_by_number_real_editions_and_independent_visible_changes(tmp_path):
    source, other = tmp_path / "Draft.pdf", tmp_path / "Révision.pdf"
    original = field_notes(source)
    final = field_notes(other, revised=True)
    expected = "=DDDD=DDGG"
    with closing(pdfium.PdfDocument(original)) as a, closing(pdfium.PdfDocument(final)) as b:
        for i, code in enumerate(expected):
            with closing(a[i]) as left, closing(b[i]) as right:
                if code == "G":
                    assert (left.get_size(), left.get_rotation()) != (
                        right.get_size(),
                        right.get_rotation(),
                    )
                    continue
                with closing(left.render(scale=2)) as old, closing(right.render(scale=2)) as new:
                    assert (bytes(old.buffer) == bytes(new.buffer)) == (code == "=")
                if i == 5:
                    with closing(right.get_textpage()) as text:
                        assert "Invisible transcription" in text.get_text_range()
    progress = []
    with closing(Session(source)) as session:
        before = session.state()
        result = scan(session, other, lambda n, total: progress.append((n, total)))
        assert result == dict(
            working=10, selected=10, codes=expected, revision=0, stamp=list(stamp_at(other))
        )
        assert progress[0] == (0, 10) and progress[-1] == (10, 10)
        assert progress == sorted(progress) and all(total == 10 for _, total in progress)
        assert not show(session, other, result, 0)[0]["boxes"]
        assert show(session, other, result, 4)[0]["boxes"]
        show(session, other, result, 8)
        assert session.state() == before and not session.doc.is_dirty
        with other.open("r+b") as stream:
            assert stream.read() == final
    assert source.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("longer", ["W", "S"])
def test_unmatched_blank_sheets_are_not_equal_to_absent_sheets(tmp_path, longer):
    short, long = tmp_path / "One.pdf", tmp_path / "Three.pdf"
    with pdf.open() as doc:
        doc.new_page(width=240, height=160)
        doc.save(short)
        for _ in range(2):
            doc.new_page(width=240, height=160)
        doc.save(long)
    source, other = (long, short) if longer == "W" else (short, long)
    with closing(Session(source)) as session:
        result = scan(session, other)
        assert result["codes"] == "=" + longer * 2
        assert (result["working"], result["selected"]) == ((3, 1) if longer == "W" else (1, 3))
        data, _ = show(session, other, result, 2)
        assert (data["left"] == [0, 0]) == (longer == "S")
        assert (data["right"] == [0, 0]) == (longer == "W")


def test_unsupported_ink_or_oversized_page_cannot_count_as_equal(tmp_path):
    source = tmp_path / "Mixed.pdf"
    with pdf.open(stream=_ticket(True), filetype="pdf") as doc:
        doc.new_page(width=2_000_001, height=200)
        doc.new_page(width=180, height=120)
        doc.save(source)
    with closing(Session(source)) as session:
        result = scan(session, source)
        assert result["codes"] == "XX="
        for index in (0, 1):
            with pytest.raises(ValueError):
                show(session, source, result, index)


def test_working_appearance_includes_unsaved_mark_preserves_journal_and_redo(session, tmp_path):
    source = session.path
    original = source.read_bytes()
    first = scan(session, source)
    assert first["codes"] == "==="
    word = session.doc[1].get_text("words")[0]
    session.edit("highlight", 1, Event(), None, rects=[word[:4]])
    (record,) = tmp_path.rglob("*.dpapi")
    checkpoint, state = record.read_bytes(), session.state()
    marked = scan(session, source)
    assert marked["codes"] == "=D="
    assert show(session, source, marked, 1)[0]["boxes"]
    with pytest.raises(ValueError):
        show(session, source, first, 1)
    assert record.read_bytes() == checkpoint and session.state() == state
    session.edit("undo", 1, Event(), None)
    assert scan(session, source)["codes"] == "==="
    with pytest.raises(ValueError):
        show(session, source, marked, 1)
    with pytest.raises(ValueError):
        scan(session, source, revision=first["revision"])
    assert session.state()["redo"] and not record.exists() and source.read_bytes() == original


def test_preview_expires_after_same_size_same_mtime_rewrite(session, tmp_path):
    path = tmp_path / "Note.pdf"
    with pdf.open() as other:
        other.new_page(width=612, height=792).insert_text((32, 64), "Station 123")
        other.set_metadata(dict(title="DraftA"))
        other.save(path)
    result = scan(session, path)
    original, info = path.read_bytes(), path.stat()
    assert b"DraftA" in original
    sleep(0.04)
    path.write_bytes(original.replace(b"DraftA", b"DraftB"))
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    new = scan(session, path)
    assert new["codes"] == result["codes"] == "DWW"
    assert new["stamp"][:4] == result["stamp"][:4] and new["stamp"][4] != result["stamp"][4]
    with pytest.raises(ValueError):
        show(session, path, result, 0)
    show(session, path, new, 0)


def test_invalid_requests_including_plausible_but_wrong_category(session):
    path = session.path
    report = scan(session, path)
    valid = dict(path=str(path), revision=0, index=0, stamp=report["stamp"], code="=")
    for invalid in (False, 0.0, -1):
        with pytest.raises(ValueError):
            scan(session, path, revision=invalid)
    for bad in (
        dict(index=False),
        dict(index=0.0),
        dict(index=-1),
        dict(index=3),
        dict(code="D"),
        dict(code="W"),
        dict(code=""),
        dict(revision=False),
        dict(stamp=None),
        dict(stamp=report["stamp"][:4]),
        dict(stamp=[True] * 5),
    ):
        with pytest.raises(ValueError):
            compare.preview(session, Event(), **(valid | bad))


@pytest.mark.parametrize("contents", [None, b"", b"not a PDF"])
def test_missing_or_unreadable_selected_file(session, tmp_path, contents):
    path = tmp_path / "Not available.pdf"
    if contents is not None:
        path.write_bytes(contents)
    with pytest.raises((OSError, ValueError)):
        scan(session, path)
    if contents is not None:
        with path.open("r+b") as stream:
            assert stream.read() == contents


def test_two_unrestricted_copies_required(source, tmp_path):
    for name, options in (
        ("Restricted", dict(encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="fixture", permissions=0)),
        ("Prompt", dict(encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="fixture", user_pw="example")),
        ("Form", {}),
    ):
        selected = tmp_path / f"{name}.pdf"
        with pdf.open(source) as doc:
            if name == "Form":
                doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "<</Fields[]>>")
            doc.save(selected, **options)
        with closing(Session(source)) as working, pytest.raises(ValueError):
            scan(working, selected)
        if name != "Prompt":
            with closing(Session(selected)) as working, pytest.raises(ValueError):
                scan(working, source)
        with selected.open("r+b"):
            pass
    assert not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("align", [False, True])
def test_progress_cancellation_releases_selection_and_keeps_working_edit(session, tmp_path, align):
    selected = tmp_path / "Chosen.pdf"
    original = session.path.read_bytes()
    selected.write_bytes(original)
    session.edit("rotate", 0, Event(), None, angle=90)
    (journal,) = tmp_path.rglob("*.dpapi")
    saved = journal.read_bytes()
    cancel = Event()

    def stop_at_completion(done, total):
        with pytest.raises(OSError), selected.open("r+b"):
            pass
        if done == total:
            cancel.set()

    with pytest.raises(InterruptedError):
        scan(session, selected, stop_at_completion, cancel, align=align)
    with selected.open("r+b") as stream:
        assert stream.read() == original
    result = scan(session, selected, align=align)
    assert result["codes"] == "G=="
    with pytest.raises(InterruptedError):
        show(session, selected, result, 0, cancel)
    assert journal.read_bytes() == saved and session.state()["dirty"]
    assert session.path.read_bytes() == original


def test_metadata_only_copy_and_cancel_during_selected_page_render(session, tmp_path, monkeypatch):
    selected = tmp_path / "Renamed.pdf"
    with pdf.open(session.path) as doc:
        doc.set_metadata(dict(title="Revised title", author="Records team"))
        doc.save(selected, deflate=True)
    assert selected.read_bytes() != session.path.read_bytes()
    result = scan(session, selected)
    assert result["codes"] == "==="
    cancel = Event()
    draw = pdf.Page.get_pixmap

    def interrupt(page, **options):
        frame = draw(page, **options)
        if os.path.samefile(page.parent.name, selected):
            cancel.set()
        return frame

    with monkeypatch.context() as patch:
        patch.setattr(pdf.Page, "get_pixmap", interrupt)
        with pytest.raises(InterruptedError):
            show(session, selected, result, 0, cancel)
    with selected.open("r+b"):
        pass
    assert not show(session, selected, result, 0)[0]["boxes"]
    assert not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("align", [False, True])
def test_revision_changed_at_completion_discards_the_whole_result(session, align):
    def change(done, total):
        if done == total:
            session.edit("rotate", 0, Event(), None, angle=90)

    with pytest.raises(ValueError):
        scan(session, session.path, change, align=align)
    assert session.state()["dirty"]
    assert scan(session, session.path)["codes"] == "G=="
