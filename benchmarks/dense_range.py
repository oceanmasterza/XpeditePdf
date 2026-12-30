"""One protected extraction of survey sheets 1011â€“1280 with a 4 GiB hard limit.

Run from the repository root. No path or document arguments are accepted.
The only allowed source is the generated, verified P05 survey. Keep JSON
evidence. Delete only this run's independently verified output after success.
"""

import ctypes
import hashlib
import json
import multiprocessing
import os
import shutil
import stat
import sys
import tempfile
import traceback
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event
from time import perf_counter, process_time

import psutil

from benchmarks.dense import PAGE_COUNT, allocated
from benchmarks.large import ROOT
from benchmarks.verify_dense_copy import require

from .verify_dense_range import verify_dense_range

SIZE = 11_325_223_166
EXPECTED = "f810d982b72f946e5e5124dbe4af61271f2d6feec1880586ebf6d88fdb1d7a63"
FIRST, LAST = 1010, 1280
MIB, GIB = 2**20, 2**30
LIMIT = 4 * GIB
OUTPUT = "Range.pdf"


def _record(path, **values):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(values, stream, indent=2)
        stream.write("\n")


def _identity(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink]


def _regular(path):
    info = path.lstat()
    require(
        path == path.resolve(strict=True)
        and stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and not info.st_file_attributes
        & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_SPARSE_FILE),
        "Expected a regular, fully allocated file without aliases",
    )
    return _identity(info)


def _survey():
    # Accept exactly one local generated survey and verify its provenance
    # before passing its path to either the engine or the verifier.
    base = ROOT / "build/fixtures"
    require(base.resolve(strict=True) == base, "Unexpected fixture parent")
    found = [p for p in base.glob("dense-*/survey.pdf") if p.lstat().st_size == SIZE]
    require(len(found) == 1, "Expected one generated full-size P05 survey")
    return found[0]


def _fixture(source):
    identity = _regular(source)
    metadata = json.loads(source.with_name("created.json").read_text(encoding="utf-8"))
    require(
        metadata["file_id"] == identity[1]
        and metadata["bytes"] == identity[2] == SIZE
        and metadata["count"] == PAGE_COUNT == LAST
        and metadata["sha256"] == EXPECTED
        and metadata["allocated"] == allocated(source) >= SIZE,
        "The survey does not match its creation record",
    )
    return identity


def _hash_held(file, path, identity):
    require(_identity(os.fstat(file.fileno())) == identity, "Held file identity changed")
    file.seek(0)
    checksum = hashlib.file_digest(file, "sha256").hexdigest()
    require(_regular(path) == identity, "Path identity changed")
    return checksum


def _source_hash(file, identity, source):
    require(_hash_held(file, source, identity) == EXPECTED, "Source SHA-256 mismatch")
    return EXPECTED


