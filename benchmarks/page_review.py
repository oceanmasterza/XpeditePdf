"""Measure read-only review of a freshly generated book of unique labels."""

import argparse
import hashlib
import json
import os
import platform
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Event
from time import perf_counter

import psutil
import pymupdf

from benchmarks.large import make_pdf
from core.engine import Session
from core.page_review import review


def trial(path, count):
    make_pdf(path, count)
    original = hashlib.sha256(path.read_bytes()).hexdigest()
    process = psutil.Process()
    events = []

    def progress(done, total):
        if total != count or (events and events[-1][0] >= done):
            raise ValueError("Progress out of order")
        events.append((done, perf_counter()))

    with closing(Session(path)) as session:
        before = process.memory_info()
        start = perf_counter()
        data = review(session, Event(), progress, revision=0)
        duration = perf_counter() - start
        after = process.memory_info()
        if (
            data != dict(total=count, revision=0, rows=[], extra=0, skipped=0)
            or events[0][0] != 0
            or events[-1][0] != count
            or session.doc.is_dirty
            or session.past
            or session.future
        ):
            raise RuntimeError("Unexpected change or incorrect page report")
    if original != hashlib.sha256(path.read_bytes()).hexdigest():
        raise RuntimeError("Original bytes changed")

    return dict(
        pages=count,
        sha256=original,
        seconds=round(duration, 3),
        pages_per_second=round(count / duration, 2),
        progress_events=len(events),
        largest_gap_ms=round(1000 * max(b[1] - a[1] for a, b in zip(events, events[1:])), 2),
        start_rss_mib=round(before.rss / 2**20, 2),
        end_rss_mib=round(after.rss / 2**20, 2),
        process_peak_mib=round(after.peak_wset / 2**20, 2) if hasattr(after, "peak_wset") else None,
        python=platform.python_version(),
        pymupdf=pymupdf.VersionBind,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pages", type=int, default=100_000)
    args = cli.parse_args()
    root = Path("build")
    root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        os.environ["LOCALAPPDATA"] = str(Path(folder).resolve())
        print(json.dumps(trial(Path(folder) / "Labels.pdf", args.pages), indent=2))


if __name__ == "__main__":
    main()
