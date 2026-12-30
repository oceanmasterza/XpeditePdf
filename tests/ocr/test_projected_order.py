"""Independent row truth for one-word columns on intrinsic quarter-turn layers."""

import re
from contextlib import closing
from io import BytesIO
from threading import Event
from xml.etree import ElementTree

import pymupdf as pdf
import pytest
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session
from core.export import execute
from core.ocr.overlay import apply, prepare
from core.page_objects import page_text
from core.reading_order import extracted, selection_words
from core.translation import available

ROWS = (("Rent", "741"), ("Fees", "119"), ("Taxes", "842"), ("Cash", "204"))
EXPECTED = [" ".join(row) for row in ROWS]
SIZE = (320, 192)
ANGLES = (0, 90, 180, 270)


def _sheet(doc, angle):
    width, height = SIZE[::-1] if angle % 180 else SIZE
    page = doc.new_page(width=width, height=height)
    page.set_rotation(angle)
    return page


def _paint(page, x, y, value, *, hidden=False):
    page.insert_text(
        pdf.Point(x, y) * page.derotation_matrix,
        value,
        fontsize=13,
        rotate=page.rotation,
        render_mode=3 if hidden else 0,
    )


def _lines(text):
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def _check(page, expected, *, hidden):
    text, notes = extracted(page)
    assert _lines(text) == expected
    assert bool(notes) == hidden
    assert extracted(page, review=False)[0] == text
    words = selection_words(page)
    assert [word[4] for word in words] == " ".join(expected).split()
    # No extra trace characters, rewritten boxes or renumbered word IDs.
    assert sorted(words) == sorted(page_text(page, "words"))


@pytest.fixture(scope="module")
def scans(tmp_path_factory):
    # Rasterize once. Use the same Tesseract output at each angle, separating
    # OCR recognition errors from order changes introduced during extraction.
    with pdf.open() as doc:
        page = _sheet(doc, 0)
        page.draw_line((25, 28), (286, 28), color=(0, 0.4, 0.3))
        for i, (label, amount) in enumerate(ROWS):
            _paint(page, 25, 58 + i * 30, label)
            _paint(page, 225, 58 + i * 30, amount)
        image = page.get_pixmap(dpi=300).tobytes("png")
    with pdf.open() as doc:
        page = _sheet(doc, 0)
        page.insert_image(page.rect, stream=image)
        records = prepare(page, "eng", Event())
    assert sorted(w["text"] for w in records) == sorted(" ".join(EXPECTED).split())
    assert len({tuple(w["line"]) for w in records}) == len(records)
    destination = tmp_path_factory.mktemp("columns") / "Report.pdf"
    with pdf.open() as doc:
        for mixed in (False, True):
            for angle in ANGLES:
                page = _sheet(doc, angle)
                page.insert_image(page.rect, stream=image, rotate=angle)
                apply(page, records)
                if mixed:
                    _paint(page, 25, 23, "Quarterly")
        doc.save(destination, garbage=3, deflate=True)
    return destination


