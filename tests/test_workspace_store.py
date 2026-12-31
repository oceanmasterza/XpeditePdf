"""Explicit workspace operations on generated PDFs and isolated Windows profiles."""

import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from core import workspace_store as store
from core.engine import Session
from core.recovery import _dpapi
from core.storage import identity
from core.workspace_store import WorkspaceError, exclusive

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows file handles and user DPAPI")


def view(index=0):
    return dict(
        path=r"C:\Generated\Inspection [A] — café 报告.pdf",
        stamp=[1, 2**126, 4531, 1_785_123_456_123_456_789, 133_812_345_678_900_000],
        count=5,
        index=index,
        flow=bool(index % 2),
        anchor=[[0.625, 0.5], [1, 1]],
        zoom=4 / 3,
    )


def snapshot():
    return dict(
        schema="reader.workspace.v1",
        window=1,
        windows=[
            dict(tab=1, tabs=[view(0), view(1), view(2)]),
            dict(tab=0, tabs=[view(3)]),
            dict(tab=1, tabs=[view(1), view(4)]),
        ],
    )


@pytest.fixture
def directory(tmp_path):
    assert os.environ["LOCALAPPDATA"] == str(tmp_path)
    return tmp_path / "PDFToRuleThemAll/Workspace"


def test_explicit_roundtrip_keeps_independent_views_and_never_opens_paths(directory, monkeypatch):
    doc = snapshot()
    assert store.validate(doc) is doc and not directory.exists()
    tab = doc["windows"][0]["tabs"][0]
    assert store.validate_view(tab) is tab
    # Saved paths are just data here. No case normalization, resolve or drive query.
    volume = store._volume

    def profile_only(path):
        assert path == directory.parent.parent
        return volume(path)

    monkeypatch.setattr(store, "_volume", profile_only)
    monkeypatch.setattr(Path, "resolve", lambda *a, **kw: pytest.fail("Resolved a recorded path"))
    monkeypatch.setattr(store, "check_local", lambda *a: pytest.fail("Touched a PDF"))
    with exclusive() as slot:
        assert not slot.exists()
        with pytest.raises(WorkspaceError):
            slot.restore()
        slot.save(doc)
        assert slot.exists()
    (saved,) = directory.iterdir()
    protected = saved.read_bytes()
    assert "Inspection" not in saved.name
    for encoding in ("utf-8", "utf-16-le"):
        assert "Inspection".encode(encoding) not in protected
    assert json.loads(_dpapi(protected, decrypt=True)) == doc
    with exclusive() as other:
        assert other.restore() == doc
        doc["window"] = 2
        other.save(doc)
        assert other.restore() == doc
    assert list(directory.iterdir()) == [saved]


def test_duplicate_paths_and_active_fallback_are_per_view():
    doc = snapshot()
    kept = store.filtered(doc, lambda tab: tab["index"] in (0, 2, 1))
    assert kept == dict(
        schema=store.SCHEMA,
        window=1,
        windows=[dict(tab=1, tabs=[view(0), view(1), view(2)]), dict(tab=0, tabs=[view(1)])],
    )
    kept = store.filtered(doc, lambda tab: tab["index"] in (0, 2))
    assert kept["window"] == 0 and kept["windows"] == [dict(tab=1, tabs=[view(0), view(2)])]
    assert store.filtered(doc, lambda tab: False) is None
    assert snapshot() == doc


@pytest.mark.parametrize(
    "bad",
    [
        dict(password="unused"),
        dict(path=None),
        dict(path="\ud800"),
        dict(flow=1),
        dict(index=5),
        dict(index=-1),
        dict(index=True),
        dict(count=0),
        dict(count=2**31),
        dict(stamp=[1, 2, 3]),
        dict(stamp=[1, 2, 3, 4]),
        dict(stamp=[1, 2, 3, 4, 0]),
        dict(stamp=[1, 2, 3, 4, 2**63]),
        dict(stamp=[1, 2, 3, -1, 1]),
        dict(stamp=[1, False, 2, 3, 4]),
        dict(stamp=[1, 2**128, 2, 3, 4]),
        dict(zoom=0),
        dict(zoom=float("inf")),
        dict(zoom=6.668),
        dict(zoom=True),
        dict(zoom=10**1000),
        dict(anchor=[[0, float("nan")], [0, 1]]),
        dict(anchor=[[0, 1.01], [0, 1]]),
        dict(anchor=[[0, 0], [False, 1]]),
        dict(anchor=[0, 0]),
    ],
)
def test_strict_views(bad):
    tab = view() | bad
    with pytest.raises(WorkspaceError):
        store.validate_view(tab)
    with pytest.raises(WorkspaceError):
        store.validate(dict(snapshot(), window=0, windows=[dict(tab=0, tabs=[tab])]))


