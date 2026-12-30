"""Verify Markdown output with two readers independent of the PDF writer."""

import re
from contextlib import closing
from threading import Event
from typing import NamedTuple

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.creation import create


class Sheet(NamedTuple):
    text: str
    links: list
    glyphs: list


def _compact(value):
    return "".join(value.split())


def _inspect(page, parsed):
    width, height = page.get_size()
    glyphs = []
    with closing(page.get_textpage()) as text, closing(page.render(scale=2)) as bitmap:
        coords = bitmap.get_posconv(page)
        content = text.get_text_range()
        assert _compact(content) == _compact(parsed.extract_text())
        with bitmap.to_pil().convert("L") as image:
            for index, char in enumerate(content):
                if char.isspace():
                    continue
                # Only BMP characters in these fixtures. Check actual ink as
                # well as the text layer, including the ends of wrapped lines.
                box = text.get_charbox(index)
                left, bottom, right, top = box
                assert 0 <= left < right <= width and 0 <= bottom < top <= height
                x, y = coords.to_bitmap(left, top)
                u, v = coords.to_bitmap(right, bottom)
                patch = image.crop((x - 1, y - 1, u + 1, v + 1))
                assert patch.getextrema()[0] < 192, (char, box)
                glyphs.append((char, box))
    links = []
    for ref in parsed.get("/Annots", []):
        annotation = ref.get_object()
        assert annotation["/Subtype"] == "/Link" and "/AA" not in annotation
        action = annotation["/A"]
        assert action["/S"] == "/URI" and "/Next" not in action
        rect = tuple(map(float, annotation["/Rect"]))
        x, y, u, v = rect
        assert 0 <= x < u <= width and 0 <= y < v <= height
        links.append((str(action["/URI"]), rect))
    return Sheet(content, links, glyphs)


def _publish(tmp_path, markdown):
    source = tmp_path / "Résumé.md"
    original = markdown.encode("utf-8")
    source.write_bytes(original)
    target = tmp_path / "Reference.pdf"
    result = create(target, Event(), lambda *_: None, markdown=source)
    assert source.read_bytes() == original
    with (
        closing(PdfReader(target, strict=True)) as reader,
        closing(pdfium.PdfDocument(target)) as document,
    ):
        assert len(reader.pages) == len(document) == result["count"]
        assert "/OpenAction" not in reader.root_object and "/AA" not in reader.root_object
        sheets = []
        for i, parsed in enumerate(reader.pages):
            assert "/AA" not in parsed
            with closing(document[i]) as page:
                sheets.append(_inspect(page, parsed))
        return sheets


def test_markdown_lists_and_unterminated_unicode(tmp_path):
    (sheet,) = _publish(
        tmp_path,
        "# Dispatch\n\n**North** and *South*\n\n- Alpha\n- Beta\n\n1. Red\n2. Blue\n\nCafé",
    )
    assert not sheet.links
    assert re.fullmatch(
        r"DispatchNorthandSouth[•●▪*-]Alpha[•●▪*-]Beta1[.)]Red2[.)]BlueCafé",
        _compact(sheet.text),
    )


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_markdown_destination_visible_and_clickable(tmp_path, scheme):
    url = f"{scheme}://example.invalid/desk?id=123&region=west"
    (sheet,) = _publish(tmp_path, f"Before\n\n[Records]({url})\n\nAfter")
    content = _compact(sheet.text)
    assert content.count(url) == 1
    assert content.index("Before") < content.index("Records") < content.index(url)
    assert content.index(url) < content.index("After")
    assert {uri for uri, _ in sheet.links} == {url}
    linked = sheet.glyphs[content.index("Records") : content.index(url) + len(url)]
    for _, (x, y, u, v) in sheet.links:
        assert any(
            x < (left + right) / 2 < u and y < (bottom + top) / 2 < v
            for _, (left, bottom, right, top) in linked
        )


def test_markdown_long_prose_and_code_wrap_inside_page(tmp_path):
    prose, code = "W" * 150, "K" * 180
    (sheet,) = _publish(tmp_path, f"{prose}\n\n```\n{code}\n```\n\n12345")
    assert _compact(sheet.text) == prose + code + "12345"
    for char in ("W", "K"):
        assert len({round(box[1]) for c, box in sheet.glyphs if c == char}) > 1
    assert not sheet.links


def test_markdown_table_repeats_headings_without_repeating_data(tmp_path):
    rows = [(f"R{i:03d}", f"Lot{i:03d}") for i in range(1, 121)]
    table = "| Ref | Lot name |\n| --- | --- |\n"
    table += "".join(f"| {ref} | {name} |\n" for ref, name in rows)
    pages = _publish(tmp_path, table)
    assert len(pages) > 1
    offset = 0
    for sheet in pages:
        assert not sheet.links
        body = _compact(sheet.text)
        count = len(re.findall(r"R[0-9]{3}", body))
        assert count > 0
        assert body == "RefLotname" + "".join(a + b for a, b in rows[offset : offset + count])
        offset += count
    assert offset == len(rows)


@pytest.mark.parametrize(
    "markup",
    [
        "[Email](mailto:desk@example.invalid)",
        "[Archive](ftp://example.invalid/report)",
        "[Local](file:///missing/report.txt)",
        "![Preview](#missing)",
        "<b>raw HTML</b>",
        "<div>block HTML</div>",
    ],
)
def test_markdown_unsupported_markup_preserves_source(tmp_path, markup):
    source = tmp_path / "Input.md"
    original = f"Title\n\n{markup}\n".encode()
    source.write_bytes(original)
    with pytest.raises(ValueError):
        create(tmp_path / "Output.pdf", Event(), lambda *_: None, markdown=source)
    assert source.read_bytes() == original
    assert list(tmp_path.iterdir()) == [source]
