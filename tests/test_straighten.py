"""Exercise scan review, recovery and writer faults beyond the native page tests."""

from contextlib import closing
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import engine, recovery, snapshot, stream_check
from core.engine import Session
from core.ocr import OcrCancelled, OcrError, straighten
from tests.test_deskew_ocr import invoice


@pytest.fixture
def scan(tmp_path):
    path = tmp_path / "Scanned invoice.pdf"
    path.write_bytes(invoice("spa", -360, 300)[0])
    return path


def edit(session, kind="deskew", index=0, **options):
    if kind == "deskew":
        options.setdefault("clockwise", 364)
    return session.edit(kind, index, Event(), lambda *_: None, **options)


def image(page):
    [ref] = page["/Resources"]["/XObject"].values()
    return ref.get_object()._data


def test_recovery_and_further_page_edits(scan, tmp_path):
    original = scan.read_bytes()
    with closing(Session(scan)) as session:
        edit(session)
        edit(session, "rotate", angle=90)
        edit(session, "duplicate")
        edit(session, "crop_page", 1, margins=[100] * 4)
        edit(session, "move", 1, target=0)
        edit(session, "undo")
        edit(session, "redo")
        before = [page.get_pixmap().samples for page in session.doc]
    target = tmp_path / "Reviewed.pdf"
    with closing(Session(scan)) as session:
        [entry] = session.journal.scan()
        session.recover(entry["id"], Event())
        assert [page.get_pixmap().samples for page in session.doc] == before
        session.save(target, Event())
        assert not session.journal.scan()
        edit(session, "delete", 1)
        edit(session, "duplicate")
        session.save(tmp_path / "One scan twice.pdf", Event())
    with (
        closing(PdfReader(scan, strict=True)) as source,
        closing(PdfReader(target, strict=True)) as result,
    ):
        assert len(result.pages) == 2
        assert result.pages[0].cropbox != result.pages[1].cropbox
        for page in result.pages:
            assert page.rotation == 90
            assert image(page) == image(source.pages[0])
            # fullcopy_page may coalesce streams. The drawing operators must match.
            commands = page.get_contents().operations
            assert [name for _, name in commands] == [b"q", b"cm", b"q", b"cm", b"Do", b"Q", b"Q"]
            assert float(commands[1][0][1]) == pytest.approx(-0.05831584)
        assert (
            result.pages[0].get_contents().operations == result.pages[1].get_contents().operations
        )
    assert scan.read_bytes() == original


@pytest.mark.parametrize("step", range(4))
def test_cancel_even_at_final_progress(scan, step):
    cancel = Event()
    before = scan.read_bytes()

    def progress(n, total):
        assert total == 3
        if n == step:
            cancel.set()

    with closing(Session(scan)) as session:
        with pytest.raises(OcrCancelled):
            straighten.inspect(session, 0, 0, cancel, progress)
        assert not session.doc.is_dirty and not session.past and not session.journal.scan()
    assert scan.read_bytes() == before


@pytest.mark.parametrize("value", [0, True, False, 501, -501, 1.5, None, "-88"])
def test_invalid_correction_rejected_before_edit_or_replay(scan, value):
    with closing(Session(scan)) as session:
        with pytest.raises(ValueError):
            edit(session, clockwise=value)
        for decode in (True, False):
            with pytest.raises(ValueError):
                recovery._ops([dict(kind="deskew", page=0, clockwise=value)], decode=decode)
        assert not session.doc.is_dirty and not session.past and not session.journal.scan()


def test_reject_stale_review_or_second_correction(scan, monkeypatch):
    with closing(Session(scan)) as session:

        def check(index=0, revision=0):
            return straighten.inspect(session, index, revision, Event(), lambda *_: None)

        for index, revision in [(True, 0), (1, 0), (-1, 0), (0, False), (0, 1)]:
            with pytest.raises(ValueError):
                check(index, revision)
        with monkeypatch.context() as patch:
            patch.setattr(session, "reason", "Read only")
            with pytest.raises(OcrError, match="Read only"):
                check()
        with monkeypatch.context() as patch:
            patch.setattr(straighten, "monotonic", iter((0, 30)).__next__)
            with pytest.raises(OcrError, match="timed out"):
                check()
        data, preview = check()
        assert data["paper"] == [300, 216] and data["clockwise"] == 364
        assert preview.width * preview.height <= 2_000_000
        assert not session.doc.is_dirty
        edit(session)
        with pytest.raises(ValueError, match="changed"):
            check()
        with pytest.raises(ValueError):
            check(revision=1)
        with pytest.raises(ValueError):
            edit(session)
        assert len(session.past) == 1 and session.revision == 1
        edit(session, "undo")
        edit(session, clockwise=-5)
        assert not session.future