@contextmanager
def _job(child):
    """Bound process commit on the actual spawned process handle before releasing its gate."""
    from core import windows_job as win

    handle = win._create(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = win._ExtendedLimits()
        process_memory = 0x0100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
        limits.BasicLimitInformation.LimitFlags = win._KILL_ON_JOB_CLOSE | process_memory
        limits.ProcessMemoryLimit = LIMIT
        if not win._set(
            handle,
            win._EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(limits),
            ctypes.sizeof(limits),
        ) or not win._assign(handle, child.sentinel):
            raise ctypes.WinError(ctypes.get_last_error())
        yield
    finally:
        win._release(handle)


def _worker(folder, identity, gate, source):
    """Set profile before importing the production document engine."""
    try:
        if not gate.wait(20):
            raise TimeoutError("No process memory limit confirmation")
        profile = folder / "profile"
        profile.mkdir()
        for key in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
            os.environ[key] = str(profile)
        from core import export, storage
        from core.engine import Session

        dest = folder / OUTPUT
        require(_regular(source) == identity, "Child source identity mismatch")
        require(storage._protected_staging(folder), "Expected fixed NTFS staging")
        require(not os.path.lexists(dest), "Output already exists")
        process = psutil.Process()
        milestones = []
        stages = []
        with closing(Session(source)) as session:
            require(len(session.doc) == PAGE_COUNT, "Unexpected source count")
            require(_identity(os.fstat(session.lock.fileno())) == identity, "Wrong lock")

            def progress(done, total):
                require(0 <= done <= total == LAST - FIRST, "Invalid progress")
                mem = process.memory_info()
                milestones.append(
                    dict(
                        pages=done,
                        elapsed_ms=(perf_counter() - start) * 1000,
                        private_mib=mem.private / MIB,
                        working_set_mib=mem.rss / MIB,
                    )
                )

            def activity(phase, amount, pages):
                if phase == "write":
                    require(pages == 0 and 0 < amount < 2**63, "Unexpected byte count")
                    require(not stages or stages[-1]["phase"] == "write", "Late write")
                else:
                    require(phase == "check" and pages == LAST - FIRST, "Bad verification header")
                    require(0 <= amount <= pages, "Bad verification progress")
                    require(stages and (stages[-1]["phase"] == "check" or amount == 0), "Bad stage")
                if stages and stages[-1]["phase"] == phase:
                    require(stages[-1]["amount"] < amount, "Non-increasing progress")
                stages.append(
                    dict(phase=phase, amount=amount, elapsed_ms=(perf_counter() - start) * 1000)
                )

            before = process.memory_info()
            cpu, start = process_time(), perf_counter()
            result = export.execute(
                "export",
                session,
                Event(),
                progress,
                path=str(dest),
                fmt="pdf",
                pdf_activity=activity,
                first=FIRST,
                last=LAST,
            )
            duration, cpu_time = perf_counter() - start, process_time() - cpu
            after = process.memory_info()
            session.unchanged()
            require(not session.doc.is_dirty and not session.doc.is_repaired, "Source changed")
            require(result["pages"] == LAST - FIRST, "Wrong result")
            require(
                milestones[0]["pages"] == 0 and milestones[-1]["pages"] == LAST - FIRST,
                "Missing progress endpoint",
            )
        require(bool(stages) and stages[0]["phase"] == "write", "No byte progress")
        require(
            stages[-1]["phase"] == "check" and stages[-1]["amount"] == LAST - FIRST,
            "Checks not complete",
        )
        _record(
            folder / "child.json",
            pid=os.getpid(),
            engine_root=str(Path(export.__file__).resolve().parent),
            output_id=_regular(dest),
            source_id=identity,
            pages=result["pages"],
            export_ms=duration * 1000,
            cpu_ms=cpu_time * 1000,
            private_before_mib=before.private / MIB,
            private_after_mib=after.private / MIB,
            peak_private_mib=after.peak_pagefile / MIB,
            peak_working_set_mib=after.peak_wset / MIB,
            progress=milestones,
            activity=stages,
        )
    except BaseException:
        _record(folder / "child-error.json", traceback=traceback.format_exc())
        raise


def _spawn(folder, identity, source):
    ctx = multiprocessing.get_context("spawn")
    gate = ctx.Event()
    with closing(ctx.Process(target=_worker, args=(folder, identity, gate, source))) as worker:
        worker.start()
        try:
            with _job(worker):
                gate.set()
                worker.join(180)
                if worker.is_alive():
                    raise TimeoutError("Export child exceeded 180 seconds")
                require(worker.exitcode == 0, f"Export child failed with {worker.exitcode}")
        finally:
            if worker.is_alive():
                worker.kill()
                worker.join()
    row = json.loads((folder / "child.json").read_text(encoding="utf-8"))
    require(row["source_id"] == identity, "Mismatched source id")
    require(row["peak_private_mib"] <= LIMIT / MIB, "Process exceeded commit limit")
    return row


def _verify(folder, identity, output_id, source):
    from core.storage import lock_source

    dest = folder / OUTPUT
    require(not list(folder.glob(".pdf-work-*")), "Publication residue")
    require(_regular(dest) == output_id and output_id[:2] != identity[:2], "Foreign output")
    with lock_source(dest) as copy:
        physical = allocated(dest)
        require(physical >= output_id[2] > 2 * GIB, "Expected a physical output over 2 GiB")
        checksum = _hash_held(copy, dest, output_id)
        checks = verify_dense_range(source, dest, FIRST, LAST)
        require(
            checks["source"]["objects_at_or_above_10b"]
            and checks["output"]["objects_at_or_above_2gib"]
            and len(checks["raw_images"]) == LAST - FIRST,
            "Incomplete high-offset verification",
        )
        _record(folder / "verified.json", **checks, sha256=checksum, allocated=physical)
    return dict(
        **checks["output"],
        allocated=physical,
        sha256=checksum,
        images_checked=len(checks["raw_images"]),
        source_objects_over_10b=checks["source"]["objects_at_or_above_10b"],
    )


def run():
    """Execute one trial. Leave failures and evidence available for inspection."""
    from core import storage

    require(sys.platform == "win32" and sys.maxsize > 2**32, "Windows x64 required")
    parent = ROOT / "build"
    require(parent.resolve(strict=True) == parent, "Unexpected output parent")
    require(storage._protected_staging(parent), "Expected fixed NTFS storage")
    require(shutil.disk_usage(parent).free > 6 * GIB, "Insufficient storage")
    require(psutil.virtual_memory().available > 7 * GIB, "Insufficient memory")
    source = _survey()
    identity = _fixture(source)
    folder = Path(tempfile.mkdtemp(dir=parent, prefix="dense-range-"))
    folder_id = folder.stat()
    print(folder, flush=True)
    try:
        with storage.lock_source(source) as locked:
            before = _source_hash(locked, identity, source)
            _record(folder / "initial.json", identity=identity, sha256=before, limit=LIMIT)
            try:
                row = _spawn(folder, identity, source)
                require(
                    row["engine_root"] == str(Path(storage.__file__).resolve().parent),
                    "Child and parent resolved different code roots",
                )
                print("Export complete", round(row["export_ms"], 1), "ms", flush=True)
                start = perf_counter()
                output = _verify(folder, identity, row["output_id"], source)
                verify_ms = (perf_counter() - start) * 1000
            finally:
                after = _source_hash(locked, identity, source)
                _record(folder / "final.json", identity=identity, sha256=after)
        dest = folder / OUTPUT
        require(
            folder.parent == parent
            and folder.resolve(strict=True) == folder
            and os.path.samestat(folder_id, folder.lstat())
            and _regular(dest) == row["output_id"],
            "Cannot safely remove output",
        )
        dest.unlink()
        row.pop("progress")
        stages = row.pop("activity")
        row["status_count"] = len(stages)
        row["max_status_gap_ms"] = max(
            b - a
            for a, b in zip(
                [0] + [item["elapsed_ms"] for item in stages],
                [item["elapsed_ms"] for item in stages] + [row["export_ms"]],
                strict=True,
            )
        )
        result = dict(
            first_page=FIRST + 1,
            last_page=LAST,
            commit_limit_mib=LIMIT / MIB,
            verify_ms=verify_ms,
            source_sha256=after,
            output_removed=not os.path.lexists(dest),
            **row,
            output=output,
        )
        _record(folder / "summary.json", **result)
        return result
    except BaseException:
        _record(folder / "error.json", traceback=traceback.format_exc())
        raise


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("This benchmark only accepts the known P05 survey.")
    print(json.dumps(run(), indent=2))
