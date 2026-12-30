"""Windows source reads through the pinned MuPDF stream and an isolated fault build."""

import os
from ctypes import wintypes as w

import psutil
import pymupdf as pdf
import pytest

from core import stage, storage
from tests.test_held_pdf import exclusive_byte

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows source cursor")
DATA = bytes(range(251)) * 533  # Non-repeating window boundaries and a partial final fill.


@pytest.fixture
def path(tmp_path):
    if not storage._protected_staging(tmp_path):
        pytest.skip("Fixed NTFS required")
    original = tmp_path / "Original — cursor.pdf"
    original.write_bytes(DATA)
    yield original
    # Even a live traceback holding a native alias must not retain a sharing lock.
    with original.open("r+b") as file:
        assert file.read() == DATA


@pytest.fixture(scope="module")
def adapter(tmp_path_factory):
    from tools import build_stage

    kernel, _ = stage._check_runtime()
    folder = tmp_path_factory.mktemp("source-adapter").resolve()
    dll = build_stage.compile_stage(folder, inject=True)
    library = stage._bind(kernel, dll, build_stage.digest(dll))
    library.configure.argtypes = (w.DWORD, w.DWORD)
    library.configure.restype = w.DWORD
    library.counter.argtypes = (w.DWORD,)
    library.counter.restype = w.DWORD
    return library


@pytest.fixture
def injected(adapter, monkeypatch):
    monkeypatch.setattr(stage, "_library", lambda: adapter)
    assert adapter.configure(0, 0) == 0
    yield adapter
    adapter.configure(0, 0)


def test_four_kib_source_window_and_independent_file_position(path, injected):
    with storage.lock_source(path) as file:
        file.seek(37)
        with stage._cursor(file, source=True) as stream:
            assert stream.fz_peek_byte() == DATA[0]
            assert stream.fz_tell() == 0 and injected.counter(0) == 1
            for position in (4010, 0, 4095):
                stream.fz_seek(position, os.SEEK_SET)
                assert stream.fz_read_byte() == DATA[position]
                assert injected.counter(0) == 1
            stream.fz_seek(-3, os.SEEK_CUR)
            assert stream.fz_tell() == 4093
            assert stream.fz_read_byte() == DATA[4093] and injected.counter(0) == 1
            stream.fz_seek(4096, os.SEEK_SET)
            assert stream.fz_read_byte() == DATA[4096] and injected.counter(0) == 2
            stream.fz_seek(4095, os.SEEK_SET)
            assert stream.fz_read_byte() == DATA[4095] and injected.counter(0) == 3
            stage.check_source(stream)
        assert file.tell() == 37 and file.read(5) == DATA[37:42]
        with pytest.raises(PermissionError), path.open("r+b"):
            pytest.fail("Closing the cursor released the original lock")


def test_production_noncontiguous_reads_eof_and_return(path):
    with storage.lock_source(path) as file, stage._cursor(file, source=True) as stream:
        for offset in (9002, 13095, 13097, 13098, 71234, 222, len(DATA) - 3):
            stream.fz_seek(offset, os.SEEK_SET)
            assert stream.fz_tell() == offset
            assert bytes(stream.fz_read_byte() for _ in range(3)) == DATA[offset : offset + 3]
            stage.check_source(stream)
        assert stream.fz_read_byte() == -1
        for offset in (len(DATA), (1 << 33) + 9):
            stream.fz_seek(offset, os.SEEK_SET)
            assert stream.fz_tell() == offset and stream.fz_read_byte() == -1
            stage.check_source(stream)
        stream.fz_seek(-1, os.SEEK_END)
        assert stream.fz_read_byte() == DATA[-1] and stream.fz_read_byte() == -1
        stream.fz_seek(0, os.SEEK_SET)
        assert stream.fz_read_byte() == DATA[0]
        stage.check_source(stream)


def _check_failure(stream, winerror):
    with pytest.raises(OSError) as caught:
        stage.check_source(stream)
    assert caught.value.winerror == winerror


