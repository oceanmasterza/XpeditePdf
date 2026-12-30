"""Time the DOCX export action and check every generated text label and page break."""

import argparse
import hashlib
import json
import os
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Event
from time import perf_counter, process_time
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import psutil

from benchmarks.large import MIB, ROOT, make_pdf
from core.engine import Session
from core.export import execute


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check(out, pages):
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    number = 0
    with ZipFile(out) as package, package.open("word/document.xml") as part:
        for _, element in ET.iterparse(part):
            if element.tag != ns + "p":
                continue
            number += 1
            actual = "".join(t.text or "" for t in element.iter(ns + "t"))
            breaks = len(list(element.iter(ns + "pageBreakBefore")))
            if actual != f"Field report ID{number:06d}" or breaks != int(number != 1):
                raise ValueError(f"Unexpected paragraph {number}")
            element.clear()
    if number != pages:
        raise ValueError("Unexpected Word paragraph count")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=1000, choices=(1, 100, 1000, 10000, 100000))
    pages = parser.parse_args().pages
    base = ROOT / "build"
    base.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="word-export-"))
    print(folder, flush=True)
    os.environ["LOCALAPPDATA"] = str(folder)
    src, out = folder / "Report.pdf", folder / "Result.docx"
    make_pdf(src, pages)
    original = digest(src)
    progress = []

    def update(n, total):
        if not 0 <= n <= total or progress and n < progress[-1][1]:
            raise ValueError("Invalid or decreasing progress")
        progress.append((perf_counter(), n, total))

    proc = psutil.Process()
    with closing(Session(src)) as session:
        start, cpu = perf_counter(), process_time()
        result = execute(
            "export", session, Event(), update, first=0, last=pages, fmt="docx", path=out
        )
        elapsed, cpu_time = perf_counter() - start, process_time() - cpu
        memory = proc.memory_info()
    if result != {"pages": pages} or original != digest(src) or progress[-1][1] != progress[-1][2]:
        raise RuntimeError("Input, completion or progress mismatch")
    check(out, pages)
    times = [start, *[t for t, *_ in progress], start + elapsed]
    report = dict(
        pages=pages,
        source_sha256=original,
        output_sha256=digest(out),
        bytes=out.stat().st_size,
        events=len(progress),
        wall_ms=elapsed * 1000,
        cpu_ms=cpu_time * 1000,
        maximum_gap_ms=max(y - x for x, y in zip(times, times[1:], strict=False)) * 1000,
        peak_private_mib=memory.peak_pagefile / MIB if os.name == "nt" else None,
        peak_working_mib=memory.peak_wset / MIB if os.name == "nt" else None,
    )
    payload = json.dumps(report, indent=2)
    (folder / "verified.json").write_text(payload, encoding="utf-8")
    print(payload)


if __name__ == "__main__":
    main()
