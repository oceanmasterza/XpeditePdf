"""Verify scratch retirement against synthetic checkpoints only."""

import json
import os
import shutil

import pytest

from tests.test_local_kit import REV, checkpoint
from tools import retire_copies
from tools.local_kit import _inventory
from tools.retire_copies import retire

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows checkpoints")


def copies(root, product="XpeditePdf"):
    source = checkpoint(root, product=product)
    dirs = [root / "build" / f"{label}-{REV}" / "dist" for label in ("preview", "repro")]
    for folder in dirs:
        shutil.copytree(source, folder)
    return source, *dirs


@pytest.mark.parametrize("product", ["XpeditePdf", "PDFSuite"])
def test_keep_release_logs_and_unrelated_files(tmp_path, product):
    source, first, other = copies(tmp_path, product)
    original = _inventory(source)
    extra = other / product / "notes.pdf"
    extra.write_bytes(b"keep")
    log = first.parent / "verify.log"
    log.write_bytes(b"keep")
    plan = retire(tmp_path, REV)
    assert plan[0] == len(original) * 2 and plan[1] > 0
    assert _inventory(first) == original
    assert retire(tmp_path, REV, apply=True) == plan
    assert retire(tmp_path, REV) == (0, 0)
    assert extra.read_bytes() == log.read_bytes() == b"keep"
    assert _inventory(source) == original


@pytest.mark.parametrize("damage", ["release", "changed", "linked"])
def test_preflight_stops_before_removing_any_copy(tmp_path, damage):
    source, first, other = copies(tmp_path)
    original = _inventory(first)
    path = other / "XpeditePdf" / "Reader.exe"
    if damage == "release":
        (source / "XpeditePdf-portable.zip").write_bytes(b"changed")
    elif damage == "linked":
        os.link(path, tmp_path / "also-used.exe")
    else:
        path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        retire(tmp_path, REV, apply=True)
    assert _inventory(first) == original and path.is_file()


def test_matching_intermediate_binaries_and_archive_only(tmp_path):
    release, first, second = copies(tmp_path)
    original = _inventory(release)
    retire(tmp_path, REV, apply=True)
    archive = f"XpeditePdf-source-{REV}.zip"
    shutil.copyfile(release / archive, first.parent / archive)
    for folder in (first, second):
        work = folder.parent / "build/suite"
        work.mkdir(parents=True)
        shutil.copyfile(release / "XpeditePdf/Reader.exe", work / "Reader.exe")
        (work / "Other.exe").write_bytes(b"preserve")
    assert retire(tmp_path, REV)[0] == 3
    (work / "Reader.exe").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed executable"):
        retire(tmp_path, REV, apply=True)
    assert (first.parent / archive).is_file()
    shutil.copyfile(release / "XpeditePdf/Reader.exe", work / "Reader.exe")
    assert retire(tmp_path, REV, apply=True)[0] == 3
    assert (work / "Other.exe").read_bytes() == b"preserve"
    assert _inventory(release) == original


def test_no_relative_revision(tmp_path):
    with pytest.raises(ValueError):
        retire(tmp_path, "../1234567", apply=True)


@pytest.mark.parametrize("product", ["XpeditePdf", "PDFSuite"])
def test_optional_pack_cleanup(tmp_path, monkeypatch, product):
    copies(tmp_path, product)
    kit = tmp_path / "build" / f"owner-local-{REV}"
    pack = kit / product / "_internal/translation/v1"
    (pack / "runtime").mkdir(parents=True)
    (pack / "runtime/lib.dll").write_bytes(b"library")
    (pack / "worker.py").write_bytes(b"worker")
    (kit / "local-checksums.json").write_text(json.dumps(_inventory(kit)), encoding="utf8")
    monkeypatch.setattr(retire_copies, "_translation_files", lambda p, suite: _inventory(p))
    first, other = [
        tmp_path / "build" / f"{label}-{REV}" / ".deps/translation/v1"
        for label in ("preview", "repro")
    ]
    for folder in (first, other):
        shutil.copytree(pack, folder)
    extra = first / "notes.txt"
    extra.write_bytes(b"keep")
    stream = str(other / "runtime") + ":extra"
    with open(stream, "wb") as out:
        out.write(b"keep")
    retire(tmp_path, REV, apply=True)
    assert _inventory(other) == _inventory(pack)
    assert retire(tmp_path, REV, test_packs=True) == (4, 26)
    (other / "worker.py").write_bytes(b"modified")
    with pytest.raises(ValueError, match="Changed test pack"):
        retire(tmp_path, REV, apply=True, test_packs=True)
    assert (first / "worker.py").exists()
    (other / "worker.py").write_bytes(b"worker")
    (pack / "worker.py").write_bytes(b"modified")
    with pytest.raises(ValueError, match="Owner kit changed"):
        retire(tmp_path, REV, apply=True, test_packs=True)
    (pack / "worker.py").write_bytes(b"worker")
    assert retire(tmp_path, REV, apply=True, test_packs=True) == (4, 26)
    assert not _inventory(other) and _inventory(first) == {"notes.txt": retire_copies.digest(extra)}
    with open(stream, "rb") as kept:
        assert kept.read() == b"keep"
    assert (pack / "worker.py").read_bytes() == b"worker"


@pytest.mark.parametrize("damage", ["release", "content", "stream", "busy"])
def test_change_after_planning_preserves_copy(tmp_path, damage):
    source, first, _ = copies(tmp_path)
    name = "XpeditePdf-portable.zip"
    path = first / name
    original = source / name
    stamp = retire_copies._stamp(tmp_path, path)
    expected = retire_copies.digest(original)
    args = tmp_path, path, original, stamp, expected
    if damage == "release":
        original.write_bytes(b"new")
    elif damage == "stream":
        with open(str(path) + ":extra", "wb") as stream:
            stream.write(b"keep")
        os.utime(path, ns=(stamp[3], stamp[3]))
    elif damage == "busy":
        with path.open("rb"), pytest.raises(PermissionError):
            retire_copies._remove(*args)
        assert path.is_file()
        return
    else:
        path.write_bytes(bytes(stamp[2]))
        os.utime(path, ns=(stamp[3], stamp[3]))
    with pytest.raises(ValueError, match="Additional streams" if damage == "stream" else "Changed"):
        retire_copies._remove(*args)
    assert path.is_file()
