"""Reclaim duplicated Windows checkpoint outputs after testing, retaining dist/REV."""

import argparse
import hashlib
import json
import os
import re
import stat
from pathlib import Path

from core.storage import lock_source
from tools.local_kit import ROOT, _inventory, _release, _translation_files, check_folder, digest


def _check(root, path):
    path.relative_to(root)
    if path.resolve(strict=True) != path:
        raise ValueError(path)
    for entry in (path, *path.parents):
        if entry == root:
            return
        if entry.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(entry)
    raise ValueError(path)


def _stamp(root, path):
    _check(root, path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(path)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _remove(root, path, original, stamp, expected):
    """Keep the original read-locked and delete only the verified Windows handle."""
    import ctypes
    import msvcrt
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    _check(root, original)
    with lock_source(original) as kept:
        if hashlib.file_digest(kept, "sha256").hexdigest() != expected:
            raise ValueError(f"Changed release: {original}")
        if _stamp(root, path) != stamp:
            raise ValueError(f"Changed copy: {path}")
        # GENERIC_READ | DELETE, exclusive, OPEN_EXISTING, OPEN_REPARSE_POINT
        handle = create(str(path), 0x80010000, 0, None, 3, 0x00200000, None)
        if handle == w.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except Exception:
            kernel.CloseHandle(w.HANDLE(handle))
            raise
        with os.fdopen(fd, "rb") as copy:
            info = os.fstat(fd)
            if (
                info.st_dev,
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
            ) != stamp or info.st_nlink != 1:
                raise ValueError(f"Replaced copy: {path}")
            if hashlib.file_digest(copy, "sha256").hexdigest() != expected:
                raise ValueError(f"Changed copy content: {path}")
            # FileStreamInfo. A nonzero NextEntryOffset indicates another NTFS stream.
            streams = ctypes.create_string_buffer(4096)
            if not kernel.GetFileInformationByHandleEx(w.HANDLE(handle), 7, streams, len(streams)):
                raise ctypes.WinError(ctypes.get_last_error())
            if streams.raw[:4] != bytes(4):
                raise ValueError(f"Additional streams: {path}")
            disposition = w.BOOLEAN(1)
            if not kernel.SetFileInformationByHandle(
                w.HANDLE(handle), 4, ctypes.byref(disposition), ctypes.sizeof(disposition)
            ):
                raise ctypes.WinError(ctypes.get_last_error())


def _pack_plan(root, revision, suite):
    kit = root / "build" / f"owner-local-{revision}"
    _check(root, kit)
    inventory = _inventory(kit)
    inventory.pop("local-checksums.json")
    if inventory != json.loads((kit / "local-checksums.json").read_bytes()):
        raise ValueError("Owner kit changed")
    source = kit / suite.name / "_internal/translation/v1"
    _check(root, source)
    files = _translation_files(source, suite)
    plan = []
    for prefix in ("preview", "repro"):
        folder = root / "build" / f"{prefix}-{revision}" / ".deps/translation/v1"
        if not os.path.lexists(folder):
            continue
        _check(root, folder)
        for name, expected in files.items():
            path = folder / name
            if not os.path.lexists(path):
                continue
            stamp = _stamp(root, path)
            if digest(path) != expected:
                raise ValueError(f"Changed test pack: {path}")
            plan.append((path, source / name, stamp, expected))
    # Leave directories intact. NTFS directories can carry named streams too.
    return plan


def retire(root, revision, *, apply=False, test_packs=False):
    if os.name != "nt" or not re.fullmatch("[a-f0-9]{7,40}", revision):
        raise ValueError("Expected a Windows checkpoint revision")
    root = root.resolve(strict=True)
    release = root / "dist" / revision
    _check(root, release)
    hashes = _inventory(release)
    suite, samples = _release(release, revision)
    check_folder(suite)
    archive = f"{suite.name}-source-{revision}.zip"
    archives = {
        f"{suite.name}-Setup.exe",
        f"{suite.name}-portable.zip",
        samples.name,
        archive,
        "SHA256SUMS.txt",
    }
    plan = []
    for prefix in ("preview", "repro"):
        tree = root / "build" / f"{prefix}-{revision}"
        folder = tree / "dist"
        # PyInstaller also retains the complete pre-COLLECT executables.
        # Limit this to the shipped entry points and the exact git archive.
        for name in ("Reader.exe", "Editor.exe", "Batch.exe"):
            key = str(Path(suite.name) / name)
            path = tree / "build" / "suite" / name
            if key in hashes and os.path.lexists(path):
                stamp = _stamp(root, path)
                if digest(path) != hashes[key]:
                    raise ValueError(f"Changed executable: {path}")
                plan.append((path, release / key, stamp, hashes[key]))
        path = tree / archive
        if prefix == "preview" and os.path.lexists(path):
            stamp = _stamp(root, path)
            if digest(path) != hashes[archive]:
                raise ValueError(f"Changed source archive: {path}")
            plan.append((path, release / archive, stamp, hashes[archive]))
        if not os.path.lexists(folder):
            continue
        _check(root, folder)
        for name, expected in hashes.items():
            if name not in archives and Path(name).parts[0] != suite.name:
                continue
            path = folder / name
            if not os.path.lexists(path):
                continue
            stamp = _stamp(root, path)
            if digest(path) != expected:
                raise ValueError(f"Changed checkpoint copy: {path}")
            plan.append((path, release / name, stamp, expected))
    if test_packs:
        plan.extend(_pack_plan(root, revision, suite))
    if apply:
        for item in plan:
            _remove(root, *item)
    return len(plan), sum(item[2][2] for item in plan)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument(
        "--test-packs", action="store_true", help="Include staged translation copies"
    )
    parser.add_argument("--apply", action="store_true", help="Remove verified copies")
    args = parser.parse_args()
    count, size = retire(ROOT, args.revision, apply=args.apply, test_packs=args.test_packs)
    print("Removed" if args.apply else "Would remove", count, "files,", size, "bytes")


if __name__ == "__main__":
    main()
