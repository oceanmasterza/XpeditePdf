"""Audit shifted, image-only 300 dpi bridge sheets. Run python -m benchmarks.compare_scans.

The sheet identities come from the drawing recipe. PDFium checks every corresponding
pair and the location of changed ink. Only the source comparison is timed, with a
fresh working session and warm file cache. These simulate scans, not scanner hardware.
"""

import argparse
import json
import os
from contextlib import closing
from io import BytesIO
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter_ns
from unittest.mock import patch

import pymupdf as pdf
import pypdfium2 as pdfium
import reportlab
from PIL import Image, ImageChops, ImageDraw, ImageFont

from benchmarks.compare_documents import digests
from benchmarks.review_samples import _book
from core import compare
from core.engine import Session

DPI = 300
SIZE = (2550, 3300)
# Top-left PDF points, deliberately independent of the comparison's render scale.
DATE = (480, 344, 531, 368)
FOLIO = (475, 740, 578, 773)


def _page(doc, page, number, font, offset=False):
    # PDFium rounds up. Avoid a spurious trailing pixel from 792 * (300 / 72).
    with closing(page.render(scale=DPI / 72 - 1e-12, grayscale=True, draw_annots=False)) as bitmap:
        with bitmap.to_pil() as raw:
            assert raw.size == SIZE and raw.mode == "L", (raw.size, raw.mode)
            # Apply the same slight tilt on both sides to isolate printed changes.
            with raw.rotate(0.25, Image.Resampling.BILINEAR, fillcolor=255) as scan:
                if number:
                    pen = ImageDraw.Draw(scan)
                    pen.rectangle((2000, 3090, 2395, 3200), fill=249)
                    pen.text((2020, 3126), f"SHEET  {number:02}", font=font, fill=48)
                if offset:
                    # Shift the raster by one source pixel without wrapping the right edge.
                    scan.paste(scan.crop((0, 0, scan.width - 1, scan.height)), (1, 0))
                    scan.paste(255, (0, 0, 1, scan.height))
                with BytesIO() as data:
                    scan.save(data, "PNG", compress_level=1)
                    sheet = doc.new_page(width=612, height=792)
                    sheet.insert_image(sheet.rect, stream=data.getvalue())


def generate(folder, *, offset_control=False):
    """Working, revised after cover insertion, and revised with new printed folios."""
    font = ImageFont.truetype(str(Path(reportlab.__file__).parent / "fonts/VeraBd.ttf"), 39)
    paths = tuple(folder / name for name in ("Working.pdf", "Shifted.pdf", "Renumbered.pdf"))
    if offset_control:
        paths += (folder / "Offset.pdf",)
    for revised in (False, True):
        source = folder / ("Issue B.pdf" if revised else "Issue A.pdf")
        _book(source, revised)
        with closing(pdfium.PdfDocument(source)) as book:
            for output in paths[1:] if revised else paths[:1]:
                with pdf.open() as doc:
                    for i in range(len(book)):
                        number = i + 1 - int(revised)
                        if number and output in paths[2:]:
                            number += 1
                        with closing(book[i]) as page:
                            _page(doc, page, number, font, offset=output in paths[3:])
                    with output.open("xb") as stream:
                        stream.write(doc.tobytes(deflate=True, no_new_id=True))
    return paths


def _pixels(doc, index):
    with closing(doc[index]) as page:
        assert page.get_size() == (612, 792)
        with closing(page.get_textpage()) as text:
            assert text.count_chars() == 0
        with closing(page.render(scale=2, grayscale=True)) as bitmap:
            return bitmap.to_pil().copy()


def oracle(paths, renumbered):
    """Confirm actual ink changes with PDFium at 144 dpi, including the small footer."""
    regions = []
    with closing(pdfium.PdfDocument(paths[0])) as a, closing(pdfium.PdfDocument(paths[1])) as b:
        assert (len(a), len(b)) == (3, 4)
        with _pixels(b, 0) as cover, _pixels(a, 0) as first:
            assert ImageChops.difference(first, cover).getbbox()
        for i in range(3):
            with _pixels(a, i) as before, _pixels(b, i + 1) as after:
                diff = ImageChops.difference(before, after)
                for label, area, changed in (("date", DATE, i == 1), ("folio", FOLIO, renumbered)):
                    box = tuple(2 * n for n in area)
                    bounds = diff.crop(box).getbbox()
                    assert bool(bounds) == changed, (i, label, bounds)
                    if changed:
                        regions.append((i, label))
                    diff.paste(0, box)
                assert not diff.getbbox(), f"Unexpected ink outside known regions on sheet {i + 1}"
    return regions


def score(codes):
    """Audit sheet identity separately from the reported appearance."""
    i = j = 0
    correct = wrong = 0
    for code in codes:
        assert code in "=DSW"
        if code not in "SW":
            matched = j == i + 1
            correct += matched
            wrong += not matched
            if code == "=":
                assert matched and i != 1, "Wrong sheet or changed date reported as equal"
        i += code != "S"
        j += code != "W"
    assert (i, j) == (3, 4)
    return dict(correct=correct, wrong=wrong, missed=3 - correct)


def measure(paths, renumbered, runs, *, offset=False):
    hashes = digests(paths)
    if offset:
        regions = []
        with closing(pdfium.PdfDocument(paths[0])) as a, closing(pdfium.PdfDocument(paths[1])) as b:
            for index in range(3):
                with _pixels(a, index) as left, _pixels(b, index + 1) as right:
                    assert ImageChops.difference(left, right).crop((0, 200, 1224, 1300)).getbbox()
                regions.append((index, "displaced"))
    else:
        regions = oracle(paths, renumbered)
    samples = []
    for _ in range(runs + 1):
        with closing(Session(paths[0])) as session:
            state = session.state()
            cancel = Event()
            start = perf_counter_ns()
            report = compare.scan(session, cancel, None, revision=0, path=paths[1], align=True)
            samples.append((perf_counter_ns() - start) / 1e6)
            codes = report["codes"]
            accuracy = score(codes)
            if renumbered:
                assert "=" not in codes
            assert session.state() == state and not session.doc.is_dirty
    assert digests(paths) == hashes
    times = samples[1:]
    return dict(
        sha256=hashes,
        pdfium_regions=regions,
        codes=codes,
        **accuracy,
        warmup_ms=samples[0],
        runs_ms=times,
        median_ms=median(times),
        p95_ms=sorted(times)[ceil(0.95 * runs) - 1],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if not __debug__ or not 1 <= args.runs <= 50:
        parser.error("Enable assertions and use 1–50 runs.")
    Path("build").mkdir(exist_ok=True)
    with TemporaryDirectory(dir="build", prefix="compare-scans-") as temp:
        folder = Path(temp).resolve()
        with patch.dict(os.environ, LOCALAPPDATA=str(folder)):
            paths = generate(folder, offset_control=True)
            result = dict(
                dpi=DPI,
                size=SIZE,
                bytes=[path.stat().st_size for path in paths],
                shifted=measure(paths[:2], False, args.runs),
                renumbered=measure(paths[::2], True, args.runs),
                displaced=measure((paths[0], paths[3]), True, args.runs, offset=True),
            )
            assert not list(folder.rglob("*.dpapi"))
            print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
