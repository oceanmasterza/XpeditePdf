"""XpeditePdf word positions XML v1. Never resolve external resources."""

import re
from decimal import Decimal
from html import escape
from math import isfinite
from xml.parsers import expat

from .creation import MAX_PAGES
from .engine import guard

START = '<?xml version="1.0" encoding="UTF-8"?>\n<words version="1" unit="pt">\n'
END = "</words>\n"
_EDGES = ("left", "top", "right", "bottom")
_BAD = "Choose XpeditePdf word positions XML version 1 without external references."


def _decimal(value):
    # PDF coordinates are floats. Preserve round-trip precision without
    # exponent notation, which is outside the XML Schema decimal type.
    if not isfinite(value) or value < 0:
        raise ValueError("Invalid XML coordinate.")
    return format(Decimal(str(value)), "f") if value else "0"


def write_page(stream, number, bounds, words):
    stream.write(
        f'  <page number="{number}" width="{_decimal(bounds.width)}" height="{_decimal(bounds.height)}">\n'
    )
    for text, box in words:
        if not text or not text.isprintable() or any(c.isspace() for c in text):
            raise ValueError("Cannot represent a word in XML.")
        attrs = " ".join(
            f'{name}="{_decimal(value)}"' for name, value in zip(_EDGES, box, strict=True)
        )
        stream.write(f"    <word {attrs}>{escape(text)}</word>\n")
    stream.write("  </page>\n")


def _reject(*_):
    raise ValueError(_BAD)


def _value(value):
    value = value.strip(" \r\n\t")
    if len(value) > 64 or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value):
        _reject()
    return float(value)


def parse(raw, cancel):
    """Parse directly into the bounded records shared with JSON import."""
    if b"\0" in raw:
        _reject()
    parser = expat.ParserCreate(encoding="UTF-8")
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = _reject
    parser.ExternalEntityRefHandler = _reject
    parser.ProcessingInstructionHandler = _reject
    pages = []
    depth = total = 0
    chunks = []
    length = 0

    def declaration(version, encoding, standalone):
        if version != "1.0" or (encoding and encoding.lower() != "utf-8"):
            _reject()

    def start(name, attrs):
        nonlocal depth, total, length
        guard(cancel)
        if depth == 0:
            if name != "words" or attrs != {"version": "1", "unit": "pt"}:
                _reject()
        elif depth == 1:
            if (
                name != "page"
                or set(attrs) != {"number", "width", "height"}
                or len(pages) >= MAX_PAGES
            ):
                _reject()
            number = attrs["number"].strip(" \r\n\t")
            if not re.fullmatch(r"\+?[0-9]{1,10}", number):
                _reject()
            pages.append(
                dict(
                    page=int(number),
                    width=_value(attrs["width"]),
                    height=_value(attrs["height"]),
                    words=[],
                )
            )
        elif depth == 2:
            if (
                name != "word"
                or set(attrs) != set(_EDGES)
                or total >= 100_000
                or len(pages[-1]["words"]) >= 4096
            ):
                _reject()
            total += 1
            length = 0
            chunks.clear()
            pages[-1]["words"].append(dict(box=[_value(attrs[key]) for key in _EDGES]))
        else:
            _reject()
        depth += 1

    def characters(value):
        nonlocal length
        if depth == 3:
            length += len(value)
            if length > 512:
                _reject()
            chunks.append(value)
        elif value.strip(" \r\n\t"):
            _reject()

    def end(name):
        nonlocal depth
        if depth == 3:
            pages[-1]["words"][-1]["text"] = "".join(chunks)
        depth -= 1

    parser.XmlDeclHandler = declaration
    parser.StartElementHandler = start
    parser.CharacterDataHandler = characters
    parser.EndElementHandler = end
    try:
        for i in range(0, len(raw), 65536):
            guard(cancel)
            parser.Parse(raw[i : i + 65536], False)
        parser.Parse(b"", True)
    except expat.ExpatError:
        raise ValueError(_BAD) from None
    return pages
