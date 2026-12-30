"""Exercise the pinned MuPDF buffered output, including native callback errors."""

import io
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import snapshot, storage


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_large_copy_cross_reader_ocr(monkeypatch, tmp_path, angle):
    from core import engine
    from tests.ocr.targets import SAMPLES
    from tests.ocr.test_overlay import scan_pdf

    if not storage._protected_staging(tmp_path):
        pytest.skip("Requires protected staging")
    monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    source = tmp_path / "scan.pdf"
    original, _ = scan_pdf(SAMPLES["eng"], angle)
    source.write_bytes(original)
    dest = tmp_path / "searchable.pdf"
    with closing(engine.Session(source)) as session:
        session.edit("ocr_range", 0, Event(), lambda *_: None, last=0, language="eng")
        assert session._searchable_pages() == {0}
        with monkeypatch.context() as patch:
            # White space may differ, but a changed figure must stop publication.
            from pypdf import PageObject

            extract = PageObject.extract_text
            patch.setattr(
                PageObject, "extract_text", lambda page: extract(page).replace("7821", "782")
            )
            with pytest.raises(ValueError, match="OCR verification"):
                session.save(dest, Event())
        assert session.state()["dirty"] and not dest.exists()
        session.save(dest, Event())
    with pdf.open(dest) as check:
        assert check[0].rotation == angle
        assert check[0].get_text().split() == " ".join(SAMPLES["eng"]).split()
    assert source.read_bytes() == original


@pytest.mark.parametrize("fault", ["full", "short", "cancel", "position"])
def test_native_output_error_can_retry_same_document(source, fault):
    cancelled = Event()

    class Broken(io.BytesIO):
        def write(self, data):
            if fault == "full":
                raise OSError("disk full")
            if fault == "short":
                return super().write(data[:-1])
            return super().write(data)

        def tell(self):
            if fault == "position":
                raise OSError("invalid position")
            return super().tell()

    if fault == "cancel":
        cancelled.set()
    original = source.read_bytes()
    with pdf.open(source) as document:
        document[1].set_rotation(90)
        with pytest.raises(
            {
                "full": OSError,
                "short": OSError,
                "cancel": InterruptedError,
                "position": OSError,
            }[fault]
        ):
            snapshot.write(document, Broken(), cancelled)
        cancelled.clear()
        retry = io.BytesIO()
        snapshot.write(document, retry, cancelled)
        pages = PdfReader(retry, strict=True).pages
        assert len(pages) == 3
        assert [page.rotation for page in pages] == [0, 90, 0]
    assert source.read_bytes() == original


def test_interruption_between_writes_keeps_the_previous_checkpoint(
    session, source, monkeypatch, tmp_path
):
    if not storage._protected_staging(tmp_path):
        pytest.skip("This case needs a local NTFS volume.")
    original = source.read_bytes()
    destination = tmp_path / "output.pdf"
    session.edit("rotate", 0, Event(), lambda *_: None, angle=90)
    (journal,) = tmp_path.rglob("*.dpapi")
    checkpoint = journal.read_bytes()
    # A large uncompressed embedded payload crosses the 128 KiB boundary.
    payload = bytes(range(256)) * 4096
    page = session.doc[1]
    stream = session.doc.get_new_xref()
    session.doc.update_object(stream, "<<>>")
    session.doc.update_stream(stream, payload, compress=False)
    session.doc.xref_set_key(page.xref, "TestStream", f"{stream} 0 R")
    flag = Event()
    writes = []
    original_write = snapshot._Sink.write

    def interrupt_after_first(self, data):
        writes.append(len(data))
        result = original_write(self, data)
        flag.set()
        return result

    with monkeypatch.context() as patch:
        patch.setattr(snapshot._Sink, "write", interrupt_after_first)
        with pytest.raises(InterruptedError):
            session.save(destination, flag)
    assert len(writes) >= 2
    assert not destination.exists() and not list(tmp_path.glob(".pdf-work-*"))
    assert session.state()["dirty"]
    assert journal.read_bytes() == checkpoint
    assert source.read_bytes() == original
    session.save(destination, Event())
    with destination.open("rb") as file:
        check = PdfReader(file, strict=True)
        assert check.pages[0].rotation == 90
        assert check.pages[1]["/TestStream"].get_data() == payload
    assert not journal.exists()
    assert source.read_bytes() == original
