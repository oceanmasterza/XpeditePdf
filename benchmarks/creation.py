"""Time checked image publication separately from PDFium reopen verification."""

import argparse
import json
import os
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

import pypdfium2 as pdfium

from benchmarks.photos import generate
from core.creation import create


def trial(pages, samples):
    base = Path("build")
    base.mkdir(exist_ok=True)
    times = []
    sizes = set()
    with TemporaryDirectory(dir=base) as temp:
        folder = Path(temp).resolve()
        inputs = generate(folder)
        originals = [sha256(p.read_bytes()).digest() for p in inputs]
        order = [str(inputs[i % 2]) for i in range(pages)]
        for step in range(samples + 1):
            target = folder / f"proof-{step}.pdf"
            start = perf_counter()
            result = create(target, Event(), lambda *_: None, images=order)
            elapsed = perf_counter() - start
            if step:
                times.append(elapsed * 1000)
            sizes.add(os.stat(target).st_size)
            assert result == dict(count=pages, path=str(target))
            assert originals == [sha256(p.read_bytes()).digest() for p in inputs]
            proofs = {}
            with pdfium.PdfDocument(target) as doc:
                assert len(doc) == pages
                for i, page in enumerate(doc):
                    with closing(page):
                        bit = page.render(scale=0.5)
                        image = bit.to_pil()
                        signature = sha256(image.tobytes()).digest()
                        bit.close()
                        assert proofs.setdefault(i % 2, signature) == signature
            assert len(set(proofs.values())) == min(2, pages)
    return dict(
        pages=pages,
        samples=samples,
        median_ms=round(median(times), 3),
        ms=[round(t, 3) for t in times],
        bytes=sorted(sizes),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=20)
    parser.add_argument("--samples", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.samples <= 20 or not 1 <= args.pages <= 1000:
        parser.error("Choose 1 to 1000 pages and 1 to 20 samples.")
    print(json.dumps(trial(args.pages, args.samples), indent=2))
