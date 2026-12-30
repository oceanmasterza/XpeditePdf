"""Compare guarded search and direct Page.search_for on the P05 image fixture."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter

import psutil

from benchmarks.dense import PAGE_COUNT
from core.engine import Session

EXPECTED = "f810d982b72f946e5e5124dbe4af61271f2d6feec1880586ebf6d88fdb1d7a63"
TERM = "不存在"


def check(path):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != EXPECTED:
            raise ValueError("Only the complete synthetic P05 fixture is supported.")


def measure(path, mode):
    with closing(Session(path)) as s:
        if len(s.doc) != PAGE_COUNT:
            raise ValueError("Unexpected sheet count.")
        start = perf_counter()
        if mode == "direct":
            pages = [i for i in range(PAGE_COUNT) if s.doc[i].search_for(TERM)]
        else:
            result = s.find(0, TERM, 1, Event(), lambda *_: None, all_pages=True)
            if result.get("total") != PAGE_COUNT or "resume" in result:
                raise RuntimeError("Incomplete search.")
            pages = result["pages"]
        ms = (perf_counter() - start) * 1000
        if pages or s._index is not None:
            raise RuntimeError("Unexpected hit or retained filter.")
        memory = psutil.Process().memory_info()
        return dict(ms=round(ms, 3), peak_mib=round(memory.peak_wset / 2**20, 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--child", choices=("direct", "guarded"), help=argparse.SUPPRESS)
    parser.add_argument("--pairs", type=int, default=4)
    args = parser.parse_args()
    path = args.path.resolve(strict=True)
    if args.child:
        print(json.dumps(measure(path, args.child)))
        return
    if args.pairs < 1:
        parser.error("At least one pair is required.")
    check(path)
    records = {"direct": [], "guarded": []}
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "build") as profile:
        for i in range(args.pairs):
            for mode in list(records) if not i % 2 else list(reversed(records)):
                line = subprocess.check_output(
                    [sys.executable, "-B", "-m", "benchmarks.dense_unicode", path, "--child", mode],
                    env={**os.environ, "LOCALAPPDATA": profile},
                    timeout=180,
                )
                row = json.loads(line)
                records[mode].append(row)
                print(i, mode, row, flush=True)
    check(path)
    for mode, rows in records.items():
        print(
            mode,
            "median ms",
            median(r["ms"] for r in rows),
            "maximum ms",
            max(r["ms"] for r in rows),
            "peak MiB",
            max(r["peak_mib"] for r in rows),
        )
    print("Source verified", EXPECTED)


if __name__ == "__main__":
    main()