@pytest.mark.parametrize("fault,code", [("read", 30), ("seek", 25)])
@pytest.mark.parametrize("cancel", [False, True])
def test_poisoned_window_survives_retry_and_cancellation(path, injected, fault, code, cancel):
    with storage.lock_source(path) as file, pytest.raises(OSError) as caught:
        with stage._cursor(file, source=True) as stream:
            assert stream.fz_read_byte() == DATA[0]
            alias = pdf.mupdf.FzStream(stream)
            alias.fz_seek(17, os.SEEK_SET)
            assert alias.fz_read_byte() == DATA[17]
            assert injected.counter(0) == 1
            if fault == "read":
                injected.configure(1, 0)
                stream.fz_seek(4096, os.SEEK_SET)
                assert stream.fz_read_byte() == -1  # MuPDF reports apparent EOF.
            else:
                injected.configure(0, 1)
                with pytest.raises(pdf.mupdf.FzErrorBase):
                    stream.fz_seek(17, os.SEEK_SET)
            assert injected.counter(2) == 1
            assert alias.fz_read_byte() == -1
            _check_failure(stream, code)
            injected.configure(0, 0)
            with pytest.raises(pdf.mupdf.FzErrorBase):
                alias.fz_seek(0, os.SEEK_SET)
            assert injected.counter(0) == injected.counter(1) == 0
            _check_failure(alias, code)
            if cancel:
                raise InterruptedError("Cancel after I/O failure")
    assert caught.value.winerror == code
    if cancel:
        assert isinstance(caught.value.__context__, InterruptedError)
    _check_failure(alias, 6)  # The native reference survives, but the handle is detached.


def test_real_locked_byte_poison_and_fresh_reopen(path):
    with storage.lock_source(path) as file:
        with pytest.raises(OSError) as caught, stage._cursor(file, source=True) as stream:
            with exclusive_byte(file):
                assert stream.fz_read_byte() == -1
            _check_failure(stream, 33)
            with pytest.raises(pdf.mupdf.FzErrorBase):
                stream.fz_seek(0, os.SEEK_SET)
        assert caught.value.winerror == 33
        with stage._cursor(file, source=True) as fresh:
            assert fresh.fz_read_byte() == DATA[0]
            stage.check_source(fresh)


def test_source_rejects_writable_handle_and_empty_file(path, tmp_path):
    with path.open("r+b") as writer, pytest.raises(OSError) as caught:
        with stage._cursor(writer, source=True):
            pytest.fail("Source cursor allowed a concurrent writer")
    assert caught.value.winerror == 32
    empty = tmp_path / "empty.pdf"
    empty.touch()
    with storage.lock_source(empty) as file, pytest.raises(OSError) as caught:
        with stage._cursor(file, source=True):
            pytest.fail("Empty source opened")
    assert caught.value.winerror == 38
    # Close must be immediate on the error path, including when a traceback survives.
    with empty.open("r+b") as writer:
        assert writer.read() == b""


def test_native_document_reference_outlives_source_cursor(source):
    original = source.read_bytes()
    with storage.lock_source(source) as file:
        with stage._cursor(file, source=True) as stream:
            native = pdf.mupdf.fz_open_document_with_stream("pdf", stream)
            assert native.fz_count_pages() == 3
            stage.check_source(stream)
        _check_failure(stream, 6)
        del stream
        with pytest.raises(PermissionError), source.open("r+b"):
            pytest.fail("Released the source before the lock owner closed")
    with source.open("r+b") as fresh:
        assert native and fresh.read() == original


def test_cancelled_source_detaches_with_delayed_aliases(path):
    aliases = []
    proc = psutil.Process()
    with storage.lock_source(path) as file:
        with stage._cursor(file, source=True) as warm:
            stage.check_source(warm)
        initial = proc.num_handles()
        for _ in range(48):
            with pytest.raises(InterruptedError), stage._cursor(file, source=True) as stream:
                assert stream.fz_read_byte() == DATA[0]
                aliases.append(pdf.mupdf.FzStream(stream))
                raise InterruptedError("Cancel clean stream")
        # Allow incidental process-wide handle activity during the suite.
        assert proc.num_handles() <= initial + 2
        for alias in aliases:
            _check_failure(alias, 6)
            assert alias.fz_read_byte() == -1
            with pytest.raises(pdf.mupdf.FzErrorBase):
                alias.fz_seek(0, os.SEEK_SET)
    with path.open("r+b") as original:
        assert original.read() == DATA


def test_output_stage_retains_large_fills_and_rereads_after_seek(tmp_path, injected):
    with (tmp_path / "staged.pdf").open("x+b") as file:
        file.write(DATA)
        with stage._cursor(file) as stream:
            _check_failure(stream, 87)  # A staging stream is never a source cursor.
            assert stream.fz_read_byte() == DATA[0]
            assert stream.fz_available(1) == 65535
            stream.fz_seek(1, os.SEEK_SET)
            assert stream.fz_read_byte() == DATA[1]
            assert injected.counter(0) == 2
