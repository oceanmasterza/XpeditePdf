"""Abrupt loss of the single save worker, with no Python cleanup or UI acknowledgement."""

import ctypes
import multiprocessing
import os
from contextlib import closing, nullcontext
from pathlib import Path
from threading import Event

import pytest
from pypdf import PdfReader

from core import snapshot
from core.engine import Session

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Requires Windows DPAPI and leases")


def _ntfs(path):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    root = ctypes.create_unicode_buffer(32768)
    fs = ctypes.create_unicode_buffer(32)
    if not kernel.GetVolumePathNameW(str(path), root, len(root)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.GetVolumeInformationW(root, None, 0, None, None, None, fs, len(fs)):
        raise ctypes.WinError(ctypes.get_last_error())
    return fs.value == "NTFS" and kernel.GetDriveTypeW(root) == 3


def _save_until_crash(source, destination, phase, pipe):
    # Both the worker and the observer use the disposable fixture's profile.
    os.environ["LOCALAPPDATA"] = str(source.parent)
    session = Session(source)
    cancel = Event()
    hits = session.doc[0].search_for("library")
    assert len(hits) == 1
    session.edit("highlight", 0, cancel, lambda *_: None, rects=[list(hits[0])])
    session.edit("rotate", 1, cancel, lambda *_: None, angle=90)
    pipe.send_bytes(b"checkpointed")
    if not pipe.poll(20) or pipe.recv_bytes() != b"save":
        os._exit(80)

    method = ""

    def barrier(name):
        if phase == name:
            pipe.send_bytes(name.encode())
            pipe.send_bytes(method.encode())
            if pipe.poll(20) and pipe.recv_bytes() == b"crash":
                os._exit(42)
            os._exit(81)

    def wrap(publish):
        def call(staged, final, **kwargs):
            nonlocal method
            if Path(final) != destination:
                return publish(staged, final, **kwargs)
            method = publish.__name__
            barrier("before_publish")
            publish(staged, final, **kwargs)
            barrier("after_publish")

        return call

    def partial_save(document, filename, cancel):
        stream = filename if hasattr(filename, "write") else open(filename, "wb")
        stream.write(b"%PDF-1.7\nSynthetic unpublished page\n")
        stream.flush()
        barrier("mid_write")

    real_clear = session.journal.clear

    def clear():
        real_clear()
        barrier("after_clear")

    os.rename = wrap(os.rename)
    os.link = wrap(os.link)
    if phase == "mid_write":
        snapshot.write = partial_save
    session.journal.clear = clear
    session.save(destination, cancel)
    raise AssertionError("Save returned before reaching the crash barrier")


def _verify_copy(path):
    """Read the actual saved objects through a second PDF implementation."""
    with path.open("rb") as stream:
        reader = PdfReader(stream, strict=True)
        assert not reader.is_encrypted
        assert len(reader.pages) == 3
        for i, page in enumerate(reader.pages):
            assert page.rotation == (90 if i == 1 else 0)
            text = page.extract_text()
            assert f"Field report {i + 1}" in text and "The library is open today." in text
            annotations = [obj.get_object() for obj in page.get("/Annots", [])]
            if i == 0:
                (highlight,) = annotations
                assert highlight["/Subtype"] == "/Highlight"
                assert len(highlight["/QuadPoints"]) == 8
            else:
                assert not annotations
            if i == 1:
                assert len(page.images) == 1


def _expect(pipe, value):
    assert pipe.poll(20), f"Save worker failed to signal {value!r}"
    assert pipe.recv_bytes() == value


@pytest.mark.parametrize("phase", ["mid_write", "before_publish", "after_publish", "after_clear"])
def test_save_interrupted_at_publication(source, tmp_path, phase):
    original = source.read_bytes()
    destination = tmp_path / "verified.pdf"
    published = phase in ("after_publish", "after_clear")
    folder = tmp_path / "PDFToRuleThemAll" / "Recovery"
    ctx = multiprocessing.get_context("spawn")
    local, remote = ctx.Pipe()
    child = ctx.Process(target=_save_until_crash, args=(source, destination, phase, remote))
    child.start()
    remote.close()
    try:
        _expect(local, b"checkpointed")
        (journal,) = folder.glob("*.dpapi")
        payload = journal.read_bytes()
        assert payload and not destination.exists()
        with closing(Session(source)) as other:
            assert not other.journal.scan()
        local.send_bytes(b"save")
        _expect(local, phase.encode())
        method = local.recv_bytes().decode()
        assert (destination in tmp_path.iterdir()) == published
        assert journal.exists() == (phase != "after_clear")
        local.send_bytes(b"crash")
        child.join(10)
        assert child.exitcode == 42
    finally:
        local.close()
        if child.is_alive():
            child.terminate()
            child.join(5)
        child.close()

    assert source.read_bytes() == original
    assert not list(folder.glob("*.lock"))
    assert not list(folder.glob("*.tmp"))
    assert destination.exists() == published
    if published:
        _verify_copy(destination)
    # Empty work directories are harmless. Catch staging files at any depth.
    residue = [
        p.relative_to(tmp_path)
        for p in tmp_path.rglob("*")
        if p.is_file() and p not in (source, destination, journal)
    ]
    with closing(Session(source)) as reopened:
        choices = reopened.journal.scan()
        if phase == "after_clear":
            assert not choices and not journal.exists()
        else:
            assert journal.read_bytes() == payload
            (item,) = choices
            assert not item["changed"]
            assert reopened.recover(item["id"], Event())["dirty"]
            restored = tmp_path / "restored.pdf"
            assert not reopened.save(restored, Event())["dirty"]
            _verify_copy(restored)
    assert not list(folder.glob("*.dpapi"))
    assert source.read_bytes() == original
    if _ntfs(tmp_path):
        assert not residue, f"Plaintext staging file survived {phase}: {residue}"
        if phase != "mid_write":
            assert method == "link"


@pytest.mark.parametrize("native", [False, True], ids=["fallback", "protected"])
@pytest.mark.parametrize("fault", ["cancel", "io", "race"])
def test_final_flush_failure_never_overwrites_or_loses_recovery(
    session, source, tmp_path, monkeypatch, native, fault
):
    from core import storage

    if native and not storage._protected_staging(tmp_path):
        pytest.skip("Requires fixed NTFS for delete-on-close")
    if not native:
        monkeypatch.setattr(storage, "_protected_staging", lambda _: False)
    before = source.read_bytes()
    dest = tmp_path / "copy.pdf"
    cancel = Event()
    session.edit("rotate", 1, cancel, lambda *_: None, angle=90)
    (journal,) = tmp_path.rglob("*.dpapi")
    payload = journal.read_bytes()
    real = os.fsync

    def inject(fd):
        if fault == "io":
            raise OSError("No space left")
        real(fd)
        if fault == "cancel":
            cancel.set()
        else:
            dest.write_bytes(b"unrelated")

    monkeypatch.setattr(os, "fsync", inject)
    expected = {"cancel": InterruptedError, "race": FileExistsError, "io": OSError}
    with pytest.raises(expected[fault]):
        session.save(dest, cancel)
    if fault == "race":
        assert dest.read_bytes() == b"unrelated"
    else:
        assert not dest.exists()
    assert journal.read_bytes() == payload
    assert session.state()["dirty"]
    assert source.read_bytes() == before
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("replaced", [False, True])
def test_protected_cleanup_preserves_unexpected_entries(tmp_path, replaced):
    from core.storage import _protected_staging, publish_pdf

    if not _protected_staging(tmp_path):
        pytest.skip("Requires fixed NTFS for delete-on-close")
    dest = tmp_path / "copy.pdf"
    with pytest.raises(OSError, match="changed") if replaced else nullcontext():
        with publish_pdf(dest, lambda: None) as temp:
            temp.write(b"checked")
            path = Path(temp.name)
            if replaced:
                path.rename(path.with_suffix(".old"))
                extra = path
            else:
                extra = path.with_suffix(".unrelated")
            extra.write_bytes(b"unexpected")
    assert extra.read_bytes() == b"unexpected"
    if replaced:
        assert not dest.exists()
    else:
        assert dest.read_bytes() == b"checked"
