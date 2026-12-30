"""Read overlay separators after a PDF round trip, independent of the current view."""

import json
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core.engine import Session
from core.export import execute
from core.ocr.overlay import apply
from core.page_objects import page_text, view_rotation
from core.reading_order import extracted, selection_words

_EXPECTED = "Date 18 July 2026\nLeft 113\nRight 211\nNext 212\n"


def _sheet(document, angle=0):
    page = document.new_page(width=400, height=400)
    page.set_rotation(angle)
    page.draw_line((10, 10), (360, 10))
    words = []
    for line, x, y, text in (
        (1, 18, 20, "Date"),
        (1, 180, 20, "18 July 2026"),
        (2, 18, 90, "Left 113"),
        (3, 210, 90, "Right 211"),
        (4, 267, 90, "Next 212"),
    ):
        for token in text.split():
            width = len(token) * 5
            words.append(dict(text=token, line=[1, 1, line], rect=[x, y, x + width, y + 11]))
            x += width + 4
    apply(page, words)
    return page


@pytest.mark.parametrize("after", [0, 90, 180, 270])
def test_line_breaks_follow_ocr_even_with_wide_gaps_adjacent_rows_and_later_turns(tmp_path, after):
    path = tmp_path / "Order.pdf"
    with pdf.open() as doc:
        for angle in (0, 90, 180, 270):
            _sheet(doc, angle).set_rotation((angle + after) % 360)
        doc.save(path, garbage=4, deflate=True)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        for i, page in enumerate(session.doc):
            text, warnings = extracted(page)
            assert text == _EXPECTED and warnings
            canvas = session.render(i, 0.5)[0]["words"]
            assert [w[4] for w in canvas] == _EXPECTED.split()
            rotation = view_rotation(page)
            native = page_text(page, "words")
            assert canvas == [[*pdf.Rect(w[:4]) * rotation, *w[4:]] for w in native]
            chosen = " ".join(w[4] for w in canvas[:4])
            assert extracted(page, selection=chosen) == ("Date 18 July 2026", warnings)
        for fmt in ("txt", "json"):
            output = tmp_path / ("Result." + fmt)
            result = execute(
                "export", session, Event(), lambda *_: None, first=0, last=4, fmt=fmt, path=output
            )
            assert result == {"pages": 4}
            text = output.read_text(encoding="utf8")
            if fmt == "txt":
                assert text.split("\f") == [_EXPECTED] * 4
            else:
                assert json.loads(text) == [dict(page=i + 1, text=_EXPECTED) for i in range(4)]
    assert path.read_bytes() == original


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("mixed", [True, False])
def test_ordinary_text_stays_sorted_even_when_page_view_turns(angle, mixed):
    with pdf.open() as document:
        page = document.new_page()
        page.insert_text((10, 100), "Last", render_mode=3 if mixed else 0)
        page.insert_text((10, 40), "First")
        page.set_rotation(angle)
        assert selection_words(page) == page_text(page, "words", sort=True)
        text, notes = extracted(page)
        assert text == page_text(page, sort=True)
        assert text.split() == ["First", "Last"]
        assert bool(notes) == mixed


def test_crop_never_uses_words_outside_the_normal_extraction():
    with pdf.open() as document:
        page = _sheet(document)
        page.set_cropbox(pdf.Rect(0, 0, 140, 150))
        words = selection_words(page)
        assert [w[4] for w in words] == ["Date", "Left", "113"]
        text, warnings = extracted(page)
        assert warnings and text.split() == [w[4] for w in words]


def test_nonstandard_overlay_uses_text_order_and_warns():
    with pdf.open() as document:
        page = document.new_page()
        page.insert_text((40, 70), "Foreign layer", fontname="cour", render_mode=3)
        page.insert_text((40, 110), "Invoice 711", fontname="cour", render_mode=3)
        page.set_rotation(90)
        text, warnings = extracted(page)
        assert warnings
        assert text.split() == ["Foreign", "layer", "Invoice", "711"]
        assert text.split() == [w[4] for w in selection_words(page)]


def test_mixed_unrelated_layers_are_not_inserted_into_exact_selection():
    with pdf.open() as document:
        page = document.new_page()
        page.insert_text((20, 40), "Shown")
        page.insert_text((20, 100), "Omitted 999", render_mode=3)
        text, warnings = extracted(page, selection="Shown")
        assert text == "Shown" and warnings


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("trailing", [True, False])
def test_unrelated_reverse_horizontal_overlay_keeps_visual_order(angle, trailing):
    with pdf.open() as doc:
        page = doc.new_page()
        for x, word in [(180, "Three"), (110, "Two"), (40, "One")]:
            page.insert_text((x, 60), word + (" " if trailing and x != 40 else ""), render_mode=3)
        page.set_rotation(angle)
        text, warnings = extracted(page)
        assert warnings and text.split() == ["One", "Two", "Three"]
        assert [w[4] for w in selection_words(page)] == text.split()


def test_painted_header_before_hidden_text_also_warns():
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((20, 40), "Heading")
        page.insert_text((20, 80), "Layer 24", render_mode=3)
        text, warnings = extracted(page)
        assert text.split() == ["Heading", "Layer", "24"] and warnings


def test_reverse_drawn_rows_with_explicit_spaces_keep_top_to_bottom_order():
    with pdf.open() as doc:
        page = doc.new_page()
        for n, line in enumerate(("Last 211", "First 113")):
            for x, piece in zip((20, 110), line.partition(" ")[::2], strict=True):
                page.insert_text((x, 90 - 40 * n), piece + (" " if x == 20 else ""), render_mode=3)
        text, warnings = extracted(page)
        assert warnings and text.split() == ["First", "113", "Last", "211"]
        assert [w[4] for w in selection_words(page)] == text.split()


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_invisible_body_with_a_visible_header_outside_the_page(angle):
    with pdf.open() as doc:
        page = _sheet(doc, angle)
        page.insert_text((520, 420), "Off page")
        text, warnings = extracted(page)
        assert warnings and text == _EXPECTED
        assert [w[4] for w in selection_words(page)] == _EXPECTED.split()
