"""Reopen real image-only PDF fixtures with two independent parsers."""

import io
import json
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core.ocr import OcrCancelled, OcrError, overlay

from .targets import SAMPLES, scan


def scan_pdf(lines, angle=0, margin=0):
    """Rotate ink and compensate with /Rotate to keep visible text upright."""
    data, boxes = scan(lines)
    raster = Image.open(io.BytesIO(data)).rotate(angle, expand=True)
    width, height = (n * 72 / 300 for n in raster.size)
    out = io.BytesIO()
    c = Canvas(out, pagesize=(width + 2 * margin, height + 2 * margin), invariant=True)
    c.drawImage(ImageReader(raster), margin, margin, width, height)
    c.showPage()
    c.save()
    with pdf.open(stream=out.getvalue(), filetype="pdf") as source:
        if margin:
            source[0].set_cropbox(pdf.Rect(margin, margin, width + margin, height + margin))
        source[0].set_rotation(angle)
        return source.tobytes(), boxes


def pixels_and_text(data, boxes=None):
    """Check independent extraction and alignment against known ink positions."""
    with pdfium.PdfDocument(data) as document:
        page = document[0]
        bitmap = page.render(scale=300 / 72)
        text = page.get_textpage()
        content = text.get_text_range()
        if boxes:
            pos = bitmap.get_posconv(page)
            cursor = 0
            for token, box in zip(content.split(), boxes, strict=True):
                index = content.index(token, cursor)
                cursor = index + len(token)
                charboxes = [text.get_charbox(i) for i in range(index, cursor)]
                bounds = [
                    pos.to_bitmap(x, y) for r in charboxes for x, y in ((r[0], r[1]), (r[2], r[3]))
                ]
                xs, ys = zip(*bounds)
                x, y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
                assert box[0] <= x <= box[2] and box[1] <= y <= box[3]
        return bitmap.to_pil().tobytes(), " ".join(content.split())


@pytest.mark.parametrize("language", SAMPLES)
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_searchable_copy_retains_pixels_and_alignment(language, rotation):
    lines = SAMPLES[language]
    source, boxes = scan_pdf(lines, rotation)
    expected = " ".join(lines)
    before, empty = pixels_and_text(source)
    assert not empty
    with pdf.open(stream=source, filetype="pdf") as original:
        records = overlay.prepare(original[0], language, Event())
        assert not original[0].get_text()
        assert all(0 <= record["confidence"] <= 100 for record in records)
    with pdf.open(stream=source, filetype="pdf") as revision:
        page = revision[0]
        overlay.apply(page, json.loads(json.dumps(records)))
        assert all(page.search_for(line) for line in lines)
        assert all(span["type"] == 3 for span in page.get_texttrace())
        for word, box in zip(page.get_text("words"), boxes, strict=True):
            visible = pdf.Rect(word[:4]) * page.rotation_matrix
            assert visible.x0 == pytest.approx(box[0] * 72 / 300, abs=1)
            assert visible.x1 == pytest.approx(box[2] * 72 / 300, abs=1)
            assert visible.y0 <= (box[1] + box[3]) * 36 / 300 <= visible.y1
        output = revision.tobytes(garbage=1)
        with pytest.raises(OcrError, match="already has text"):
            overlay.prepare(page, language, Event())
    after, actual = pixels_and_text(output, boxes)
    assert after == before
    assert actual == expected
    independent = PdfReader(io.BytesIO(output), strict=True)
    assert " ".join(independent.pages[0].extract_text().split()) == expected


def test_cropped_page_keeps_coordinates():
    source, boxes = scan_pdf(SAMPLES["eng"], 90, margin=18)
    with pdf.open(stream=source, filetype="pdf") as document:
        page = document[0]
        overlay.apply(page, overlay.prepare(page, "eng", Event()))
        after, text = pixels_and_text(document.tobytes(), boxes)
        assert text == " ".join(SAMPLES["eng"])
        assert after == pixels_and_text(source)[0]


def test_blank_cancel_and_existing_text_rejected():
    with pdf.open() as doc:
        page = doc.new_page(width=240, height=80)
        cancel = Event()
        cancel.set()
        with pytest.raises(OcrCancelled):
            overlay.prepare(page, "eng", cancel)
        cancel.clear()
        with pytest.raises(OcrError, match="No words"):
            overlay.prepare(page, "eng", cancel)
        page.insert_text((20, 40), "Existing content")
        with pytest.raises(OcrError, match="already has text"):
            overlay.prepare(page, "eng", cancel)
        assert page.get_text().strip() == "Existing content"


def test_replay_encodes_pdf_literals_and_rejects_unrepresentable_text():
    words = [
        {"text": "[<41>]", "rect": [10, 20, 60, 40], "line": [1, 1, 1]},
        {"text": "€20.00", "rect": [72, 20, 124, 40], "line": [1, 1, 1]},
    ]
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=80)
        with pytest.raises(OcrError, match="Western European"):
            overlay.apply(page, [{**words[0], "text": "東京"}])
        assert not page.get_text()
        overlay.apply(page, words)
        assert pixels_and_text(doc.tobytes())[1] == "[<41>] €20.00"


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_sideways_scan_does_not_receive_misaligned_text(angle):
    source, _ = scan_pdf(SAMPLES["eng"])
    with pdf.open(stream=source, filetype="pdf") as document:
        page = document[0]
        page.set_rotation(angle)
        with pytest.raises(OcrError, match="orientation|horizontal"):
            overlay.prepare(page, "eng", Event())
        assert not page.get_text()


def test_session_undo_redo_search_highlight_and_save(tmp_path, monkeypatch):
    from core.engine import Session

    data, boxes = scan_pdf(SAMPLES["eng"], 90)
    original = tmp_path / "scan.pdf"
    original.write_bytes(data)
    destination = tmp_path / "searchable.pdf"
    cancel = Event()
    updates = []
    session = Session(original)

    def progress(done, total):
        updates.append((done, total))

    try:
        session.edit("ocr", 0, cancel, progress, language="eng")
        assert updates == [(0, 1), (1, 1)]
        assert session.find(0, "Invoice number", 1, cancel, progress)["hits"]
        session.edit("undo", 0, cancel, progress)
        assert not session.find(0, "Invoice", 1, cancel, progress)["hits"]
        monkeypatch.setattr(overlay, "recognize", lambda *_a, **_kw: pytest.fail("OCR replayed"))
        session.edit("redo", 0, cancel, progress)
        hit = session.find(0, "Invoice", 1, cancel, progress)["hits"][0]
        assert hit[0] == pytest.approx(boxes[0][0] * 72 / 300, abs=1)
        session.edit("highlight", 0, cancel, progress, rects=[hit])
        session.save(destination, cancel)
    finally:
        session.close()
    assert original.read_bytes() == data
    copy = PdfReader(destination, strict=True)
    assert "Invoice number 7821" in copy.pages[0].extract_text()
    annot = copy.pages[0]["/Annots"][0].get_object()
    assert annot["/Subtype"] == "/Highlight"
    assert pixels_and_text(destination.read_bytes(), boxes)[1] == " ".join(SAMPLES["eng"])
