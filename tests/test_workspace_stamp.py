"""Windows workspace identity checks on synthetic originals only."""

import ctypes
import os
from contextlib import closing
from time import sleep

import pymupdf as pdf
import pytest

from core import workspace_stamp as workspace
from core.engine import Session
from core.storage import identity, lock_source

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows FILE_BASIC_INFO")


def test_basic_info_layout_and_shared_session_handle(source):
    assert ctypes.sizeof(workspace._BasicInfo) == 40
    assert workspace._BasicInfo.ChangeTime.offset == 24
    assert workspace._BasicInfo.FileAttributes.offset == 32
    with closing(Session(source)) as session:
        session.lock.seek(3)
        expected = workspace.stamp(session.lock, source)
        assert len(expected) == 5 and expected[:4] == identity(source) == session.stamp
        assert type(expected[4]) is int and 0 < expected[4] < 2**63
        assert workspace.stamp_at(source) == expected
        assert session.doc[0].get_text()
        assert workspace.stamp(session.lock, session.path) == expected
        assert session.lock.tell() == 3
    assert workspace.stamp_at(source) == expected
    with source.open("r+b"):
        pass


def _pdf(text):
    with pdf.open() as document:
        document.new_page().insert_text((35, 72), text)
        return document.tobytes(no_new_id=True)


def test_changed_contents_same_volume_file_id_size_and_mtime(tmp_path):
    path = tmp_path / "Résumé.pdf"
    original, revised = _pdf("Invoice 123"), _pdf("Invoice 987")
    assert len(original) == len(revised) and original != revised
    path.write_bytes(original)
    info = path.stat()
    before = workspace.stamp_at(path)
    sleep(0.04)  # Separate writes on systems with a coarse clock tick.
    path.write_bytes(revised)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    after = workspace.stamp_at(path)
    assert before[:4] == identity(path) == after[:4]
    assert before[4] != after[4]
    with closing(Session(path)) as current:
        assert current.doc[0].get_text().strip() == "Invoice 987"
        assert workspace.stamp(current.lock, path) == after


def test_same_size_same_time_wrong_file_and_closed_handle_are_refused(source, tmp_path):
    other = tmp_path / "other.pdf"
    other.write_bytes(source.read_bytes())
    info = source.stat()
    os.utime(other, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert identity(source)[2:] == identity(other)[2:]
    with lock_source(source) as held:
        with pytest.raises(OSError) as exc:
            workspace.stamp(held, other)
        assert str(other) not in str(exc.value)
        assert not held.closed
    with pytest.raises(OSError):
        workspace.stamp(held, source)
    with pytest.raises(OSError):
        workspace.stamp_at(tmp_path / "missing.pdf")


@pytest.mark.parametrize("mode", ["unavailable", "zero", "negative", "changed", "write_time"])
def test_uncertain_metadata_fails_closed_and_releases_temporary_lock(source, monkeypatch, mode):
    actual = workspace._query
    calls = 0

    def uncertain(native, kind, data, size):
        nonlocal calls
        calls += 1
        if mode == "unavailable":
            return False
        assert actual(native, kind, data, size)
        result = ctypes.cast(data, ctypes.POINTER(workspace._BasicInfo)).contents
        if mode == "zero":
            result.ChangeTime = 0
        if mode == "negative":
            result.ChangeTime = -1
        if mode == "changed" and calls == 2:
            result.ChangeTime += 1
        if mode == "write_time":
            result.LastWriteTime += 1
        return True

    monkeypatch.setattr(workspace, "_query", uncertain)
    with pytest.raises(OSError) as exc:
        workspace.stamp_at(source)
    assert source.name not in str(exc.value)
    with source.open("r+b"):
        pass