def damage(doc, change):
    page = doc[0]
    head, body, tail = page.get_contents()
    img = page.get_images()[0][0]
    if change == "image":
        payload = doc.xref_stream_raw(img)
        before = doc.xref_get_key(img, "Filter")[1]
        doc.update_stream(img, bytes(len(payload)), compress=False)
        doc.xref_set_key(img, "Filter", before)
    elif change == "profile":
        m = pdf.mupdf
        ref = m.pdf_new_indirect(pdf._as_pdf_document(doc), img, 0)
        profile = m.pdf_array_get(m.pdf_dict_gets(ref, "ColorSpace"), 1)
        assert m.pdf_is_stream(profile)
        doc.update_stream(m.pdf_to_num(profile), b"damaged")
    elif change == "decode":
        doc.xref_set_key(img, "Decode", "[1 0 1 0 1 0]")
    elif change == "width":
        doc.xref_set_key(img, "Width", "5")
    elif change == "filter":
        doc.xref_set_key(img, "Filter", "/ASCIIHexDecode")
    elif change == "crop":
        page.set_cropbox(pdf.Rect(10, 10, 290, 190))
    elif change == "resources":
        doc.xref_set_key(page.xref, "Resources", "<<>>")
    elif change == "contents":
        doc.xref_set_key(page.xref, "Contents", f"[{tail} 0 R {body} 0 R {head} 0 R]")
    else:
        assert change == "angle"
        doc.update_stream(head, b"q 1 0 0 1 0 0 cm\n")


@pytest.mark.parametrize("large", [False, True])
@pytest.mark.parametrize(
    "change",
    ["image", "profile", "decode", "filter", "width", "crop", "resources", "contents", "angle"],
)
def test_copy_blocked_before_publication_and_retriable(scan, tmp_path, monkeypatch, change, large):
    source = scan.read_bytes()
    if large:
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    write = snapshot.write

    def fault(doc, target, cancel):
        write(doc, target, cancel)
        if isinstance(target, Path):
            raw = target.read_bytes()
        else:
            target.seek(0)
            raw = target.read()
        with pdf.open(stream=raw) as staged:
            damage(staged, change)
            changed = staged.tobytes(no_new_id=True)
        if isinstance(target, Path):
            target.write_bytes(changed)
        else:
            target.seek(0)
            target.write(changed)
            target.truncate()

    output = tmp_path / "Corrected.pdf"
    with closing(Session(scan)) as session:
        edit(session)
        [journal] = tmp_path.rglob("*.dpapi")
        before = journal.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(snapshot, "write", fault)
            with pytest.raises(ValueError, match="Straightened scan verification failed"):
                session.save(output, Event())
        assert not output.exists() and not list(tmp_path.glob(".pdf-work-*"))
        assert session.state()["dirty"] and journal.read_bytes() == before
        session.save(output, Event())
    assert output.exists() and scan.read_bytes() == source


def test_duplicate_survivor_checked_after_deletion_and_cancel(scan, tmp_path, monkeypatch):
    with closing(Session(scan)) as session:
        edit(session)
        edit(session, "duplicate")
        edit(session, "delete", 0)
        output = tmp_path / "Only copy.pdf"
        cancel = Event()
        raw = stream_check.raw

        def stop(*args):
            cancel.set()
            return raw(*args)

        with monkeypatch.context() as patch:
            patch.setattr(stream_check, "raw", stop)
            with pytest.raises(InterruptedError):
                session.save(output, cancel)
        assert not output.exists() and session.state()["dirty"]
        session.save(output, Event())


@pytest.mark.parametrize("kind", ["crop_page", "deskew"])
@pytest.mark.parametrize("setting", ["Filter", "DecodeParms"])
def test_nested_indirect_program_parameters(scan, kind, setting):
    from zlib import compress

    from core import deskew, deskew_verify, page_crop

    with pdf.open(scan) as doc:
        program = doc[0].get_contents()[0]
        data = doc.xref_stream(program)
        doc.update_stream(program, compress(data), compress=False)
        child = doc.get_new_xref()
        if setting == "Filter":
            doc.update_object(child, "/FlateDecode")
            doc.xref_set_key(program, "Filter", f"[{child} 0 R]")
            change = "/ASCIIHexDecode"
        else:
            doc.update_object(child, "1")
            doc.xref_set_key(program, "Filter", "/FlateDecode")
            doc.xref_set_key(
                program, "DecodeParms", f"<< /Columns {len(data)} /Predictor {child} 0 R >>"
            )
            change = "2"
        source = doc.tobytes()
    with pdf.open(stream=source) as doc:
        op = dict(kind=kind, page=0)
        if kind == "deskew":
            op.update(clockwise=364)
            deskew.apply(doc[0], op, Event())
            verify = deskew_verify.verify
        else:
            op.update(margins=[100] * 4)
            page_crop.apply(doc, op, Event())
            verify = page_crop.verify
        with pdf.open(stream=doc.tobytes()) as stage:
            verify(doc, stage, [op], Event())
            stage.update_object(child, change)
            modified = stage.tobytes()
        with pdf.open(stream=modified) as result:
            assert doc.xref_stream_raw(program) == result.xref_stream_raw(program)
            with pytest.raises(ValueError, match="verification failed"):
                verify(doc, result, [op], Event())
