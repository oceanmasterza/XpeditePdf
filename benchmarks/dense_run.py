"""Benchmark physically allocated synthetic image pages, with optional Reader checks.

    python -m benchmarks.dense_run --full --desktop 3

The default is a three-sheet control. The full run writes 10.55 GiB under
build/fixtures and verifies all bytes before deleting its own temporary PDF.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter

from benchmarks.dense import PAGE_COUNT, make_pdf, marker
from benchmarks.dense_verify import verify_pdf
from benchmarks.large import ROOT, measure


def check_raster(index, data, pixels):
    width, height = data["width"], data["height"]
    start = 3 * (width * (height // 2) + width // 2)
    if tuple(pixels[start : start + 3]) != marker(index):
        raise ValueError(f"Unexpected centre pixel on sheet {index + 1}")


def engine(path, count):
    return measure(path, count, check_raster=check_raster)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2), encoding="utf8")


def run_child(folder, name, module, *args):
    log = folder / f"{name}.log"
    with log.open("xb") as stream:
        result = subprocess.run(
            [sys.executable, "-W", "error", "-m", module, *map(str, args)],
            cwd=ROOT,
            stdout=stream,
            stderr=subprocess.STDOUT,
            timeout=300,
            check=False,
        )
    if result.returncode:
        raise RuntimeError(f"{name} failed. Check {log}.")
    return log.read_text(encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="Write a temporary 10.55 GiB file.")
    parser.add_argument("--desktop", type=int, default=0, help="Number of visible Reader trials")
    parser.add_argument("--measure", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Keep Python assertions enabled.")
    if not 0 <= args.desktop <= 20 or (args.desktop and not args.full):
        parser.error("Use --full with 1 to 20 desktop trials.")
    count = PAGE_COUNT if args.full else 3
    if args.measure:
        print(json.dumps(engine(args.measure, count)))
        return
    parent = ROOT / "build/fixtures"
    parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=parent, prefix="dense-"))
    os.environ["LOCALAPPDATA"] = str(folder / "profile")
    print(folder, flush=True)
    path = folder / "survey.pdf"
    start = perf_counter()
    info = make_pdf(path, count)
    ident = path.stat()
    try:
        info["created_s"] = round(perf_counter() - start, 3)
        write_json(folder / "created.json", info)
        report = verify_pdf(path, count)
        if report["xref_offset"] != info["xref"] or report["bytes"] != info["bytes"]:
            raise ValueError("Generator and independent reader disagree.")
        write_json(folder / "verify.json", report)
        data = run_child(
            folder,
            "engine",
            "benchmarks.dense_run",
            "--measure",
            path,
            *(["--full"] if args.full else []),
        )
        results = json.loads(data)
        write_json(folder / "engine.json", results)
        print(results["median_p95_ms"], flush=True)
        for n in range(args.desktop):
            trial = run_child(folder, f"desktop-{n}", "benchmarks.dense_desktop", path)
            print(trial.splitlines()[0], flush=True)
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != info["sha256"]:
            raise ValueError("Source bytes changed during measurement.")
        write_json(folder / "after.json", dict(sha256=actual))
        print("All source bytes verified.", flush=True)
    finally:
        if path.exists() and os.path.samestat(ident, path.stat()):
            path.unlink()


if __name__ == "__main__":
    main()
