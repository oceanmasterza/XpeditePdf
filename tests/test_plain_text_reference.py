"""Independent checks of search text, painted glyphs and page flow from UTF-8."""

import re
from contextlib import closing
from itertools import pairwise
from threading import Event
from typing import NamedTuple

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.creation import create


class Line(NamedTuple):
    text: str
    left: float
    top: float
    bottom: float


def _lines(page):
    width, height = page.get_size()
    lines = []
    with closing(page.get_textpage()) as text, closing(page.render(scale=2)) as bitmap:
        content = text.get_text_range()
        coords = bitmap.get_posconv(page)
        with bitmap.to_pil().convert("L") as image:
            if not content.strip():
                assert image.getextrema() == (255, 255)
                return []
            # The fixtures use only BMP characters. PDFium reports boxes by
            # UTF-16 index, including synthesized line breaks and spaces.
            for match in re.finditer(r"[^\r\n]+", content):
                boxes = []
                for i in range(*match.span()):
                    if content[i].isspace():
                        continue
                    box = text.get_charbox(i)
                    left, bottom, right, top = box
                    assert 0 < left < right < width and 0 < bottom < top < height
                    x, y = coords.to_bitmap(left, top)
                    u, v = coords.to_bitmap(right, bottom)
                    # Text extraction alone would also pass for invisible ink.
                    patch = image.crop((x - 1, y - 1, u + 1, v + 1))
                    assert patch.getextrema()[0] < 192, (content[i], box)
                    boxes.append(box)
                if boxes:
                    assert all(a[0] < b[0] for a, b in pairwise(boxes))
                    lines.append(
                        Line(
                            match.group().strip(),
                            boxes[0][0],
                            max(b[3] for b in boxes),
                            min(b[1] for b in boxes),
                        )
                    )
    # PDF page coordinates increase upwards. Each new line must be below
    # the preceding ink, even when wrapping or flowing onto another sheet.
    assert all(previous.bottom > following.top for previous, following in pairwise(lines))
    return lines


def _publish(tmp_path, value, encoding="utf-8"):
    source, target = tmp_path / "Résumé.txt", tmp_path / "Searchable.pdf"
    original = value.encode(encoding)
    source.write_bytes(original)
    result = create(target, Event(), lambda *_: None, plain_text=str(source))
    assert source.read_bytes() == original
    pages = []
    with (
        closing(PdfReader(target, strict=True)) as reader,
        closing(pdfium.PdfDocument(target)) as doc,
    ):
        assert len(reader.pages) == len(doc) == result["count"]
        assert len({page.indirect_reference.idnum for page in reader.pages}) == len(doc)
        for i, parsed in enumerate(reader.pages):
            with closing(doc[i]) as page:
                lines = _lines(page)
            assert parsed.extract_text().split() == [
                token for line in lines for token in line.text.split()
            ]
            pages.append(lines)
    return pages


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_searchable_unicode_and_literal_punctuation(tmp_path, encoding):
    rows = [
        "Café déjà vu à Málaga",
        "Αθήνα και Θεσσαλονίκη",
        "Москва и Казань",
        'Report <A> & "B" (2026) = 5 + 7',
    ]
    (page,) = _publish(tmp_path, "\r\n".join(rows), encoding)
    assert [line.text for line in page] == rows


def test_blank_line_occupies_one_additional_line_position(tmp_path):
    (page,) = _publish(tmp_path, "Mark one\nMark two\n\nMark ten\nMark six")
    assert [line.text for line in page] == ["Mark one", "Mark two", "Mark ten", "Mark six"]
    first, gap, last = [a.top - b.top for a, b in pairwise(page)]
    assert first > 0 and last == pytest.approx(first, abs=0.25)
    assert gap == pytest.approx(2 * first, abs=0.25)
    assert all(line.left == pytest.approx(page[0].left, abs=0.1) for line in page)


def test_form_feeds_keep_empty_pages_between_sections(tmp_path):
    pages = _publish(tmp_path, "First section\f\fThird section\nSecond line\fFourth section")
    assert [[line.text for line in page] for page in pages] == [
        ["First section"],
        [],
        ["Third section", "Second line"],
        ["Fourth section"],
    ]


def test_pagination_retains_each_source_line_once_in_order(tmp_path):
    rows = [f"Record {n:04d} for the north pier" for n in range(1, 181)]
    pages = _publish(tmp_path, "\n".join(rows))
    assert len(pages) > 1 and all(pages)
    assert [line.text for page in pages for line in page] == rows
    assert all(page[0].top == pytest.approx(pages[0][0].top, abs=0.25) for page in pages)


def test_long_latin_line_wraps_without_losing_or_repeating_words(tmp_path):
    words = [f"sample{n:03d}" for n in range(180)]
    pages = _publish(tmp_path, " ".join(words) + "\nEnd of list")
    lines = [line.text for page in pages for line in page]
    assert len(lines) > 2 and lines[-1] == "End of list"
    assert [word for line in lines[:-1] for word in line.split()] == words
