"""Real OCR and offline translation of four visually identical page rotations."""

import os
import re
from base64 import b64decode
from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Event
from xml.etree import ElementTree

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw, ImageFont

from core.engine import Session
from core.export import execute
from core.translation import available

ANGLES = (0, 90, 180, 270)
LINES = (
    "The library is open today.",
    "Invoice number 7821 is due on 18 July 2026.",
    "Station 14 records 125 liters.",
    "Station 29 records 740 liters.",
)
CORRECTED = tuple(line.replace("7821", "7822") for line in LINES)


def quiet(*_):
    pass


def make_scan(path, angles=ANGLES):
    canvas = Image.new("RGB", (1460, 560), "white")
    pen = ImageDraw.Draw(canvas)
    font = ImageFont.truetype(str(Path(os.environ["SystemRoot"]) / "Fonts" / "arial.ttf"), 54)
    for row, line in enumerate(LINES):
        pen.text((48, 42 + row * 118), line, font=font, fill="black")
    png = BytesIO()
    canvas.save(png, "PNG")
    width, height = (n * 72 / 300 for n in canvas.size)
    with pdf.open() as doc:
        for angle in angles:
            w, h = (height, width) if angle % 180 else (width, height)
            page = doc.new_page(width=w, height=h)
            # Counter-rotate the image so it stays upright under the page's /Rotate.
            page.insert_image(page.rect, stream=png.getvalue(), rotate=angle)
            page.set_rotation(angle)
        doc.save(path)


@pytest.fixture
def scan(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Scan.pdf"
    make_scan(path)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        pixels = session.render(0, 2)[1]
        for index, angle in enumerate(ANGLES):
            data, image = session.render(index, 2)
            assert data["rotation"] == angle and not data["words"]
            assert image == pixels
        try:
            session.edit("ocr_range", 0, Event(), quiet, last=len(ANGLES) - 1, language="eng")
            yield session, pixels
        finally:
            session.journal.clear()
    assert path.read_bytes() == original


def correct_invoice(session):
    words = session.ocr_words(1)["words"]
    assert " ".join(w["text"] for w in words) == " ".join(LINES)
    pos = next(i for i, w in enumerate(words) if w["text"] == "7821")
    session.edit("correct_ocr", 1, Event(), quiet, changes=[dict(word=pos, text="7822")])
    assert session.ocr_words(1)["words"][pos]["corrected"]
    return pos


def digits(text):
    return re.findall(r"\d+", text)


def check_order(text, expected):
    assert digits(text) == digits(" ".join(expected))
    assert " ".join(text.split()) == " ".join(expected)


def check_selection(session, pixels, corrected=False):
    for index, angle in enumerate(ANGLES):
        data, image = session.render(index, 2)
        assert image == pixels and data["rotation"] == angle
        # The canvas joins all selected words in the order supplied by render().
        selected = " ".join(word[4] for word in data["words"])
        check_order(selected, CORRECTED if corrected and index == 1 else LINES)


def check_saved_text(raw, angles=ANGLES):
    with closing(pdfium.PdfDocument(raw)) as doc:
        assert len(doc) == len(angles)
        for index, angle in enumerate(angles):
            with closing(doc[index]) as page, closing(page.get_textpage()) as text:
                assert page.get_rotation() == angle
                check_order(text.get_text_range(), LINES)


def test_ocr_selection_correction_undo_and_saved_text(scan, tmp_path):
    session, pixels = scan
    check_selection(session, pixels)
    pos = correct_invoice(session)
    check_selection(session, pixels, corrected=True)
    session.edit("undo", 1, Event(), quiet)
    assert not session.ocr_words(1)["words"][pos]["corrected"]
    check_selection(session, pixels)
    saved = tmp_path / "Searchable.pdf"
    session.save(saved, Event())
    raw = saved.read_bytes()
    check_saved_text(raw)
    with closing(Session(saved)) as reopened:
        check_selection(reopened, pixels)
    assert saved.read_bytes() == raw


def check_translation(source, target, warnings, expected):
    def lines(text):
        return tuple(" ".join(line.split()) for line in text.splitlines() if line.strip())

    assert lines(source) == expected
    assert "biblioteca" in target.lower()
    assert [digits(line) for line in lines(target)] == [digits(line) for line in expected]
    assert any(
        ("Check" in message or "Review" in message)
        and ("scan" in message.lower() or "ocr" in message.lower())
        for message in warnings
    )


def check_scan_section(page, number):
    assert page.findtext("h2") == f"Page {number}"
    assert [label.text for label in page.findall(".//b")] == ["English", "Spanish"]
    rows = page.findall(".//p")
    assert [row.get("lang") for row in rows] == ["en", "es"] * len(LINES)
    check_translation(
        "\n".join(row.text or "" for row in rows[::2]),
        "\n".join(row.text or "" for row in rows[1::2]),
        [note.text or "" for note in page.findall(".//aside")],
        LINES,
    )


def check_report(session, path, pixels):
    result = execute(
        "bilingual",
        session,
        Event(),
        quiet,
        pair="en-es",
        path=str(path),
        first=0,
        last=len(ANGLES),
        illustrated=True,
    )
    sections = re.findall(r"<section>.*?</section>", path.read_text(encoding="utf8"), re.S)
    assert len(sections) == result["pages"] == len(ANGLES)
    for number, fragment in enumerate(sections, 1):
        page = ElementTree.fromstring(fragment)
        check_scan_section(page, number)
        (image,) = page.findall(".//img")
        encoded = image.attrib["src"].removeprefix("data:image/png;base64,")
        with Image.open(BytesIO(b64decode(encoded, validate=True))) as png:
            assert png.format == "PNG" and png.mode == "RGB" and png.tobytes() == pixels


@pytest.mark.skipif(not available("en-es"), reason="Install the optional en-es pack")
def test_ocr_translation_and_illustrated_range_before_and_after_save(scan, tmp_path):
    session, pixels = scan
    correct_invoice(session)
    result = execute("translate", session, Event(), quiet, pair="en-es", index=1, text="")
    check_translation(result["source"], result["translation"], result["warnings"], CORRECTED)
    session.edit("undo", 1, Event(), quiet)
    check_report(session, tmp_path / "Active.html", pixels)
    saved = tmp_path / "Searchable.pdf"
    session.save(saved, Event())
    raw = saved.read_bytes()
    with closing(Session(saved)) as reopened:
        result = execute("translate", reopened, Event(), quiet, pair="en-es", index=3, text="")
        check_translation(result["source"], result["translation"], result["warnings"], LINES)
        check_report(reopened, tmp_path / "Reopened.html", pixels)
    assert saved.read_bytes() == raw
