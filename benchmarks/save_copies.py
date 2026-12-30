"""Compare fallback and protected Save Copy on a fixed local NTFS volume.

From the source root run:
python -m benchmarks.save_copies --samples build/owner-78c3c3a/Samples --pairs 5

Each arm saves an unedited session in a fresh process. Time covers Session.save
including its structural checks, flush and publication. Peak working set spans
child startup through the save. Independent PDFium checks run in the parent.
Windows process CPU counters can report zero for saves shorter than a tick.
"""

import argparse
import hashlib
import json
import math
import multiprocessing
import os
import platform
import random
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter_ns, process_time_ns

MODES = ("fallback", "default")


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def original(path):
    from core.storage import identity

    before = identity(path)
    sha = digest(path)
    check(before == identity(path), "Source changed while hashing")
    return dict(identity=before, links=path.stat().st_nlink, sha256=sha)


def generate(path):
    """Twelve independent seeded 4,193,280-byte RGB rasters, uncompressed."""
    import pymupdf as pdf

    rng = random.Random(20261229)
    width, height = 1365, 1024
    with pdf.open() as doc:
        for _ in range(12):
            page = doc.new_page(width=width / 2, height=height / 2)
            data = rng.randbytes(width * height * 3)
            image = pdf.Pixmap(pdf.csRGB, width, height, data, False)
            page.insert_image(page.rect, pixmap=image, keep_proportion=False)
        doc.save(path, no_new_id=True, deflate=False)
    check(path.stat().st_size >= width * height * 3 * 12, "Missing RGB image payload")


