"""Explicit Windows UIA trial of a packaged Editor on the approved dense survey.

Only run on an idle test desktop. No document or output path arguments.
"""

import argparse
import os
import re
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from time import perf_counter

import psutil

from benchmarks import dense_range as dense
from core import storage
from tests.frozen_management import automate
from tests.frozen_recovery import ROOT, digest, editor, require
from tools.verify_bundle import check_folder


def _memory(gui, worker, stop):
    """Observe only the two already identified processes. Never open another PID."""
    metrics = {}
    while not stop.is_set():
        for name, process in (("gui", gui), ("worker", worker)):
            try:
                if not process.is_running():
                    return metrics
                info = process.memory_info()
            except psutil.Error:
                return metrics
            metrics[name] = dict(
                observed_peak_private_mib=info.peak_pagefile / dense.MIB,
                observed_peak_working_set_mib=info.peak_wset / dense.MIB,
            )
        stop.wait(0.2)
    return metrics


def _activity(log):
    # UIA may miss a quick transition or expose no status sibling at all.
    text = log.read_text(encoding="utf-8", errors="replace")
    published = re.search(r"^Published after (\d+) ms\s*$", text, re.MULTILINE)
    require(published, "No observed publication in the UIA log")
    return {
        "picker_to_observed_publication_ms": int(published[1]),
        "observed_activity": [line for line in text.splitlines() if line.startswith("Activity ")],
    }


def _exercise(app, source, profile, report):
    phase = "dense"
    with editor(app, source, report, phase, profile=profile) as (proc, gui, worker):
        dense._record(
            profile / "dense-request.json",
            pid=gui.pid,
            source=str(source),
            first=dense.FIRST + 1,
            last=dense.LAST,
        )
        stop = Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            readings = pool.submit(_memory, gui, worker, stop)
            try:
                automate(phase, app, gui, profile)
                require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")
            finally:
                stop.set()
                report["memory"] = readings.result()
    report.update(_activity(profile.parent / "dense.log"))


def run(bundle, folder, report):
    files = check_folder(bundle)
    report.update(
        editor_sha256=files["Editor.exe"],
        files_verified=len(files),
        manifest_sha256=digest(bundle / "files.sha256.json"),
    )
    report["phase"] = "verify fixture"
    source = dense._survey()
    identity = dense._fixture(source)
    require(source.name == "survey.pdf", "Unexpected survey name")
    profile = folder / "profile"
    profile.mkdir(mode=0o700)
    profile_id = profile.stat()
    dest = profile / dense.OUTPUT
    require(not os.path.lexists(dest), "Expected a fresh destination")
    with storage.lock_source(source) as locked:
        report["source_id"] = identity
        report["source_sha256"] = dense._source_hash(locked, identity, source)
        try:
            report["phase"] = "visible extraction"
            _exercise(bundle / "Editor.exe", source, profile, report)
            report["phase"] = "verify output"
            require(
                list(profile.rglob("*.pdf")) == [dest]
                and not list(profile.rglob(".pdf-work-*"))
                and not list(profile.rglob("*.dpapi")),
                "Unexpected output, stage or recovery file",
            )
            output_id = dense._regular(dest)
            report["output_id"] = output_id
            start = perf_counter()
            report["output"] = dense._verify(profile, identity, output_id, source)
            report["verification_ms"] = (perf_counter() - start) * 1000
        finally:
            report["final_source_sha256"] = dense._source_hash(locked, identity, source)
    # No blanket cleanup. Retain any questionable file or failed trial.
    require(
        profile.resolve(strict=True) == profile
        and os.path.samestat(profile_id, profile.lstat())
        and dense._regular(dest) == output_id
        and output_id[:2] != identity[:2],
        "Unverified output identity at cleanup",
    )
    dest.unlink()
    require(not os.path.lexists(dest), "Verified output still present")
    report.update(phase="verified", output_removed=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument(
        "--run",
        required=True,
        action="store_true",
        help="Use the visible Editor, the verified P05 survey and a disposable 2.39 GB output.",
    )
    args = parser.parse_args()
    require(sys.platform == "win32" and sys.maxsize > 2**32, "Windows x64 required")
    base = ROOT / "build"
    require(
        base.resolve(strict=True) == base and storage._protected_staging(base), "Need fixed NTFS"
    )
    require(shutil.disk_usage(base).free > 6 * dense.GIB, "Insufficient free space")
    require(psutil.virtual_memory().available > 7 * dense.GIB, "Insufficient available memory")
    folder = Path(tempfile.mkdtemp(dir=base, prefix="dense-ui-"))
    print(folder, flush=True)
    report = dict(phase="verify package", first_page=dense.FIRST + 1, last_page=dense.LAST)
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        dense._record(folder / "failed.json", **report)
        raise
    dense._record(folder / "verified.json", **report)
    print("Verified packaged extraction of survey pages 1,011 through 1,280 and clean exit.")


if __name__ == "__main__":
    main()
