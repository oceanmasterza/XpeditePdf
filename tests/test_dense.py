"""Tiny controls only. The 10 GiB generator is never invoked at full scale here."""

import hashlib
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from benchmarks import dense
from benchmarks.dense_verify import verify_pdf
from core.engine import Session


def test_dense_size_and_markers():
    assert dense.PAGE_COUNT * dense.IMAGE_BYTES >= 10 * 1024**3
    assert len({dense.marker(i) for i in range(1280)}) == 1280


def test_three_sheets_roundtrip_and_repeat(tmp_path):
    with TemporaryDirectory(dir=tmp_path) as folder:
        path = Path(folder) / "tiny.pdf"
        progress = []
        result = dense.make_pdf(path, 3, lambda n, total: progress.append((n, total)))
        assert progress == [(i, 3) for i in range(4)]
        assert result["allocated"] >= result["bytes"] > 3 * dense.IMAGE_BYTES
        with path.open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == result["sha256"]
            stream.seek(result["xref"])
            assert stream.readline() == b"13 0 obj\n"
            assert b"/W [1 8 2]" in stream.readline()
        with (
            path.open("rb") as stream,
            PdfReader(stream, strict=True) as independent,
            pdf.open(path) as doc,
            pdfium.PdfDocument(path) as reference,
        ):
            assert not doc.is_repaired and len(doc) == len(independent.pages) == len(reference) == 3
            for index, page in enumerate(doc):
                title = f"Field report ID{index + 1:06d}"
                assert page.get_text().strip() == title and page.search_for(title)
                sheet = independent.pages[index]
                assert sheet.extract_text().strip() == title
                image = sheet["/Resources"]["/XObject"]["/Im0"]
                assert "/Filter" not in image
                pixels = image.get_data()
                assert len(pixels) == 1536 * 1920 * 3
                marker = dense.marker(index)
                for x, y in ((704, 896), (768, 960), (832, 1024)):
                    start = 3 * (y * 1536 + x)
                    assert tuple(pixels[start : start + 3]) == marker
                pixmap = page.get_pixmap()
                assert (pixmap.width, pixmap.height) == (576, 720)
                assert pixmap.pixel(288, 360) == marker
                bitmap = reference[index].render(scale=1)
                assert bitmap.to_pil().getpixel((288, 360)) == marker
        path.unlink()
        assert dense.make_pdf(path, 3)["sha256"] == result["sha256"]


def test_exclusive_creation_low_space_and_cancellation(tmp_path, monkeypatch):
    path = tmp_path / "tiny.pdf"
    path.write_bytes(b"do not replace")
    with pytest.raises(FileExistsError):
        dense.make_pdf(path, 3)
    assert path.read_bytes() == b"do not replace"
    path.unlink()

    def cancel(*args):
        raise InterruptedError

    with pytest.raises(InterruptedError):
        dense.make_pdf(path, 3, cancel)
    assert not path.exists()
    monkeypatch.setattr(dense.shutil, "disk_usage", lambda _: SimpleNamespace(free=1024**3))
    with pytest.raises(OSError, match="free space"):
        dense.make_pdf(path, 3)
    assert not path.exists()


def test_structure_verifier_rejects_wrong_data(tmp_path):
    path = tmp_path / "control.pdf"
    info = dense.make_pdf(path, 2)
    checked = verify_pdf(path, 2)
    assert checked["unique_markers"] == 2
    assert checked["xref_offset"] == info["xref"]
    with path.open("rb+") as stream:
        header = f"/Length {dense.IMAGE_BYTES} >>\nstream\n".encode()
        for part, delta in ((b"ID000002", 7), (header, len(header) + 3 * (960 * 1536 + 768))):
            stream.seek(0)
            start = stream.read().rindex(part)
            offset = start + delta
            stream.seek(offset)
            value = stream.read(1)
            stream.seek(offset)
            stream.write(b"X")
            stream.flush()
            with pytest.raises(ValueError):
                verify_pdf(path, 2)
            stream.seek(offset)
            stream.write(value)
            stream.flush()
    assert verify_pdf(path, 2) == checked


def test_guarded_first_and_repeated_matches(tmp_path, monkeypatch):
    from core import search_images

    path = tmp_path / "control.pdf"
    info = dense.make_pdf(path, 3)
    accepted = []
    original = search_images.text_only

    def capture(*args):
        value = original(*args)
        accepted.append(value is not None)
        return value

    monkeypatch.setattr(search_images, "text_only", capture)
    with closing(Session(path)) as session:

        def find(term, **kwargs):
            return session.find(0, term, 1, Event(), lambda *_: None, **kwargs)

        assert find("ID000003")["index"] == 2
        assert accepted == [True] * 3
        assert find("report", all_pages=True)["pages"] == [0, 1, 2]
        assert accepted == [True] * 6
        assert find("missing") == dict(hits=[])
        assert accepted == [True] * 6
        monkeypatch.setattr(search_images, "_run", lambda *_: False)
        # One exact page list is still valid after an ordinary Find miss.
        assert find("report", all_pages=True)["pages"] == [0, 1, 2]
        assert accepted == [True] * 6
        # A different positive query must revisit every candidate even if
        # the low-memory device now refuses to interpret the page.
        assert find("Field", all_pages=True)["pages"] == [0, 1, 2]
        assert accepted == [True] * 6 + [False] * 3
        assert find("report", all_pages=True)["pages"] == [0, 1, 2]
        assert accepted == [True] * 6 + [False] * 6
        assert not session.state()["dirty"]
    with path.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == info["sha256"]
