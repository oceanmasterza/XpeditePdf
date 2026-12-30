"""Warm end-to-end timings for lossless export. Generated, local originals only."""

import argparse
import json
import math
import os
import platform
import subprocess
import sys
from contextlib import closing
from hashlib import file_digest
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter_ns, process_time_ns

import psutil

from .large import ROOT

_CASES = ("manual", "mixed", "rgb", "jpeg", "font", "pages")


def _hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _check_pages(path, count):
    import pypdfium2 as pdfium

    with closing(pdfium.PdfDocument(path)) as book:
        assert len(book) == count
        frames = []
        for i in (0, count // 2, count - 1):
            with (
                closing(book[i]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render(scale=1)) as pixels,
            ):
                assert text.get_text_bounded().strip() == f"Field report ID{i + 1:06d}"
                frames.append(bytes(pixels.buffer))
        return frames


def _measure(path, runs, processor):
    from core.compact import save
    from core.engine import Session

    process = psutil.Process()
    if processor is not None:
        process.cpu_affinity([processor])
    times = []
    baseline = process.memory_info().rss
    for n in range(runs + 1):
        result = path.with_name(f"trial-{n}.pdf")
        mark = None

        def progress(_, __):
            nonlocal mark
            if mark is None:
                mark = perf_counter_ns()

        with closing(Session(path)) as session:
            cancel = Event()
            cpu = process_time_ns()
            start = perf_counter_ns()
            report = save(session, cancel, progress, path=result, revision=0)
            end = perf_counter_ns()
            used = process_time_ns() - cpu
            peak = process.memory_info()
            if n:
                times.append(
                    dict(
                        total=(end - start) / 1e6,
                        prepare=((mark or end) - start) / 1e6,
                        verify=(end - (mark or end)) / 1e6,
                        cpu=used / 1e6,
                    )
                )
        if not report["written"]:
            assert not result.exists()
            value = None
        else:
            assert result.stat().st_size == report["written"] < report["original"]
            value = _hash(result)
        if n == 0:
            first = value
        else:
            assert value == first
            if value:
                result.unlink()
    summary = {}
    for key in times[0]:
        values = sorted(r[key] for r in times)
        summary[key] = [
            round(median(values), 2),
            round(values[math.ceil(0.95 * runs) - 1], 2),
        ]
    return dict(
        **report,
        ms=summary,
        trials=times,
        rss_before_mib=round(baseline / 2**20, 1),
        peak_working_set_mib=round(peak.peak_wset / 2**20, 1)
        if hasattr(peak, "peak_wset")
        else None,
    )


def _case(name, runs, pages, processor):
    from .compact import compare, fixtures
    from .large import make_pdf

    home = ROOT / "build" / "compact-perf"
    home.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=home, prefix="run-") as work:
        folder = Path(work)
        os.environ["LOCALAPPDATA"] = work
        if name == "pages":
            path = folder / "Manual.pdf"
            make_pdf(path, pages)
        else:
            path = fixtures(folder)[name]
        original = _hash(path)
        stats = _measure(path, runs, processor)
        assert original == _hash(path)
        if stats["written"]:
            copy = folder / "trial-0.pdf"
            if name == "pages":
                assert _check_pages(path, pages) == _check_pages(copy, pages)
            else:
                compare(path, copy)
        print(json.dumps(dict(case=name, source_sha256=original, **stats)), flush=True)


def main():
    if not __debug__:
        raise ValueError("Assertions are required for independent verification.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--pages", type=int, default=1000)
    parser.add_argument("--processor", type=int)
    parser.add_argument("--case", choices=_CASES)
    args = parser.parse_args()
    if not (1 <= args.runs <= 100 and 1 <= args.pages <= 100000):
        parser.error("Use 1–100 trials and 1–100,000 ordinary pages.")
    if args.case:
        _case(args.case, args.runs, args.pages, args.processor)
        return
    print(
        json.dumps(dict(os=platform.platform(), python=platform.python_version(), **vars(args))),
        flush=True,
    )
    for name in _CASES:
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-W",
                "error",
                "-m",
                "benchmarks.compact_export",
                *sys.argv[1:],
                "--case",
                name,
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
