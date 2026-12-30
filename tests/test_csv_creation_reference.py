"""Reconstruct generated tables from PDF operators and an independent renderer."""

import csv
import re
from contextlib import closing
from itertools import pairwise
from threading import Event

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.creation import create

HEADER = ["Réf.", "Dépôt", "Détail", "Valeur"]


def _rows():
    places = ["Málaga", "Québec", "Zürich", "Bogotá"]
    details = ['Lot "B", sud', "Crème; café", "", "Haut\nBas", "R&D <A>"]
    values = ["=1+2", "+007", "-3", "@desk", "001.50", ""]
    return [
        [f"R{n:03d}", places[n % len(places)], details[n % len(details)], values[n % len(values)]]
        for n in range(1, 101)
    ]


def _grid(page):
    """Recover axes from stroked vector paths, independent of the writer's layout."""
    xs, ys, path = set(), set(), []

    def visit(operator, args, matrix, _text_matrix):
        def point(x, y):
            a, b, c, d, e, f = matrix
            return round(a * x + c * y + e, 2), round(b * x + d * y + f, 2)

        if operator in (b"m", b"l"):
            path.append(point(*args))
        elif operator == b"re":
            x, y, w, h = args
            path.extend([point(x, y), point(x + w, y + h)])
        elif operator in (b"S", b"s", b"B", b"B*", b"b", b"b*"):
            xs.update(x for x, _ in path)
            ys.update(y for _, y in path)
            path.clear()
        elif operator in (b"n", b"f", b"F", b"f*"):
            path.clear()

    content = page.extract_text(visitor_operand_before=visit)
    assert len(xs) == len(HEADER) + 1 and len(ys) >= 3
    return sorted(xs), sorted(ys, reverse=True), content


def _check_page(parsed, page, expected):
    xs, ys, content = _grid(parsed)
    rows = [HEADER, *expected[: len(ys) - 2]]
    assert len(ys) == len(rows) + 1
    assert re.findall(r"R[0-9]{3}", content) == [row[0] for row in rows[1:]]
    assert all(content.count(label) == 1 for label in HEADER)
    assert "".join(content.split()) == "".join(
        part for row in rows for value in row for part in value.split()
    )
    width, height = page.get_size()
    assert 0 <= xs[0] < xs[-1] <= width and 0 <= ys[-1] < ys[0] <= height
    with closing(page.get_textpage()) as text, closing(page.render(scale=2)) as bitmap:
        coords = bitmap.get_posconv(page)
        with bitmap.to_pil().convert("L") as raster:
            for row, (top, bottom) in zip(rows, pairwise(ys), strict=True):
                for value, (left, right) in zip(row, pairwise(xs), strict=True):
                    raw = text.get_text_bounded(left, bottom, right, top)
                    actual = "\n".join(line.strip() for line in raw.strip().splitlines())
                    assert actual == value, (row[0], left, bottom, raw)
                    # Leave the grid itself out. Text must be visible even if
                    # both parsers could extract an invisible or clipped layer.
                    x, y = coords.to_bitmap(left, top)
                    u, v = coords.to_bitmap(right, bottom)
                    # Each side must have a visible rule, including the sides
                    # of empty cells. Allow a pixel for raster rounding.
                    mx, my = (x + u) // 2, (y + v) // 2
                    for a, b in ((x, my), (u, my), (mx, y), (mx, v)):
                        assert raster.crop((a - 1, b - 1, a + 2, b + 2)).getextrema()[0] < 210
                    patch = raster.crop((x + 3, y + 3, u - 3, v - 3))
                    low, high = patch.getextrema()
                    assert (high - low > 30) == bool(value), (row[0], value)

        # Everything in a cell, including the second line of a field, must
        # stay on its own side of each printed boundary.
        for position, char in enumerate(text.get_text_range()):
            if char.isspace():
                continue
            left, bottom, right, top = text.get_charbox(position)
            assert any(x < left <= right < u for x, u in pairwise(xs))
            assert any(v < bottom <= top < y for y, v in pairwise(ys))
    return len(rows) - 1


@pytest.mark.parametrize("delimiter", [",", ";", "\t"], ids=["comma", "semicolon", "tab"])
def test_reference_csv_table(tmp_path, delimiter):
    source = tmp_path / ("Relevé.tsv" if delimiter == "\t" else "Relevé.csv")
    target = tmp_path / "Table.pdf"
    rows = _rows()
    with source.open("w", newline="", encoding="utf-8-sig") as stream:
        csv.writer(stream, delimiter=delimiter).writerows([HEADER, *rows])
    original = source.read_bytes()
    result = create(target, Event(), lambda *_: None, table_csv=str(source), delimiter=delimiter)
    assert source.read_bytes() == original
    with (
        closing(PdfReader(target, strict=True)) as reader,
        closing(pdfium.PdfDocument(target)) as doc,
    ):
        assert len(doc) == len(reader.pages) == result["count"] > 1
        assert len({page.indirect_reference.idnum for page in reader.pages}) == len(doc)
        assert "/OpenAction" not in reader.root_object and "/AcroForm" not in reader.root_object
        offset = 0
        for i, parsed in enumerate(reader.pages):
            assert not parsed.get("/Annots") and "/AA" not in parsed
            with closing(doc[i]) as page:
                offset += _check_page(parsed, page, rows[offset:])
        assert offset == len(rows)