def test_snapshot_limits_before_protection(monkeypatch):
    group = dict(tab=7, tabs=[view()] * 8)
    maximum = dict(snapshot(), window=15, windows=[group] * 16)
    assert store.validate(maximum) is maximum
    too_long = dict(view(), path="C:\\" + ("文" * 200 + "\\") * 4 + "x.pdf")
    assert store.validate_view(too_long) is too_long
    invalid = [
        None,
        {},
        dict(snapshot(), schema="reader.workspace.v2"),
        dict(snapshot(), window=True),
        dict(snapshot(), windows=[]),
        dict(snapshot(), window=3),
        dict(snapshot(), search="x"),
        dict(snapshot(), windows=[dict(tab=0, tabs=[])]),
        dict(snapshot(), windows=[dict(tab=1, tabs=[view()])] * 2),
        dict(maximum, windows=[group] * 17),
        dict(snapshot(), windows=[dict(tab=0, tabs=[view()] * n) for n in (64, 65)]),
        dict(snapshot(), windows=[dict(tab=0, tabs=[too_long] * 64)] * 2),
    ]
    monkeypatch.setattr(store, "_dpapi", lambda *a: pytest.fail("Protected invalid input"))
    with exclusive() as slot:
        for doc in invalid:
            with pytest.raises(WorkspaceError):
                store.validate(doc)
            with pytest.raises(WorkspaceError):
                slot.save(doc)
        assert not slot.exists()


def test_invalid_raw_paths_never_reach_windows(monkeypatch):
    monkeypatch.setattr(store, "_volume", lambda *a: pytest.fail("Unexpected drive query"))
    assert store.allowed_path(r"c:\x\report.PDF")
    for path in (
        None,
        "",
        b"bad",
        r"\\host\share\test.pdf",
        r"\\?\C:\test.pdf",
        r"\\.\C:\test.pdf",
        "file:///C:/test.pdf",
        "C:/test.pdf",
        r"C:\..\a.pdf",
        r"C:\A\.\b.pdf",
        r"C:\a.pdf:b.pdf",
        r"C:\LPT1.pdf",
        r"C:\test. \b.pdf",
        r"C:\x\\b.pdf",
        r"C:relative.pdf",
        "C:\\bad\0.pdf",
        "C:\\bad\n.pdf",
        "C:\\bad\udfff.pdf",
        r"C:\x.pdf.exe",
        "C:\\" + "🎯" * 510 + ".pdf",
    ):
        assert not store.allowed_path(path)
        with pytest.raises(WorkspaceError):
            store.check_local(path)


@pytest.mark.parametrize("attributes", [0x400, 0x1000, 0x40000, 0x400000, 0xFFFFFFFF])
def test_decline_unavailable_or_redirected_components_before_open(monkeypatch, source, attributes):
    class Volume:
        def GetFileAttributesW(self, path):
            return attributes

        def CreateFileW(self, *args):
            pytest.fail("Requested access to a redirected or unavailable file")

    monkeypatch.setattr(store, "_volume", lambda path: Volume())
    with pytest.raises(WorkspaceError):
        store.check_local(source)


def test_parent_rename_already_blocked_before_file_is_open(tmp_path, source, monkeypatch):
    nested = tmp_path / "generated"
    nested.mkdir()
    path = nested / source.name
    path.write_bytes(source.read_bytes())
    pin = store._pin
    observed = []

    def check(stack, system, component, *, directory):
        if not directory:
            with pytest.raises(PermissionError):
                nested.rename(nested.with_name("other"))
            observed.append(component)
        pin(stack, system, component, directory=directory)

    monkeypatch.setattr(store, "_pin", check)
    assert store.check_local(path) == path and observed == [path]
    nested.rename(nested.with_name("other"))


