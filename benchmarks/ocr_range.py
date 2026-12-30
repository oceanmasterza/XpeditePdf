"""Measure offline range OCR on a generated, mixed nine-page document.

Run from the project root with python -m benchmarks.ocr_range.
No input PDFs or external documents are accepted.
"""

import argparse
import gc
import hashlib
import json
import os
import sys
from contextlib import closing
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter

import psutil
import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session
from core.ocr import OcrCancelled
from tests.ocr.benchmark import distance

SCANS = {1: 0, 3: 90, 5: 180, 9: 270}
EXISTING = [2, 6, 8]
BLANK = [4, 7]


def ledger(page):
    lines = [
        f"Maintenance report {page + 7100}",
        "Wind turbine inspection and maintenance log",
        f"Invoice number {page + 8200}",
        "All quantities are in individual units",
    ]
    for i, name in enumerate(("valves", "pipes", "bolts", "bearings", "filters", "panels")):
        lines.append(f"Item {i + 21} contained {100 + page + 20 * i} new {name}")
    lines.extend(
        [
            "The shipment arrived on Monday morning",
            "The site engineer confirmed every delivery",
            "All damaged items were returned for inspection",
            "Please retain this report for future reference",
        ]
    )
    target = Image.new("L", (1275, 1650), 255)
    draw = ImageDraw.Draw(target)
    for i, text in enumerate(lines):
        font = ImageFont.truetype("arialbd.ttf" if i == 0 else "arial.ttf", 44 if i == 0 else 32)
        draw.text((96, 100 + 96 * i), text, font=font, fill=0)
    return target, " ".join(lines)


def generate(path):
    """Four scans, three pages with text (one invisible), two kinds of blank."""
    expected = {}
    canvas = Canvas(str(path), pagesize=(612, 792), invariant=True)
    for page in range(1, 10):
        angle = SCANS.get(page, 0)
        width, height = (792, 612) if angle % 180 else (612, 792)
        canvas.setPageRotation(angle)
        if page in SCANS:
            image, expected[page] = ledger(page)
            image = image.rotate(angle, expand=True)
            canvas.drawImage(ImageReader(image), 0, 0, width, height)
        elif page in EXISTING:
            expected[page] = f"Previously indexed source page {page}"
            if page == 6:
                text = canvas.beginText(40, 700)
                text.setTextRenderMode(3)
                text.textLine(expected[page])
                canvas.drawText(text)
            else:
                canvas.drawString(40, 700, expected[page])
        elif page == 7:
            canvas.drawImage(ImageReader(Image.new("L", (420, 570), 255)), 0, 0, width, height)
        canvas.showPage()
    canvas.save()
    return expected


def inspect_copy(path):
    pages = {}
    with pdfium.PdfDocument(path) as doc:
        for number, page in enumerate(doc, 1):
            bitmap = page.render(scale=96 / 72, draw_annots=True)
            content = " ".join(page.get_textpage().get_text_range().split())
            pages[number] = (hashlib.sha256(bitmap.buffer).hexdigest(), content)
    return pages


def audit(output, initial, expected):
    rendered = inspect_copy(output)
    assert len(rendered) == len(initial) == 9
    assert all(rendered[n][0] == initial[n][0] for n in initial)
    assert all(rendered[n] == initial[n] for n in EXISTING + BLANK)
    independent = PdfReader(output, strict=True)
    exact, char_errors, word_errors, chars, tokens = 0, 0, 0, 0, 0
    for number in SCANS:
        target, actual = expected[number], rendered[number][1]
        assert not initial[number][1] and actual
        assert " ".join(independent.pages[number - 1].extract_text().split()) == actual
        chars += len(target)
        tokens += len(target.split())
        if actual == target:
            exact += 1
        else:
            char_errors += distance(target, actual)
            word_errors += distance(target.split(), actual.split())
    return dict(
        exact_scans=exact,
        char_errors=char_errors,
        chars=chars,
        word_errors=word_errors,
        tokens=tokens,
        cer=round(char_errors / chars, 5),
        wer=round(word_errors / tokens, 5),
    )


class Monitor:
    """Sample resident bytes of this process and its children, excluding file I/O after edit."""

    def __init__(self, cancel, interrupt):
        self.process = psutil.Process()
        self.baseline = self.process.memory_info().rss
        self.peak = self.baseline
        self.pids = set()
        self.samples = 0
        self.cancel = cancel
        self.interrupt = interrupt
        self.request_time = None
        self.stop = Event()
        self.monitor = Thread(target=self.run)

    def run(self):
        while not self.stop.is_set():
            total = self.process.memory_info().rss
            for child in self.process.children(recursive=True):
                try:
                    total += child.memory_info().rss
                    if child.name().lower() == "tesseract.exe":
                        self.pids.add(child.pid)
                        if self.interrupt and len(self.pids) == 2 and self.request_time is None:
                            self.request_time = perf_counter()
                            self.cancel.set()
                except psutil.NoSuchProcess:
                    pass
            self.peak = max(total, self.peak)
            self.samples += 1
            self.stop.wait(0.005)


