"""Time local batch exports and independently check each page of synthetic documents.

Run python -m benchmarks.batch_documents from the project root. Use --operation text
on installations without the optional English to Spanish pack.
"""

import argparse
import json
import os
import re
from contextlib import closing
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import pypdfium2 as pdfium
from reportlab.pdfgen.canvas import Canvas

SUFFIX = {"text": "txt", "translate": "html"}
SENTINEL = b"\xffExisting output must stay unchanged.\x00"


def normalized(text):
    return " ".join(text.split())


def generate(root):
    sources = [root / folder / "Library.pdf" for folder in ("North", "Damaged", "South")]
    for path in sources:
        path.parent.mkdir()
    sources[1].write_bytes(b"%PDF-1.7\nBroken synthetic file\n")
    for path, counts in ((sources[0], (121, 122)), (sources[2], (341, 342, 343))):
        canvas = Canvas(str(path), invariant=True)
        for number in counts:
            canvas.drawString(40, 700, f"The library received {number} new books for the school.")
            canvas.showPage()
        canvas.save()
    return sources


def read_pdf(path):
    pages = []
    with closing(pdfium.PdfDocument(path)) as document:
        for page in document:
            with closing(page), closing(page.get_textpage()) as text:
                pages.append(normalized(text.get_text_bounded()))
    return pages


class Bilingual(HTMLParser):
    """Read the visible language columns, excluding headers and warning text."""

    def __init__(self):
        super().__init__()
        self.pages = []
        self.section = self.field = None
        self.finished = False

    def handle_starttag(self, tag, attrs):
        if tag == "section":
            assert self.section is None and not self.finished
            self.section = {"heading": [], "en": [], "es": []}
        elif self.section is not None and tag in ("h2", "p"):
            assert self.field is None
            self.field = "heading" if tag == "h2" else dict(attrs)["lang"]
            assert self.field in self.section

    def handle_data(self, data):
        if self.field is not None:
            self.section[self.field].append(data)

    def handle_endtag(self, tag):
        if tag in ("h2", "p"):
            self.field = None
        elif tag == "section":
            assert self.field is None and self.section is not None
            self.pages.append({k: normalized(" ".join(v)) for k, v in self.section.items()})
            self.section = None
        elif tag == "html":
            assert self.section is None
            self.finished = True


def inspect_output(path, expected):
    text = path.read_text("utf-8-sig")
    if path.suffix == ".txt":
        assert [normalized(page) for page in text.split("\f")] == expected
        return
    html = Bilingual()
    html.feed(text)
    html.close()
    assert html.finished and len(html.pages) == len(expected)
    for n, (page, original) in enumerate(zip(html.pages, expected, strict=True), 1):
        assert page["heading"] == f"Page {n}" and page["en"] == original
        assert re.findall(r"\d+", page["es"]) == re.findall(r"\d+", original)
        assert {"biblioteca", "libros"} <= set(page["es"].casefold().split())


def snapshot(root):
    return {
        p.relative_to(root): sha256(p.read_bytes()).digest() for p in root.rglob("*") if p.is_file()
    }


def trial(sources, output, operation, prior):
    from core.batch import run

    output.mkdir()
    names = {i: f"{i:06}-{operation}.{SUFFIX[operation]}" for i in (1, 3)}
    if prior:
        (output / names[1]).write_bytes(SENTINEL)
    events = []
    start = perf_counter()
    results = run(list(sources), output, operation, progress=events.append)
    elapsed = perf_counter() - start
    statuses = ["existing" if prior else "completed", "failed", "completed"]
    assert isinstance(results, list) and len(results) == len(sources)
    assert [e["status"] for e in events if e["status"] != "running"] == statuses
    assert all(e["index"] in (1, 2, 3) for e in events)
    assert [e["index"] for e in events] == sorted(e["index"] for e in events)
    assert set(output.iterdir()) == {output / filename for filename in names.values()}
    pages = 0
    for i, (result, status) in enumerate(zip(results, statuses, strict=True), 1):
        assert type(result["index"]) is int and result["index"] == i
        assert result["status"] == status, (operation, i, result["status"], result["code"])
        assert isinstance(result["code"], str) and result["code"]
        assert result["output"] == names.get(i)
        updates = [e for e in events if e["index"] == i]
        assert updates[-1]["status"] == status
        if status == "existing":
            assert (output / names[i]).read_bytes() == SENTINEL
        if status == "completed":
            expected = read_pdf(sources[i - 1])
            assert len(expected) == (2 if i == 1 else 3) and all(expected)
            for event in updates:
                if "done" in event or "total" in event:
                    assert 0 <= event["done"] <= event["total"] == len(expected)
            inspect_output(output / names[i], expected)
            pages += len(expected)
    return dict(
        operation=operation,
        prior_output=prior,
        statuses=statuses,
        codes=[result["code"] for result in results],
        verified_pages=pages,
        elapsed_ms=round(1000 * elapsed, 2),
        pages_per_second=round(pages / elapsed, 2),
        progress_events=len(events),
    )


def benchmark(operations):
    if not __debug__:
        raise RuntimeError("Enable assertions for the batch benchmark.")
    with TemporaryDirectory() as temp, patch.dict(os.environ, LOCALAPPDATA=temp):
        root = Path(temp)
        inputs = root / "inputs"
        inputs.mkdir()
        sources = generate(inputs)
        original = snapshot(inputs)
        measurements = []
        for operation in operations:
            for prior in (False, True):
                measurements.append(trial(sources, root / f"{operation}-{prior}", operation, prior))
                assert snapshot(inputs) == original
        return dict(verified_sources=len(original), trials=measurements)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--operation", choices=SUFFIX)
    operation = parser.parse_args().operation
    print(json.dumps(benchmark([operation] if operation else SUFFIX), indent=2))
