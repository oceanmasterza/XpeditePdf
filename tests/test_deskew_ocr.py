"""Straighten tilted invoices, then check the saved OCR layer against the printed ink."""

from contextlib import closing
from io import BytesIO
from math import cos, radians, sin
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pytest
import reportlab
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader

from core.engine import Session
from core.ocr import OcrError, overlay, straighten
from tests.ocr.test_overlay import pixels_and_text

SIZE = (300, 216)  # PDF points, integral pixel counts at both 180 and 300 dpi.
LINES = {
    "eng": (
        "Invoice number 7821",
        "25 filters at 9.50 USD",
        "Delivery fee 12.50 USD",
        "Total amount 250.00 USD",
        "Payment by 18 April 2026",
    ),
    "spa": (
        "Factura número 7821",
        "25 filtros a 9,50 EUR",
        "Gastos de envío 12,50 EUR",
        "Importe total 250,00 EUR",
        "Pago antes del 18 de abril de 2026",
    ),
    "fra": (
        "Facture numéro 7821",
        "25 filtres à 9,50 EUR",
        "Frais de port 12,50 EUR",
        "Montant total 250,00 EUR",
        "Paiement avant le 18 avril 2026",
    ),
    "deu": (
        "Rechnung Nummer 7821",
        "25 Filter zu 9,50 EUR",
        "Versandkosten 12,50 EUR",
        "Gesamtbetrag 250,00 EUR",
        "Zahlung bis 18. April 2026",
    ),
}


def invoice(language, tilt, dpi):
    """Positive tilt is clockwise hundredths on screen. Keep the upright word boxes."""
    image = Image.new("RGB", tuple(round(v * dpi / 72) for v in SIZE), "white")
    font_path = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
    scale = dpi / 300
    font = ImageFont.truetype(str(font_path), round(47 * scale))
    draw = ImageDraw.Draw(image)
    boxes = []
    for row, line in enumerate(LINES[language]):
        x, y = round(152 * scale), round((120 + 143 * row) * scale)
        for word in line.split():
            draw.text((x, y), word, font=font, fill="black")
            left, top, *_ = draw.textbbox((x, y), word, font=font)
            x0, y0, x1, y1 = font.getmask(word).getbbox()
            boxes.append((left + x0, top + y0, left + x1, top + y1))
            x += round(font.getlength(word + " "))
        assert x < image.width
    image = image.rotate(-tilt / 100, resample=Image.Resampling.BICUBIC, fillcolor="white")
    png = BytesIO()
    image.save(png, "PNG", dpi=(dpi, dpi))
    with pdf.open() as doc:
        page = doc.new_page(width=SIZE[0], height=SIZE[1])
        page.insert_image(page.rect, stream=png.getvalue())
        return doc.tobytes(), boxes


def _expected_boxes(boxes, dpi, tilt, turn):
    """Independent ground truth at 300 dpi, allowing the measured turn's residual tilt."""
    w, h = SIZE
    a = radians(turn / 100)
    c, s = abs(cos(a)), abs(sin(a))
    # Fit all corners within a quarter-point border.
    fit = min((w - 0.5) / (w * c + h * s), (h - 0.5) / (h * c + w * s))
    cx, cy = w * dpi / 144, h * dpi / 144
    residual = radians((tilt + turn) / 100)

    def project(x, y):
        x, y = x - cx, y - cy
        return (
            (cx + fit * (x * cos(residual) - y * sin(residual))) * 300 / dpi,
            (cy + fit * (x * sin(residual) + y * cos(residual))) * 300 / dpi,
        )

    result = []
    for x0, y0, x1, y1 in boxes:
        xs, ys = zip(*(project(x, y) for x in (x0, x1) for y in (y0, y1)))
        result.append((min(xs), min(ys), max(xs), max(ys)))
    return result


@pytest.mark.parametrize(
    "language,tilt,dpi,suggest",
    [
        ("eng", 400, 180, False),
        ("deu", -460, 180, False),
        ("spa", -360, 300, True),
        ("fra", 180, 180, True),
    ],
)
def test_straighten_then_ocr_alignment_and_prices(
    tmp_path, monkeypatch, language, tilt, dpi, suggest
):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Invoice.pdf"
    saved = tmp_path / "Searchable.pdf"
    source, boxes = invoice(language, tilt, dpi)
    path.write_bytes(source)
    expected = " ".join(LINES[language])
    cancel = Event()

    def quiet(*_):
        pass

    with closing(Session(path)) as session:
        data, preview = straighten.inspect(session, 0, session.revision, cancel, quiet)
        assert data["paper"] == list(SIZE) and not session.past
        assert (preview.width, preview.height, preview.n) == (data["width"], data["height"], 3)
        # Sparse pages can need a manual angle. Exercise both that and the actual suggestion.
        turn = data["clockwise"] if suggest else -tilt
        assert type(turn) is int and abs(turn + tilt) <= 15
        session.edit("deskew", 0, cancel, quiet, clockwise=turn)
        corrected, text = pixels_and_text(session.doc.tobytes())
        assert not text and corrected != pixels_and_text(source)[0]
        session.edit("ocr", 0, cancel, quiet, language=language)
        assert " ".join(w["text"] for w in session.ocr_words(0)["words"]) == expected
        assert all(session.doc[0].search_for(line) for line in LINES[language])
        monkeypatch.setattr(overlay, "recognize", lambda *_a, **_kw: pytest.fail("OCR replayed"))
        with pytest.raises(OcrError, match="already has text"):
            session.edit("ocr", 0, cancel, quiet, language=language)
        session.edit("undo", 0, cancel, quiet)
        assert pixels_and_text(session.doc.tobytes()) == (corrected, "")
        session.edit("redo", 0, cancel, quiet)
        session.save(saved, cancel)

    assert path.read_bytes() == source
    data = saved.read_bytes()
    boxes = _expected_boxes(boxes, dpi, tilt, turn)
    # PDFium checks every extracted word centre against the corresponding printed box.
    assert pixels_and_text(data, boxes) == (corrected, expected)
    with closing(PdfReader(BytesIO(data), strict=True)) as doc:
        page = doc.pages[0]
        assert tuple(page.mediabox) == (0, 0, *SIZE)
        assert " ".join(page.extract_text().split()) == expected


def test_field_report_sample_straighten_then_search(tmp_path):
    from benchmarks.tilted import fixture

    path, output = tmp_path / "Tilted field report.pdf", tmp_path / "Searchable report.pdf"
    fixture(path)
    source = path.read_bytes()
    cancel = Event()

    def quiet(*_):
        pass

    with closing(Session(path)) as doc:
        review, _ = straighten.inspect(doc, 0, doc.revision, cancel, quiet)
        assert review["clockwise"] == pytest.approx(250, abs=12)
        doc.edit("deskew", 0, cancel, quiet, clockwise=review["clockwise"])
        doc.edit("ocr", 0, cancel, quiet, language="eng")
        assert len(doc.doc[0].search_for("North pier")) == 5
        doc.save(output, cancel)
    assert path.read_bytes() == source
    with closing(PdfReader(output, strict=True)) as report:
        assert report.pages[0].extract_text().count("North pier") == 5
        assert not report.pages[1].extract_text()
