"""Windows visual PDF comparison. Run python -m benchmarks.compare_documents.

Each fresh child opens the working PDF before timing one scan, including the
selected file's lock, open, page comparisons and close. Private memory is
sampled at progress callbacks. Windows peak counters span child startup through
the scan. Fixture creation, cancellation and independent checks are untimed.
"""

import argparse
import hashlib
import json
import multiprocessing
import os
import tempfile
from collections import Counter
from contextlib import closing
from math import ceil
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter_ns


def generate(path, count, images, revised, shifted=False):
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    c = Canvas(str(path), pagesize=(576, 720), invariant=True)
    if shifted and revised:
        c.drawString(36, 670, "Inserted cover")
        c.showPage()
    for i in range(count):
        if images:
            # Distinct, highly compressible RGB images stress decoded cache use.
            colour = ((29 + 3 * i) % 256, 59 + i // 256, (30 + 2 * i) % 256)
            with Image.new("RGB", (512, 384), colour) as image:
                c.drawImage(ImageReader(image), 32, 100, width=512, height=384)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(36, 670, f"Field notes {i + 1:04}")
        c.setFont("Helvetica", 10)
        for row in range(5):
            c.drawString(36, 610 - 18 * row, f"Survey section {row + 1} at 10:45. 3 km dockside.")
        c.setStrokeColorRGB(0.1, 0.6, 0.2 if revised and i % 8 == 2 else 0.6)
        c.line(36, 652, 540, 652)
        c.setPageRotation(180 if revised and i % 16 == 4 else 0)
        c.showPage()
    c.save()


def digests(paths):
    result = []
    for path in paths:
        with path.open("rb") as stream:
            result.append(hashlib.file_digest(stream, "sha256").hexdigest())
    return result


def check_fixture(paths, codes, shifted=False):
    import pypdfium2 as pdfium

    offset = int(shifted)
    count = len(codes) - offset
    indices = sorted({0, 2, 4, count // 2, count - 1})
    with pdfium.PdfDocument(paths[0]) as left, pdfium.PdfDocument(paths[1]) as right:
        assert len(left) + offset == len(right) == len(codes)
        for i in indices:
            with closing(left[i]) as a, closing(right[i + offset]) as b:
                if (a.get_size(), a.get_rotation()) != (b.get_size(), b.get_rotation()):
                    assert codes[i + offset] == "G"
                else:
                    with closing(a.render()) as before, closing(b.render()) as after:
                        same = bytes(before.buffer) == bytes(after.buffer)
                        assert codes[i + offset] == ("=" if same else "D")
    return [i + 1 for i in indices]


def measure(paths, expected, sender):
    for key in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        os.environ[key] = str(paths[0].parent)
    import psutil

    from core.compare import scan
    from core.engine import Session

    process = psutil.Process()
    cancel = Event()
    samples = []

    def progress(done, total):
        samples.append((done, total, process.memory_info().private))

    with closing(Session(paths[0])) as session:
        state = session.state()
        shifted = expected.startswith("S")
        options = dict(path=paths[1], revision=session.revision, align=shifted)
        before = process.memory_info()
        start = perf_counter_ns()
        result = scan(session, cancel, progress, **options)
        elapsed = perf_counter_ns() - start
        after = process.memory_info()
        assert result["codes"] == expected
        assert result["working"] + int(shifted) == result["selected"] == len(expected)
        units = 2 * (result["working"] + result["selected"]) if shifted else len(expected)
        assert samples[0][0] == 0 and samples[-1][0] == units
        assert all(total == units for _, total, _ in samples)
        metrics = dict(
            pid=process.pid,
            scan_ms=elapsed / 1e6,
            private_before_mib=before.private / 2**20,
            private_progress_max_mib=max(row[2] for row in samples) / 2**20,
            private_after_mib=after.private / 2**20,
            peak_pagefile_mib=after.peak_pagefile / 2**20,
            peak_wset_mib=after.peak_wset / 2**20,
        )

        def stop(done, total):
            if done:
                metrics["cancel_after_pages"] = done
                cancel.set()

        try:
            scan(session, cancel, stop, **options)
        except InterruptedError:
            assert cancel.is_set()
        else:
            raise RuntimeError("Comparison ignored cancellation.")
        assert session.state() == state and not session.doc.is_dirty
        with paths[1].open("r+b"):
            pass  # Selected file released while the working session is still open.
    sender.send_bytes(json.dumps(metrics).encode("ascii"))
    sender.close()


def trial(paths, codes, hashes):
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    child = context.Process(target=measure, args=(paths, codes, sender))
    with receiver, sender, closing(child):
        child.start()
        try:
            sender.close()
            child.join(120)
            if child.is_alive():
                raise TimeoutError("Comparison child timed out.")
        finally:
            if child.is_alive():
                child.kill()
                child.join()
        if child.exitcode:
            raise RuntimeError("Comparison child failed.")
        metrics = json.loads(receiver.recv_bytes(4096))
    assert digests(paths) == hashes and not list(paths[0].parent.rglob("*.dpapi"))
    return metrics


def workload(folder, count, runs, images, shifted=False):
    folder.mkdir()
    paths = folder / "Working.pdf", folder / "Selected.pdf"
    for path, revised in zip(paths, (False, True), strict=True):
        generate(path, count, images, revised, shifted)
    codes = "".join("D" if i % 8 == 2 else "G" if i % 16 == 4 else "=" for i in range(count))
    if shifted:
        codes = "S" + codes
    hashes = digests(paths)
    checked = check_fixture(paths, codes, shifted)
    warmup = trial(paths, codes, hashes)
    rows = [trial(paths, codes, hashes) for _ in range(runs)]
    summary = {}
    for key in warmup:
        if key.endswith(("_ms", "_mib")):
            values = sorted(row[key] for row in rows)
            summary[key] = dict(median=median(values), p95=values[ceil(runs * 0.95) - 1])
    return dict(
        sha256=hashes,
        bytes=[path.stat().st_size for path in paths],
        statuses=Counter(codes),
        pdfium_checked=checked,
        warmup=warmup,
        trials=rows,
        summary=summary,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=56)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--shifted", action="store_true", help="Insert a cover and align pages")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without Python optimisation so verification checks are active.")
    if os.name != "nt" or not 5 <= args.pages <= 1000 or not 1 <= args.runs <= 50:
        parser.error("Use Windows with 5–1000 pages and 1–50 runs.")
    Path("build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="compare-", dir="build") as name:
        root = Path(name).resolve()
        result = dict(pages=args.pages, runs=args.runs, shifted=args.shifted)
        for kind in ("text", "image"):
            result[kind] = workload(
                root / kind, args.pages, args.runs, kind == "image", args.shifted
            )
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
