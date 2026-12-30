"""Create a searchable, text-only transcript from XpeditePdf word coordinates."""

import json
from bisect import bisect_left
from pathlib import Path

import pymupdf as pdf

from .creation import MAX_PAGES, _dimensions
from .engine import guard
from .storage import publish
from .workspace_store import read_local

_LIMIT = 16 * 1024**2


def _require(condition):
    if not condition:
        raise ValueError("Check the XpeditePdf word positions format, page order and coordinates.")


def _unique(items):
    result = dict(items)
    _require(len(result) == len(items))
    return result


def _parse(raw, cancel, *, xml=False):
    _require(0 < len(raw) <= _LIMIT)
    if xml:
        from .word_xml import parse

        return _validate(parse(raw, cancel), cancel)
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ValueError("Choose valid UTF-8 JSON without duplicate keys.") from None
    _require(type(data) is dict and set(data) == {"schema", "version", "unit", "pages"})
    if data["schema"] != "astra.words" or type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Use XpeditePdf word positions JSON version 1.")
    _require(data["unit"] == "pt")
    return _validate(data["pages"], cancel)


def _validate(pages, cancel):
    _require(type(pages) is list and 1 <= len(pages) <= MAX_PAGES)
    previous = 0
    total = 0
    for record in pages:
        guard(cancel)
        _require(type(record) is dict and set(record) == {"page", "width", "height", "words"})
        number = record["page"]
        _require(type(number) is int and previous < number <= 2**31 - 1)
        previous = number
        width, height = _dimensions(record["width"], record["height"], 10)
        words = record["words"]
        _require(type(words) is list and len(words) <= 4096)
        total += len(words)
        _require(total <= 100_000)
        for word in words:
            _require(type(word) is dict and set(word) == {"text", "box"})
            text, box = word["text"], word["box"]
            _require(type(text) is str and 1 <= len(text) <= 512 and text.isprintable())
            _require(not any(c.isspace() for c in text))
            _require(type(box) is list and len(box) == 4)
            _require(all(type(v) in (int, float) for v in box))
            x, y, right, bottom = box
            _require(0 <= x < right <= width and 0 <= y < bottom <= height)
            _require(right - x >= 0.1 and bottom - y >= 0.1)
        _check_overlap(words, cancel)
    return pages


def _check_overlap(words, cancel):
    # Visible overprinting is ambiguous even without a hidden OCR layer.
    # Compare only intervals that could touch. Sweep the axis with fewer
    # candidate pairs so dense rows and single-column lists both stay cheap.
    boxes = [w["box"] for w in words]

    def candidates(axis):
        starts = sorted(b[axis] for b in boxes)
        # The sum also includes every earlier interval and each box itself.
        # That offset is identical for the two axes.
        return sum(bisect_left(starts, b[axis + 2]) for b in boxes)

    if candidates(1) < candidates(0):
        boxes = [(y, x, bottom, right) for x, y, right, bottom in boxes]
    active = []
    for i, (x, y, right, bottom) in enumerate(sorted(boxes)):
        if i % 64 == 0:
            guard(cancel)
        active = [r for r in active if r[2] > x]
        for a, b, c, d in active:
            if min(right, c) - x >= 0.5 * min(right - x, c - a) and min(bottom, d) - max(
                y, b
            ) >= 0.5 * min(bottom - y, d - b):
                raise ValueError("Word positions overlap. Check the source text.")
        active.append((x, y, right, bottom))


def _draw(page, words, font, cancel):
    if not words:
        return
    page.insert_font(fontname="Astra", fontbuffer=font.buffer)
    shape = page.new_shape()
    for i, word in enumerate(words):
        if i % 128 == 0:
            guard(cancel)
        text = word["text"]
        box = pdf.Rect(word["box"])
        if not all(font.has_glyph(ord(c)) for c in text):
            raise ValueError("The transcript font cannot represent all characters.")
        size = box.height / (font.ascender - font.descender)
        origin = pdf.Point(box.x0, box.y0 + font.ascender * size)
        length = font.text_length(text, fontsize=size)
        _require(length > 0)
        matrix = pdf.Matrix(box.width / length, 1)
        # Preserve explicit word boundaries in tightly set horizontal runs.
        # Size the matrix using the word alone, excluding the separator.
        if i + 1 < len(words):
            following = pdf.Rect(words[i + 1]["box"])
            if following.x0 >= box.x0 and following.y0 < box.y1 and following.y1 > box.y0:
                text += " "
        if (
            shape.insert_text(origin, text, fontname="Astra", fontsize=size, morph=(origin, matrix))
            != 1
        ):
            raise ValueError("Could not fit a word on the page.")
    shape.commit()


def _verify(staged, pages, cancel):
    with pdf.open(staged) as doc:
        if not doc.is_pdf or doc.is_repaired or len(doc) != len(pages):
            raise ValueError("Could not verify the transcript page count.")
        for page, record in zip(doc, pages, strict=True):
            guard(cancel)
            _require(abs(page.rect.width - record["width"]) < 0.002)
            _require(abs(page.rect.height - record["height"]) < 0.002)
            actual = page.get_text("words", sort=False)
            expected = record["words"]
            if len(actual) != len(expected) or any(
                token[4] != word["text"]
                or any(abs(a - b) > 0.25 for a, b in zip(token[:4], word["box"], strict=True))
                for token, word in zip(actual, expected, strict=True)
            ):
                raise ValueError("Could not verify the transcript text and word positions.")


def create_transcript(final, source, cancel, progress, *, xml=False):
    suffix = ".xml" if xml else ".json"
    if not isinstance(source, (str, Path)) or Path(source).suffix.lower() != suffix:
        raise ValueError("Choose a local word positions file.")
    with read_local(Path(source).absolute()) as stream:
        raw = stream.read(_LIMIT + 1)
        pages = _parse(raw, cancel, xml=xml)
        count = len(pages)
        progress(0, count)

        def confirm():
            guard(cancel)
            stream.seek(0)
            if stream.read(_LIMIT + 1) != raw:
                raise ValueError("The word positions file changed during import.")
            guard(cancel)

        with publish(final, verify=confirm) as staged:
            with pdf.open() as doc:
                font = pdf.Font("helv")
                for i, record in enumerate(pages, 1):
                    guard(cancel)
                    page = doc.new_page(width=record["width"], height=record["height"])
                    _draw(page, record["words"], font, cancel)
                    progress(i, count)
                guard(cancel)
                doc.save(staged, garbage=1, deflate=True)
            _verify(staged, pages, cancel)
    return dict(path=str(final), count=count)
