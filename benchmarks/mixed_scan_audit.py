"""Run python -m benchmarks.mixed_scan_audit for a synthetic offline range OCR audit.

Score only recognition attempts. Report missing bodies on skipped pages separately
so a clean recognition score cannot hide an incomplete search index.
"""

import json
import os
import re
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from textwrap import wrap
from threading import Event
from time import perf_counter
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFilter
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from benchmarks.ocr_range import inspect_copy, ledger
from core.engine import Session
from tests.ocr.benchmark import distance

CASES = ("clean", "noisy", "visible_footer", "hidden_fragment", "indexed_scan", "digital")
FOOTER = "Archive copy 03"
FRAGMENT = "Legacy barcode 004"


def _degrade(image):
    rng = Random(813)
    with image.rotate(0.65, resample=Image.Resampling.BICUBIC, fillcolor=255) as tilted:
        pen = ImageDraw.Draw(tilted)
        for _ in range(12000):
            pen.point((rng.randrange(image.width), rng.randrange(image.height)), rng.randrange(256))
        return tilted.filter(ImageFilter.GaussianBlur(0.85))


def generate(path):
    canvas = Canvas(str(path), pagesize=(612, 792), invariant=True)
    truth = {}
    for number, case in enumerate(CASES, 1):
        image, body = ledger(number)
        truth[number] = body
        with image:
            if case == "noisy":
                with _degrade(image) as noisy:
                    canvas.drawImage(ImageReader(noisy), 0, 0, 612, 792)
            elif case != "digital":
                canvas.drawImage(ImageReader(image), 0, 0, 612, 792)
        if case == "visible_footer":
            canvas.drawString(48, 28, FOOTER)
        if case in ("hidden_fragment", "indexed_scan", "digital"):
            layer = canvas.beginText(48, 735)
            if case != "digital":
                layer.setTextRenderMode(3)
            for line in wrap(FRAGMENT if case == "hidden_fragment" else body, width=70):
                layer.textLine(line)
            canvas.drawText(layer)
        canvas.showPage()
    canvas.save()
    return truth


def quality(reference, actual):
    """Levenshtein distance on case-sensitive text after whitespace normalization."""
    reference = " ".join(reference.split())
    actual = " ".join(actual.split())
    chars = len(reference)
    tokens = len(reference.split())
    char_errors = 0 if actual == reference else distance(reference, actual)
    word_errors = distance(reference.split(), actual.split())
    return dict(
        chars=chars,
        tokens=tokens,
        char_errors=char_errors,
        word_errors=word_errors,
        cer=round(char_errors / chars, 6),
        wer=round(word_errors / tokens, 6),
    )


def _inspect(path):
    pages = inspect_copy(path)
    with closing(PdfReader(path, strict=True)) as reader:
        assert len(pages) == len(reader.pages) == len(CASES)
        for n, page in enumerate(reader.pages, 1):
            assert " ".join(page.extract_text().split()) == pages[n][1], (CASES[n - 1], path.name)
    return pages


def _search(session, truth):
    """Probe recognizable ledger fields using only the original fixture text."""
    # A single character error in an otherwise good scan can hide an entire
    # line item. Include skipped pages to expose incomplete existing indexes.
    cancel = Event()
    results = {}
    probes = set()
    for number, text in truth.items():
        phrases = re.findall(r"Invoice number \d+|Item \d+ contained \d+", text)
        assert len(phrases) == 7
        missed = []
        wrong = {}
        for phrase in phrases:
            assert phrase not in probes, "Search probes must uniquely identify their page"
            probes.add(phrase)
            found = session.find(0, phrase, 1, cancel, lambda *_: None, all_pages=True)
            assert "resume" not in found and found["total"] == len(truth)
            hits = [index + 1 for index in found["pages"]]
            if number not in hits:
                missed.append(phrase)
            others = [page for page in hits if page != number]
            if others:
                wrong[phrase] = others
        results[CASES[number - 1]] = dict(
            queries=len(phrases),
            matched=len(phrases) - len(missed),
            missed=missed,
            wrong_pages=wrong,
        )
    return results


def _run(folder):
    source, output = folder / "mixed.pdf", folder / "searchable.pdf"
    truth = generate(source)
    raw = source.read_bytes()
    before = _inspect(source)
    assert [text for _, text in before.values()] == ["", "", FOOTER, FRAGMENT, truth[5], truth[6]]
    with closing(Session(source)) as session:
        cancel = Event()
        start = perf_counter()
        result = session.edit(
            "ocr_range", 0, cancel, lambda *_: None, last=len(CASES) - 1, language="eng"
        )
        edit_ms = (perf_counter() - start) * 1000
        report = result["ocr_report"]
        session.save(output, cancel)
    after = _inspect(output)
    with closing(Session(output)) as reopened:
        search = _search(reopened, truth)
        assert not reopened.state()["dirty"]
    assert source.read_bytes() == raw
    assert not list(folder.rglob("*.dpapi"))
    assert all(before[n][0] == after[n][0] for n in truth), "Visible page changed"
    assert sorted(report["recognized"] + report["existing"] + report["blank"]) == list(truth)
    assert all(before[n] == after[n] for n in report["existing"] + report["blank"])
    scored = {CASES[n - 1]: quality(truth[n], after[n][1]) for n in report["recognized"]}
    missing = [n for n in report["existing"] if truth[n] not in after[n][1]]
    return dict(
        cases=CASES,
        input_sha256=sha256(raw).hexdigest(),
        edit_ms=round(edit_ms, 2),
        report=report,
        quality=scored,
        reopened_search=search,
        skipped_missing_body_pages=missing,
        skipped_missing_body_count=len(missing),
    )


def audit():
    with TemporaryDirectory() as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
        return _run(Path(folder))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for independent checks.")
    print(json.dumps(audit(), indent=2))
