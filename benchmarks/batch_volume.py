"""Measure interrupt and retry on a real queue of generated one-page PDFs."""

import argparse
import json
import os
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from unittest.mock import patch

import psutil
from reportlab.pdfgen.canvas import Canvas

from benchmarks.batch_documents import inspect_output, read_pdf
from core.batch import run


def audit(root, count, resume=False):
    sources = []
    originals = []
    for n in range(1, count + 1):
        folder = root / str(n)
        folder.mkdir()
        path = folder / "Sheet.pdf"
        canvas = Canvas(str(path), invariant=True)
        canvas.drawString(42, 690, f"Batch sheet {n:06d} of {count:06d}")
        canvas.showPage()
        canvas.save()
        originals.append(sha256(path.read_bytes()).digest())
        sources.append(path)
    # Inputs overlap the output tree. The list must never expand.
    cancel = Event()
    half = count // 2
    caller = psutil.Process()
    samples = []

    def track(event):
        i = event["index"]
        if event["status"] != "completed":
            return
        if i == half:
            cancel.set()
        if i in (1, half, count) or i % 100 == 0:
            sample = dict(
                index=i,
                rss=caller.memory_info().rss,
                handles=caller.num_handles(),
                children=len(caller.children(recursive=True)),
            )
            samples.append(sample)
            print(json.dumps(sample), flush=True)

    start = perf_counter()
    first = run(sources, root, "text", cancel=cancel, progress=track, resume=resume)
    elapsed = perf_counter() - start
    assert [r["status"] for r in first] == ["completed"] * half + ["pending"] * (count - half), (
        first[:3]
    )
    assert len(list(root.glob("*.txt"))) == half
    assert len(list(root.glob("*.receipt"))) == (half if resume else 0)
    saved = [(root / row["output"]).stat() for row in first[:half]]
    start = perf_counter()
    second = run(sources, root, "text", progress=track, resume=resume)
    retry = perf_counter() - start
    retained = "verified" if resume else "existing"
    assert [r["status"] for r in second] == [retained] * half + ["completed"] * (count - half)
    for i, (path, row, original) in enumerate(zip(sources, second, originals, strict=True), 1):
        assert sha256(path.read_bytes()).digest() == original
        assert row["index"] == i and row["output"] == f"{i:06d}-text.txt"
        target = root / row["output"]
        if i <= half:
            before = saved[i - 1]
            after = target.stat()
            assert os.path.samestat(before, after) and before.st_mtime_ns == after.st_mtime_ns
        expected = read_pdf(path)
        assert expected == [f"Batch sheet {i:06d} of {count:06d}"]
        inspect_output(target, expected)
    assert len(list(root.glob("*.txt"))) == count
    assert len(list(root.glob("*.receipt"))) == (count if resume else 0)
    assert not list(root.rglob(".pdf-work-*")) and not list(root.rglob("*.dpapi"))
    assert not caller.children(recursive=True)
    return dict(
        files=count,
        receipts=resume,
        interrupted_after=half,
        first_s=round(elapsed, 3),
        retry_s=round(retry, 3),
        verified=count,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", default=1000, type=int)
    parser.add_argument("--resume", action="store_true", help="Require verified receipts on retry.")
    args = parser.parse_args()
    count = args.count
    if not __debug__ or not 2 <= count <= 10000:
        parser.error("Enable assertions and choose 2 to 10,000 files.")
    with (
        TemporaryDirectory(dir="build", prefix="batch-volume-") as folder,
        patch.dict(os.environ, LOCALAPPDATA=folder),
    ):
        result = audit(Path(folder).resolve(), count, args.resume)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