def test_hold_preserves_drive_spelling_and_holds_source_and_ancestors(source):
    original = source.read_bytes()
    nested = source.parent / "generated"
    nested.mkdir()
    path = nested / source.name
    path.write_bytes(original)
    name = path.drive.lower() + str(path)[2:]
    assert str(store.check_local(name)) == name
    with store.hold_local(name) as checked:
        assert str(checked) == name
        with pytest.raises(PermissionError), path.open("r+b"):
            pytest.fail("A concurrent writer opened the held PDF")
        with pytest.raises(PermissionError):
            nested.rename(nested.with_name("other"))
        with closing(Session(checked)) as opened:
            assert opened.stamp == identity(path)
    with path.open("r+b"):
        pass
    assert path.read_bytes() == original
    nested.rename(nested.with_name("other"))
    with pytest.raises(WorkspaceError) as rejected:
        store.check_local(path)
    assert source.name not in str(rejected.value)


def test_junction_rejected_before_any_access_below_redirect(source, tmp_path, monkeypatch):
    import _winapi

    other = tmp_path / "other"
    other.mkdir()
    (other / source.name).write_bytes(source.read_bytes())
    redirect = tmp_path / "redirect"
    _winapi.CreateJunction(str(other), str(redirect))
    try:
        with pytest.raises(WorkspaceError):
            store.check_local(redirect / source.name)
        monkeypatch.setenv("LOCALAPPDATA", str(redirect))
        with pytest.raises(WorkspaceError), exclusive():
            pytest.fail("Accepted a redirected workspace profile")
        assert not (other / "PDFToRuleThemAll").exists()
    finally:
        redirect.rmdir()


def test_exclusive_lifetime_and_independent_caller_errors(directory):
    with exclusive() as slot:
        with pytest.raises(WorkspaceError, match="Another workspace"), exclusive():
            pytest.fail("Accepted overlapping operations")
        slot.save(snapshot())
    with pytest.raises(WorkspaceError):
        slot.forget()
    with pytest.raises(OSError, match="caller"), exclusive():
        raise OSError("caller")
    with exclusive() as slot:
        assert slot.restore() == snapshot()
    assert len(list(directory.iterdir())) == 1


def test_failed_publish_and_abrupt_exit_preserve_previous_record(directory, monkeypatch):
    original = snapshot()
    with exclusive() as slot:
        slot.save(original)
        with monkeypatch.context() as patch:

            def fail(*args):
                raise OSError("Private failure name")

            patch.setattr(os, "replace", fail)
            with pytest.raises(WorkspaceError) as caught:
                slot.save(dict(original, window=0))
            assert "Private" not in str(caught.value) and caught.value.__context__ is None
            assert not (directory / "saving-v1.bin").exists()
        assert slot.restore() == original
    script = """
import os
from core.workspace_store import exclusive
with exclusive() as slot:
    doc = slot.restore()
    doc["window"] = 2
    os.replace = lambda *_: os._exit(19)
    slot.save(doc)
"""
    proc = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=15,
    )
    assert proc.returncode == 19
    assert len(list(directory.iterdir())) == 2
    assert all(b"Inspection" not in p.read_bytes() for p in directory.iterdir())
    with exclusive() as slot:
        assert slot.exists() and slot.restore() == original
        slot.save(dict(original, window=0))
        assert slot.restore()["window"] == 0
    assert len(list(directory.iterdir())) == 1


