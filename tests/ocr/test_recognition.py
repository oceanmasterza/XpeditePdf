"""Generated scanner targets. No font files or document samples are distributed."""

import struct
from threading import Event

import pytest

from core import ocr

from .targets import SAMPLES, scan


def overlap(box, word):
    """Intersection over union, in raster pixels."""
    x0, y0, x1, y1 = box
    w = max(0, min(x1, word.x + word.width) - max(x0, word.x))
    h = max(0, min(y1, word.y + word.height) - max(y0, word.y))
    union = (x1 - x0) * (y1 - y0) + word.width * word.height - w * h
    return w * h / union


@pytest.mark.parametrize("lang", SAMPLES)
def test_recognize_and_locate(lang):
    assert lang in ocr.available_languages(), "Stage OCR with python tools/ocr/fetch.py"
    lines = SAMPLES[lang]
    png, boxes = scan(lines)
    words = ocr.recognize(png, lang)
    assert " ".join(w.text for w in words) == " ".join(lines)
    assert all(0 <= w.confidence <= 100 for w in words)
    overlaps = [overlap(b, w) for b, w in zip(boxes, words, strict=True)]
    assert min(overlaps) > 0.8
    split = len(lines[0].split())
    assert words[0].line != words[-1].line
    assert all(w.line == words[0].line for w in words[:split])
    assert all(w.line == words[-1].line for w in words[split:])


def test_multilingual_and_blank_pages():
    png, _ = scan((SAMPLES["eng"][0], SAMPLES["spa"][1]))
    words = ocr.recognize(png, "eng+spa")
    assert words[0].text == "Invoice" and words[-1].text == "euros"
    assert ocr.recognize(scan(())[0]) == []


def test_cancel_before_start_and_during_job(monkeypatch):
    cancel = Event()
    cancel.set()
    with pytest.raises(ocr.OcrCancelled):
        ocr.recognize(b"", cancel=cancel)
    cancel.clear()
    popen = ocr.subprocess.Popen
    spawned = []

    def launch(*args, **kwargs):
        spawned.append(popen(*args, **kwargs))
        cancel.set()
        return spawned[-1]

    monkeypatch.setattr(ocr.subprocess, "Popen", launch)
    png, _ = scan(SAMPLES["eng"])
    with pytest.raises(ocr.OcrCancelled):
        ocr.recognize(png, cancel=cancel)
    assert len(spawned) == 1 and spawned[0].poll() is not None


def test_timeout():
    png, _ = scan(SAMPLES["eng"])
    with pytest.raises(ocr.OcrError, match="timed out"):
        ocr.recognize(png, timeout=0.00001)


def test_missing_or_corrupt_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "_ROOT", tmp_path)
    png, _ = scan(SAMPLES["eng"])
    assert not ocr.available_languages()
    with pytest.raises(ocr.OcrError, match="Could not load"):
        ocr.recognize(png)
    (tmp_path / "tesseract.exe").write_bytes(b"corrupted")
    with pytest.raises(ocr.OcrError, match="integrity"):
        ocr.recognize(png)


def test_malformed_or_oversized_png():
    png, _ = scan(SAMPLES["eng"])
    with pytest.raises(ocr.OcrError, match="PNG"):
        ocr.recognize(b"not a scan")
    with pytest.raises(ocr.OcrError, match="resolution"):
        ocr.recognize(png[:16] + struct.pack(">II", 12000, 12000) + png[24:])
    with pytest.raises(ocr.OcrError, match="failed"):
        ocr.recognize(png[:40])


@pytest.mark.parametrize("language", ["", "eng+eng", "xyz", "../eng", "eng+--help"])
def test_bad_language(language):
    with pytest.raises(ocr.OcrError, match="languages"):
        ocr.recognize(scan(())[0], language)


@pytest.mark.parametrize(
    "row",
    [
        "5\t1\t1\t1\t1\t1\t0\t0\t10\t10\tNaN\tbad",
        "5\t1\t1\t1\t1\t1\t0\t0\t11\t10\t95\twide",
        "5\t1\t1\t1\t1\t1\t0\t-1\t10\t10\t95\thigh",
        "5\t1\t1\t1\t1\t1\t0\t0\t10\t10\t95\tsecret\x00",
        "nonsense",
    ],
)
def test_malformed_ocr_result_fails_whole_page(row):
    page = "1\t1\t0\t0\t0\t0\t0\t0\t10\t10\t-1\t"
    valid = "5\t1\t1\t1\t1\t1\t0\t0\t10\t10\t96\tvalid"
    tsv = f"{ocr._HEADER}\n{page}\n{valid}\n{row}\n".encode()
    with pytest.raises(ocr.OcrError, match="Invalid recognition output"):
        ocr._parse(tsv, (10, 10))