def test_tesseract_single_word_blocks_with_and_without_native_heading(scans, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    original = scans.read_bytes()
    with closing(Session(scans)) as session:
        for i, page in enumerate(session.doc):
            expected = (["Quarterly"] if i >= 4 else []) + EXPECTED
            _check(page, expected, hidden=True)
            data, _ = session.render(i, 1)
            assert [w[4] for w in data["words"]] == " ".join(expected).split()
            chosen = " ".join(w[4] for w in data["words"][-2:])
            assert extracted(page, selection=chosen)[0] == "Cash 204"
    assert scans.read_bytes() == original


@pytest.mark.skipif(not available("en-es"), reason="Install the optional en-es pack")
def test_real_bilingual_report_keeps_each_amount_on_its_row(scans, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    report = tmp_path / "Review.html"
    with closing(Session(scans)) as session:
        execute(
            "bilingual",
            session,
            Event(),
            lambda *_: None,
            pair="en-es",
            path=str(report),
            first=0,
            last=8,
        )
    sections = re.findall(r"<section>.*?</section>", report.read_text(encoding="utf8"), re.S)
    assert len(sections) == 8
    for index, section in enumerate(sections):
        page = ElementTree.fromstring(section)
        assert any("scan" in note.text.lower() for note in page.findall(".//aside"))
        source = [" ".join(p.text.split()) for p in page.findall(".//p[@lang='en']") if p.text]
        target = [p.text for p in page.findall(".//p[@lang='es']") if p.text]
        assert source == (["Quarterly"] if index >= 4 else []) + EXPECTED
        assert len(target) == len(source)
        for line, (_, amount) in zip(target[-4:], ROWS, strict=True):
            assert re.findall(r"\d+", line) == [amount]


@pytest.mark.parametrize("angle", ANGLES)
@pytest.mark.parametrize("layer", ["native", "hidden-first", "native-first"])
def test_amounts_drawn_column_first_under_later_page_turns(angle, layer):
    with pdf.open() as doc:
        page = _sheet(doc, angle)
        for col in (0, 1) if layer == "native-first" else (1, 0):
            for i in reversed(range(len(ROWS))):
                _paint(
                    page,
                    (25, 225)[col],
                    58 + i * 30,
                    ROWS[i][col],
                    hidden=layer != "native" and col == 1,
                )
        _paint(page, 340, 40, "Outside")
        for turn in ANGLES:
            page.set_rotation(turn)
            _check(page, EXPECTED, hidden=layer != "native")


@pytest.mark.parametrize("angle", ANGLES)
@pytest.mark.parametrize(
    "style,size,gap",
    [
        ("ordinary", 16, 29),
        ("compact", 24, 15),
        ("large", 30, 18),
        ("inline", 32, 40),
        ("scan", 14, 29),
    ],
)
def test_heading_style_preserves_financial_rows(angle, style, size, gap):
    # Draw in an independent writer. The date occupies a different native
    # text line, with a much smaller box, on the same physical baseline.
    stream = BytesIO()
    writer = Canvas(stream, pagesize=(390, 260), invariant=True)
    writer.translate(195, 130)
    writer.rotate(angle)
    writer.translate(-110, 60)
    writer.setFont("Helvetica", size)
    writer.drawString(0, 0, "Billing", mode=3 if style == "scan" else 0)
    if style == "inline":
        writer.setFont("Helvetica", 10)
        writer.drawString(155, 0, "2024", mode=3)
    writer.setFont("Helvetica", 11)
    for x, column in ((0, ("Rent", "Food", "Cash")), (170, ("907", "105", "453"))):
        for n, value in enumerate(column):
            writer.drawString(x, -gap - n * 20, value, mode=3)
    writer.save()
    with pdf.open(stream=stream.getvalue()) as doc:
        page = doc[0]
        heading = "Billing 2024" if style == "inline" else "Billing"
        _check(page, [heading, "Rent 907", "Food 105", "Cash 453"], hidden=True)
        assert not any("uncertain" in note for note in extracted(page)[1])
        if not angle:
            original = page_text(page, sort=True)
            if style == "inline":
                assert extracted(page)[0].partition("\n")[2] == original.partition("\n")[2]
                assert selection_words(page)[2:] == page_text(page, "words", sort=True)[2:]
            else:
                assert extracted(page)[0] == original
                assert selection_words(page) == page_text(page, "words", sort=True)


@pytest.mark.parametrize("case", ["visible", "different-baseline", "other-text", "earlier-row"])
def test_horizontal_repair_requires_a_leading_mixed_numeric_pair(case):
    with pdf.open() as doc:
        page = doc.new_page(width=390, height=260)
        page.insert_text((85, 70), "Billing", fontsize=32)
        page.insert_text(
            (240, 69 if case == "different-baseline" else 70),
            "Near" if case == "other-text" else "2024",
            fontsize=10,
            render_mode=0 if case == "visible" else 3,
        )
        if case == "earlier-row":
            page.insert_text((50, 18), "Previous", fontsize=10)
        assert extracted(page)[0] == page_text(page, sort=True)
        assert selection_words(page) == page_text(page, "words", sort=True)


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_equal_boxes_keep_both_words_in_source_order(angle):
    with pdf.open() as doc:
        page = _sheet(doc, angle)
        _paint(page, 225, 58, "951", hidden=True)
        _paint(page, 225, 58, "741")
        _paint(page, 25, 58, "Rent")
        # A consumer must reject a conflicting overlay. Never silently pick
        # one amount, combine its digits or order ties by lexical value.
        _check(page, ["Rent 951 741"], hidden=True)


@pytest.mark.parametrize("case", ["mixed", "staggered"])
def test_uncertain_layout_keeps_existing_fallback(case):
    with pdf.open() as doc:
        page = _sheet(doc, 90)
        _paint(page, 25, 58, "Fees")
        if case == "mixed":
            page.insert_text((45, 130), "Other direction")
        else:
            # Both neighbours sit close enough to the middle amount.
            _paint(page, 125, 64, "742")
            _paint(page, 225, 70, "Cash")
        text, warnings = extracted(page)
        assert text == page_text(page, sort=True)
        assert any("reading order is uncertain" in w.lower() for w in warnings)
        assert extracted(page, review=False) == (text, ())
        assert selection_words(page) == page_text(page, "words", sort=True)