def test_bound_reads_and_forget_without_decrypting(directory, monkeypatch):
    with exclusive() as slot:
        slot.save(snapshot())
    (saved,) = directory.iterdir()
    marker = directory / "unrelated.keep"
    marker.write_bytes(b"unrelated")
    recovery = directory.parent / "Recovery"
    recovery.mkdir()
    journal = recovery / "other.dpapi"
    journal.write_bytes(b"retained")
    duplicate = json.dumps(snapshot()).replace('{"schema"', '{"window": 1, "schema"', 1)
    with exclusive() as slot:
        for malformed in (
            b"not valid",
            b"[" * 1000,
            b"\xff",
            duplicate.encode(),
            b" " * (store.MAX_JSON + 1),
        ):
            saved.write_bytes(_dpapi(malformed))
            with pytest.raises(WorkspaceError):
                slot.restore()
        saved.write_bytes(b"bad protected file")
        with pytest.raises(WorkspaceError):
            slot.restore()
        stage = directory / "saving-v1.bin"
        stage.write_bytes(saved.read_bytes())
        saved.write_bytes(bytes(store._MAX_SLOT + 1))
        monkeypatch.setattr(store, "_dpapi", lambda *a, **k: pytest.fail("Unexpected decryption"))
        with pytest.raises(WorkspaceError):
            slot.restore()
        saved.unlink()
        assert slot.exists()
        with pytest.raises(WorkspaceError):
            slot.restore()
        saved.write_bytes(b"unreadable")
        slot.forget()
        slot.forget()
        assert not slot.exists()
    assert list(directory.iterdir()) == [marker]
    assert marker.read_bytes() == b"unrelated" and journal.read_bytes() == b"retained"


@pytest.mark.parametrize("name", ["saved-v1.bin", "saving-v1.bin"])
def test_reject_hardlinked_records_before_modification(source, directory, name):
    original = source.read_bytes()
    with exclusive() as slot:
        alias = directory / name
        alias.hardlink_to(source)
        with pytest.raises(WorkspaceError):
            slot.save(snapshot())
        with pytest.raises(WorkspaceError):
            slot.forget()
        assert alias.samefile(source)
    assert source.read_bytes() == original


@pytest.mark.parametrize("release", [True, False])
def test_import_directory_contention(tmp_path, monkeypatch, release):
    import ctypes

    ancestor = tmp_path / "pinned"
    folder = ancestor / "busy"
    folder.mkdir(parents=True)
    path = folder / "private.html"
    path.write_bytes(b"local document")
    system = store._volume(path)
    # A real directory handle with DELETE access conflicts with the importer's
    # no-delete sharing policy. No file or directory is marked for deletion.
    handle = system.CreateFileW(str(folder), 0x10000, 7, None, 3, 0x02000000, None)
    assert handle != ctypes.c_void_p(-1).value
    waits = []
    visits = []
    volume = store._volume

    def visit(source):
        visits.append(source)
        return volume(source)

    def wait(delay):
        nonlocal handle
        waits.append(delay)
        if release:
            assert system.CloseHandle(handle)
            handle = None
            # Even the already pinned parents must be free while waiting.
            moved = ancestor.rename(tmp_path / "temporary")
            moved.rename(ancestor)

    monkeypatch.setattr(store, "_volume", visit)
    monkeypatch.setattr(store, "sleep", wait)
    try:
        if release:
            with store.read_local(path) as stream:
                assert stream.read() == b"local document"
                with pytest.raises(PermissionError):
                    ancestor.rename(tmp_path / "other")
            assert waits == [0.01]
        else:
            with pytest.raises(OSError) as failure, store.read_local(path):
                pytest.fail("Read through an active directory conflict")
            assert failure.value.winerror == 32
            assert str(path.parent) not in str(failure.value)
            assert waits == [0.01, 0.03, 0.06]
        assert visits == [path] * (len(waits) + 1)
    finally:
        if handle is not None:
            system.CloseHandle(handle)
    ancestor.rename(tmp_path / "released")


def test_import_does_not_retry_missing_directory_or_busy_source(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "sleep", lambda _: pytest.fail("Unexpected retry"))
    path = tmp_path / "missing" / "private.html"
    with pytest.raises(FileNotFoundError) as failure, store.read_local(path):
        pytest.fail("Unexpected import")
    assert failure.value.winerror in (2, 3)
    path.parent.mkdir()
    path.write_bytes(b"held")
    with path.open("r+b"), pytest.raises(OSError) as failure, store.read_local(path):
        pytest.fail("Unexpected import")
    assert failure.value.winerror == 32
