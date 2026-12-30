"""Interactive edit latency as annotations accumulate on one busy page."""

import argparse
import hashlib
import json
import math
import os
import statistics
import tempfile
from contextlib import closing
from pathlib import Path
from time import perf_counter

from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session


def fixture(path):
    """60 rows of 12 separate survey readings in selectable Helvetica."""
    canvas = Canvas(str(path), pagesize=(612, 792), invariant=True)
    canvas.setFont("Helvetica", 8)
    for row in range(60):
        values = "   ".join(f"A{100000 + row * 12 + col}" for col in range(12))
        canvas.drawString(48, 755 - row * 12, values)
    canvas.showPage()
    canvas.save()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def measure(path, output, count):
    # Use the same fast cancellation check as Windows interactive edits.
    import multiprocessing

    from core.worker import _CancelFlag

    ctx = multiprocessing.get_context("spawn")
    cancel = _CancelFlag(ctx) if os.name == "nt" else ctx.Event()
    timings = []
    with closing(Session(path)) as session:
        words = session.render(0, 1)[0]["words"]
        if len(words) != 720:
            raise ValueError("Unexpected survey words")
        for i in range(count):
            box = words[i * 720 // count][:4]
            start = perf_counter()
            session.edit(
                "markup", 0, cancel, None, rects=[box], mark="underline", comment=f"Check {i}"
            )
            timings.append((perf_counter() - start) * 1000)
        start = perf_counter()
        reviewed = session.marks(0, cancel)["marks"]
        review = (perf_counter() - start) * 1000
        start = perf_counter()
        session.save(output, cancel)
        save = (perf_counter() - start) * 1000
    with closing(PdfReader(output, strict=True)) as reader:
        comments = [item.get_object()["/Contents"] for item in reader.pages[0]["/Annots"]]
    expected = [f"Check {i}" for i in range(count)]
    if comments != expected or [entry["comment"] for entry in reviewed] != expected:
        raise ValueError("Review list or saved comments changed")
    return dict(edits=timings, review=review, save=save)


def describe(samples):
    return [
        round(statistics.median(samples), 2),
        round(sorted(samples)[math.ceil(0.95 * len(samples)) - 1], 2),
    ]


def run(samples, count):
    from unittest.mock import patch

    with tempfile.TemporaryDirectory(prefix="MarkTiming-") as folder:
        path = Path(folder) / "Readings.pdf"
        digest = fixture(path)
        with patch.dict(os.environ, LOCALAPPDATA=folder):
            runs = [
                measure(path, Path(folder) / f"Review-{i}.pdf", count) for i in range(samples + 1)
            ]
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest or list(
            Path(folder).rglob("*.dpapi")
        ):
            raise ValueError("Source bytes changed or journal remained")
    result = {}
    for n in sorted({0, count // 2 - 1, count - 1}):
        result[f"mark_{n + 1}"] = describe([r["edits"][n] for r in runs[1:]])
    for name in ("review", "save"):
        result[name] = describe([r[name] for r in runs[1:]])
    return dict(source=digest, median_p95_ms=result, warmup=runs[0], measured=runs[1:])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--count", type=int, default=32)
    args = parser.parse_args()
    if not 2 <= args.count <= 720 or args.samples <= 0:
        parser.error("Choose 2–720 separate words and at least one measured run.")
    print(json.dumps(run(args.samples, args.count), indent=2))