def trial(source, output, initial, expected, interrupt):
    gc.collect()
    with closing(Session(source)) as session:
        cancel = Event()
        advances = []
        before = session.state()
        observer = Monitor(cancel, interrupt)
        observer.monitor.start()
        started = perf_counter()
        try:
            result = session.edit(
                "ocr_range",
                0,
                cancel,
                lambda done, total: advances.append((perf_counter(), done, total)),
                last=8,
                language="eng",
            )
        except (InterruptedError, OcrCancelled):
            if not interrupt or not observer.request_time:
                raise
        else:
            assert not interrupt, "OCR finished despite requested cancellation"
        finally:
            end = perf_counter()
            observer.stop.set()
            observer.monitor.join()
        assert advances and advances[0][1:] == (0, 9)
        assert not any(psutil.pid_exists(pid) for pid in observer.pids)
        if interrupt:
            assert session.state() == before
            assert all(not session.doc[n - 1].get_text() for n in SCANS)
            assert not list(source.parent.rglob("*.dpapi"))
            return round((end - observer.request_time) * 1000, 2)
        assert len(observer.pids) == 4
        report = result["ocr_report"]
        assert report["recognized"] == list(SCANS)
        assert report["existing"] == EXISTING and report["blank"] == BLANK
        assert advances[-1][1:] == (9, 9)
        assert all(x[1] < y[1] and y[2] == 9 for x, y in zip(advances, advances[1:]))
        (journal,) = source.parent.rglob("*.dpapi")
        journal_size = journal.stat().st_size
        assert all(session.doc[n - 1].search_for(f"Invoice number {n + 8200}") for n in SCANS)
        save_start = perf_counter()
        session.save(output, Event())
        save_ms = (perf_counter() - save_start) * 1000
    return {
        "edit_ms": round((end - started) * 1000, 2),
        "save_ms": round(save_ms, 2),
        "baseline_mib": round(observer.baseline / 2**20, 2),
        "peak_tree_mib": round(observer.peak / 2**20, 2),
        "samples": observer.samples,
        "journal_bytes": journal_size,
        "progress_tail_ms": round((end - advances[-1][0]) * 1000, 2),
        "scores": report["scores"],
        "quality": audit(output, initial, expected),
    }


def summarize(values):
    return dict(median=round(median(values), 2), p95=sorted(values)[ceil(0.95 * len(values)) - 1])


def probe_cache(root):
    """Isolate the native render cache from OCR and independent PDFium verification."""
    source = root / "ledger.pdf"
    generate(source)
    process = psutil.Process()

    def rss():
        gc.collect()
        return round(process.memory_info().rss / 2**20, 2)

    result = {"after_fixture": rss(), "pdfium": [], "retained": [], "evicted": []}
    for _ in range(4):
        inspect_copy(source)
        result["pdfium"].append(rss())
    for policy in ("retained", "evicted"):
        for _ in range(6):
            with pdf.open(source) as doc:
                for page in doc:
                    if not page.get_texttrace():
                        page.get_pixmap(dpi=300, colorspace=pdf.csGRAY, annots=False)
            if policy == "evicted":
                pdf.TOOLS.store_shrink(100)
            result[policy].append(rss())
        pdf.TOOLS.store_shrink(100)
        result[f"after_{policy}"] = rss()
    return {"working_set_mib": result}


def measure(root, runs):
    source = root / "ledger.pdf"
    expected = generate(source)
    initial = inspect_copy(source)
    raw = source.read_bytes()
    print(f"Generated {len(raw)} bytes. Measuring warm-up and {runs} runs.", file=sys.stderr)
    attempts, cancellations = [], []
    for i in range(runs + 1):
        output = root / f"ocr-{i}.pdf"
        result = trial(source, output, initial, expected, False)
        delay = trial(source, output, initial, expected, True)
        assert source.read_bytes() == raw
        print(f"Run {i}: {result['edit_ms']} ms, cancel {delay} ms", file=sys.stderr)
        if i:
            attempts.append(result)
            cancellations.append(delay)
    fields = ["edit_ms", "save_ms", "baseline_mib", "peak_tree_mib", "progress_tail_ms"]
    return {
        "input_bytes": len(raw),
        "input_sha256": hashlib.sha256(raw).hexdigest(),
        "runs": attempts,
        "cancel_ms": cancellations,
        "summary": {field: summarize([item[field] for item in attempts]) for field in fields}
        | {"cancel_ms": summarize(cancellations)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--probe-cache", action="store_true", help="measure render cache only")
    args = parser.parse_args()
    if not __debug__ or args.runs < 1:
        parser.error("Enable assertions and request at least one run.")
    previous = os.environ.get("LOCALAPPDATA")
    with TemporaryDirectory() as tmp:
        os.environ["LOCALAPPDATA"] = tmp
        try:
            results = probe_cache(Path(tmp)) if args.probe_cache else measure(Path(tmp), args.runs)
            print(json.dumps(results, indent=2))
        finally:
            if previous is None:
                del os.environ["LOCALAPPDATA"]
            else:
                os.environ["LOCALAPPDATA"] = previous


if __name__ == "__main__":
    main()