def raster_checks(path, count):
    import pypdfium2 as pdfium

    pages = []
    with pdfium.PdfDocument(path) as doc:
        check(len(doc) == count, f"Unexpected page count in {path.name}")
        for index in (0, count // 2, count - 1):
            with (
                closing(doc[index]) as page,
                closing(page.render(scale=1)) as bitmap,
                closing(bitmap.to_pil()) as image,
                closing(image.convert("RGB")) as rgb,
            ):
                check(any(a != b for a, b in rgb.getextrema()), f"Blank page {index + 1}")
                pages.append(
                    dict(
                        page=index + 1,
                        size=rgb.size,
                        rotation=page.get_rotation(),
                        rgb_sha256=hashlib.sha256(rgb.tobytes()).hexdigest(),
                    )
                )
    check(len({p["rgb_sha256"] for p in pages}) == 3, "Expected three distinct sampled pages")
    return pages


def save_child(path, output, mode, pipe):
    """The staging switch is local to this one-use process."""
    profile = output.parent / "profile"
    profile.mkdir()
    for name in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        os.environ[name] = str(profile)
    import psutil

    from core import storage
    from core.engine import Session

    observed = []
    choose = storage._protected_staging

    def select(directory):
        protected = False if mode == "fallback" else choose(directory)
        observed.append(protected)
        return protected

    storage._protected_staging = select
    process = psutil.Process()
    cancel = Event()
    with closing(Session(path)) as session:
        before = process.memory_info()
        cpu = process_time_ns()
        start = perf_counter_ns()
        result = session.save(output, cancel)
        wall = perf_counter_ns() - start
        terminal_cpu = process_time_ns()
        terminal = process.memory_info()
        check(observed == [mode == "default"], f"Unexpected staging arm {mode}: {observed}")
        check(not result["dirty"] and not result.get("warning"), f"Save failed: {result}")
        session.unchanged()
        metrics = dict(
            mode=mode,
            pid=process.pid,
            protected=observed[0],
            save_ms=wall / 1e6,
            save_cpu_ms=(terminal_cpu - cpu) / 1e6,
            process_cpu_ms=terminal_cpu / 1e6,
            peak_before_mib=before.peak_wset / 2**20,
            peak_mib=terminal.peak_wset / 2**20,
        )
    pipe.send_bytes(json.dumps(metrics).encode("ascii"))
    pipe.close()


def trial(source, mode, folder, expected, pages, count):
    with tempfile.TemporaryDirectory(dir=folder, prefix="trial-") as scratch:
        dest = Path(scratch) / "Saved copy.pdf"
        context = multiprocessing.get_context("spawn")
        receiver, sender = context.Pipe(duplex=False)
        worker = context.Process(target=save_child, args=(source, dest, mode, sender))
        with receiver, sender, closing(worker):
            worker.start()
            try:
                sender.close()
                worker.join(180)
                if worker.is_alive():
                    raise TimeoutError(f"Save timed out for {source.name} / {mode}")
            finally:
                if worker.is_alive():
                    worker.kill()
                    worker.join()
            check(worker.exitcode == 0, f"Save child failed for {source.name} / {mode}")
            row = json.loads(receiver.recv_bytes(4096))
        # All independent checks, including hashing, are outside the measured child.
        check(original(source) == expected, "Original identity, link count or bytes changed")
        check(
            not dest.is_symlink() and not dest.samefile(source) and dest.stat().st_nlink == 1,
            "Output is not an independent PDF",
        )
        check(not list(dest.parent.glob(".pdf-work-*")), "Publication residue")
        check(not list(dest.parent.rglob("*.dpapi")), "Unexpected recovery journal")
        check(raster_checks(dest, count) == pages, f"PDFium pixels changed: {source.name} / {mode}")
        row.update(bytes=dest.stat().st_size, sha256=digest(dest))
        return row


def summarize(rows):
    def stats(key, mode):
        values = sorted(row[key] for row in rows if row["mode"] == mode)
        return [round(n, 3) for n in (median(values), values[math.ceil(len(values) * 0.95) - 1])]

    keys = ("save_ms", "save_cpu_ms", "process_cpu_ms", "peak_before_mib", "peak_mib", "bytes")
    return {mode: {key: stats(key, mode) for key in keys} for mode in MODES}


def workload(source, count, pairs, folder):
    expected = original(source)
    pages = raster_checks(source, count)
    warmup, rows = [], []
    for pair in range(pairs + 1):
        for mode in MODES if pair % 2 else MODES[::-1]:
            row = trial(source, mode, folder, expected, pages, count)
            row["pair"] = pair
            (rows if pair else warmup).append(row)
    summary = summarize(rows)
    print(source.name, json.dumps(summary), flush=True)
    return dict(
        name=source.name,
        count=count,
        original=expected,
        pages=pages,
        excluded_warmup=warmup,
        rows=rows,
        median_p95=summary,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--samples", type=Path, required=True, help="Extracted owner Samples directory"
    )
    parser.add_argument("--pairs", type=int, default=5, help="Measured pairs per fixture")
    args = parser.parse_args()
    root = Path.cwd()
    if os.name != "nt" or not (root / "core/storage.py").is_file() or not 1 <= args.pairs <= 30:
        parser.error("Run on Windows from the source root, with 1 to 30 pairs.")
    sys.path.insert(0, str(root))
    from core import storage

    samples = args.samples.resolve(strict=True)
    small = (samples / "Library report.pdf").resolve(strict=True)
    large = (samples / "100000 pages.pdf").resolve(strict=True)
    base = root / "build/save-perf"
    base.mkdir(exist_ok=True, parents=True)
    if not storage._protected_staging(base):
        parser.error("Choose a checkout on fixed NTFS with hard-link support.")
    folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(folder, flush=True)
    files = [
        root / "core/storage.py",
        root / "core/engine.py",
        root / "core/snapshot.py",
        Path(__file__),
    ]
    hashes = {f.name: digest(f) for f in files if f.is_file()}
    results = dict(
        platform=platform.platform(),
        python=platform.python_version(),
        source=hashes,
        pairs=args.pairs,
        workloads=[],
    )
    with tempfile.TemporaryDirectory(dir=folder, prefix="data-") as temp:
        medium = Path(temp) / "Random RGB.pdf"
        generate(medium)
        for path, count in ((small, 3), (medium, 12), (large, 100_000)):
            data = workload(path, count, args.pairs, temp)
            results["workloads"].append(data)
            (folder / (path.stem + ".json")).write_text(
                json.dumps(data, indent=2), encoding="utf-8"
            )
    check(
        hashes == {f.name: digest(f) for f in files if f.is_file()},
        "Source code changed during run",
    )
    (folder / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
