"""Real Windows errors and lifetime checks on generated private files only."""

import ctypes
import os
from contextlib import contextmanager
from ctypes import wintypes as w
from threading import Event

import pymupdf as pdf
import pytest

from core import split, stage, storage
from core.export import execute

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows held PDF stream")


@pytest.fixture
def target(tmp_path):
    if not storage._protected_staging(tmp_path):
        pytest.skip("Fixed NTFS required")
    path = tmp_path / "Extracted.pdf"
    yield path
    assert not list(tmp_path.glob(".pdf-work-*"))


def emit(session, path, cancel=None):
    execute(
        "export", session, cancel or Event(), lambda *_: None, first=0, last=2, fmt="pdf", path=path
    )


@contextmanager
def exclusive_byte(file):
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    args = (w.HANDLE(msvcrt.get_osfhandle(file.fileno())), 0, 0, 1, 0)
    if not kernel.LockFile(*args):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        if not kernel.UnlockFile(*args):
            raise ctypes.WinError(ctypes.get_last_error())


def test_cursor_crosses_buffers_and_seeks_beyond_4gb(target):
    data = bytes(range(251)) * 700
    with storage.publish_pdf(target, lambda: None) as out:
        out.write(data)
        with stage._cursor(out) as stream:
            for offset in (65534, 65536, 131071, 0, 131070, len(data) - 1):
                stream.fz_seek(offset, os.SEEK_SET)
                assert stream.fz_tell() == offset
                assert stream.fz_read_byte() == data[offset]
            assert stream.fz_read_byte() == -1
            stream.fz_seek((1 << 33) + 7, os.SEEK_SET)
            assert stream.fz_tell() == (1 << 33) + 7 and stream.fz_read_byte() == -1
            stream.fz_seek(-5, os.SEEK_END)
            assert stream.fz_read_byte() == data[-5]
        assert out.tell() == len(data)
    assert target.read_bytes() == data


@pytest.mark.parametrize("failure", ["read", "seek", "append", "truncate", "cancel"])
def test_first_cursor_error_survives_successful_retry(target, source, failure):
    with pytest.raises(OSError) as caught, storage.publish_pdf(target, lambda: None) as out:
        out.write(source.read_bytes())
        with stage._cursor(out) as stream:
            if failure == "seek":
                with pytest.raises(pdf.mupdf.FzErrorBase):
                    stream.fz_seek(-1, os.SEEK_SET)
            elif failure in ("read", "cancel"):
                with exclusive_byte(out):
                    assert stream.fz_read_byte() == -1
            else:
                assert stream.fz_read_byte() == ord("%")
                if failure == "append":
                    out.write(b"extra")
                else:
                    out.truncate(100)
                out.flush()
                stream.fz_seek(0, os.SEEK_SET)
                assert stream.fz_read_byte() == -1
            if failure in ("read", "seek", "cancel"):
                stream.fz_seek(0, os.SEEK_SET)
                assert stream.fz_read_byte() == ord("%")
            if failure == "cancel":
                raise InterruptedError("explicit cancellation")
    if failure == "cancel":
        assert isinstance(caught.value, InterruptedError)
    else:
        assert (
            caught.value.winerror
            == {"read": 33, "seek": 131, "append": 38, "truncate": 38}[failure]
        )
    # Keep both the stream alias and traceback alive through cleanup.
    assert caught.value.__traceback__ and stream and not target.exists()


def test_document_alias_retained_after_cancel(target, source):
    with (
        pytest.raises(InterruptedError) as caught,
        storage.publish_pdf(target, lambda: None) as out,
    ):
        out.write(source.read_bytes())
        with stage.reopen(out) as doc:
            alias = doc.this
            assert doc[1].rotation == 0
            raise InterruptedError()
    assert caught.value.__traceback__ and alias and not target.exists()


def test_repaired_or_malformed_held_pdf_cannot_publish(target):
    with pytest.raises((OSError, ValueError)), storage.publish_pdf(target, lambda: None) as out:
        out.write(b"%PDF-1.7\nNo cross reference or pages.\n")
        with stage.reopen(out):
            pytest.fail("Accepted an unreadable stage")
    assert not target.exists()


@pytest.mark.parametrize("fault", ["engine", "abi", "digest", "missing", "version"])
def test_reject_incompatible_adapter_before_copy(target, session, monkeypatch, fault):
    from pathlib import Path

    stage._library.cache_clear()
    if fault == "engine":
        monkeypatch.setitem(stage.RUNTIME, "mupdfcpp64.dll", "0" * 64)
    elif fault == "version":
        monkeypatch.setattr(pdf, "VersionBind", "unknown")
    elif fault == "abi":
        monkeypatch.setattr(stage, "ABI", 0)
    elif fault == "missing":
        monkeypatch.setattr(stage, "__file__", str(target.parent / "core/stage.py"))
    else:
        monkeypatch.setattr(stage, "ADAPTER", "0" * 64)
    monkeypatch.setattr(
        split, "copy_range", lambda *_: pytest.fail("Grafted pages before checking")
    )
    with pytest.raises(RuntimeError, match="PDF export"):
        emit(session, target)
    assert not target.exists() and not list(Path(target.parent).glob(".pdf-work-*"))


@pytest.mark.parametrize("when", [1, 2, 3, 4])
def test_cancel_while_comparing_held_pages(target, session, source, monkeypatch, when):
    original = source.read_bytes()
    before = session.state()
    cancel = Event()
    native = split._signature
    calls = 0

    def interrupt(page):
        nonlocal calls
        calls += 1
        if calls == when:
            cancel.set()
        return native(page)

    monkeypatch.setattr(split, "_signature", interrupt)
    with pytest.raises(InterruptedError):
        emit(session, target, cancel)
    assert not target.exists() and source.read_bytes() == original and session.state() == before


def test_bad_comparison_prevents_publication(target, session, monkeypatch):
    original = split._signature

    def mismatch(page):
        return (*original(page), page.parent is session.doc)

    monkeypatch.setattr(split, "_signature", mismatch)
    with pytest.raises(ValueError, match="changed during export"):
        emit(session, target)
    assert not target.exists()
