"""Verify the pinned writer's session-owned PDF Ink annotations before publication."""

from hashlib import sha256
from io import BytesIO
from math import isfinite
from struct import pack

import pymupdf as pdf

from .engine import guard
from .page_crop import _geometry

m = pdf.mupdf
_ERROR = "Could not verify the freehand drawing."


def _native(item, has_comment):
    get = m.pdf_dict_gets
    border = get(item, "BS")
    flags = get(item, "F")
    text = get(item, "Contents")
    if not (
        m.pdf_is_indirect(item)
        and m.pdf_is_string(get(item, "NM"))
        and m.pdf_is_int(flags)
        and m.pdf_to_int64(flags) == 4
        and m.pdf_dict_len(border) == 2
        and m.pdf_to_name(get(border, "S")) == "S"
        and (m.pdf_is_string(text) if has_comment else not text.m_internal)
    ):
        raise ValueError(_ERROR)

    def number(value):
        if not m.pdf_is_number(value) or m.pdf_is_indirect(value):
            raise ValueError(_ERROR)
        return m.pdf_to_real(value)

    def array(value, length):
        if m.pdf_is_indirect(value) or m.pdf_array_len(value) != length:
            raise ValueError(_ERROR)
        return (m.pdf_array_get(value, i) for i in range(length))

    return number(get(border, "W")), get, number, array


def _independent(item, has_comment):
    from pypdf.generic import ArrayObject, FloatObject, NameObject, NumberObject, TextStringObject

    border = item["/BS"]
    if not (
        item.indirect_reference is not None
        and isinstance(item["/NM"], TextStringObject)
        and isinstance(item["/F"], NumberObject)
        and item["/F"] == 4
        and set(border) == {"/S", "/W"}
        and isinstance(border["/S"], NameObject)
        and border["/S"] == "/S"
        and (
            isinstance(item["/Contents"], TextStringObject)
            if has_comment
            else "/Contents" not in item
        )
    ):
        raise ValueError(_ERROR)

    def number(value):
        if not isinstance(value, (FloatObject, NumberObject)):
            raise ValueError(_ERROR)
        return float(value)

    def array(value, length):
        if not isinstance(value, ArrayObject) or len(value) != length:
            raise ValueError(_ERROR)
        return iter(value)

    return number(border.raw_get("/W")), lambda obj, key: obj.raw_get("/" + key), number, array


def _packed(values):
    if not all(map(isfinite, values)):
        raise ValueError(_ERROR)
    # As with QuadPoints, compare the writer's real operands at binary32 precision.
    return pack(f"<{len(values)}f", *values)


def signature(page, item, appearance, program, op, cancel, *, native):
    """Match the grouped InkList, the actual painted path and the reviewed input."""
    if not op or op["kind"] != "freehand":
        raise ValueError(_ERROR)
    reader = _native if native else _independent
    width, get, number, array = reader(item, bool(op["comment"]))
    crop, media, rotation, unit, _ = _geometry(page)

    def numbers(obj, key, length):
        return tuple(number(v) for v in array(get(obj, key), length))

    def command(operator, values):
        fields = drawing.readline().split()
        if (
            len(fields) != len(values) + 1
            or fields[-1] != operator
            or _packed(tuple(map(float, fields[:-1]))) != _packed(values)
        ):
            raise ValueError(_ERROR)

    inset = numbers(item, "RD", 4)
    rect = numbers(item, "Rect", 4)
    colour = numbers(item, "C", 3)
    rgb = bytes.fromhex(op["colour"][1:])
    if (
        abs(width * unit - op["width"]) > 0.005
        or any(abs(n - 6 - width) > 0.0005 for n in inset)
        or any(
            abs(component - byte / 255) > 0.000001
            for component, byte in zip(colour, rgb, strict=True)
        )
        or rect != numbers(appearance, "BBox", 4)
        or numbers(appearance, "Matrix", 6) != (1, 0, 0, 1, 0, 0)
    ):
        raise ValueError(_ERROR)
    drawing = BytesIO(program)
    command(b"w", (width,))
    command(b"RG", colour)
    if drawing.readline() != b"1 J\n" or drawing.readline() != b"1 j\n":
        raise ValueError(_ERROR)

    # A subsequent page crop shifts the working origin, not the raw PDF path.
    # Check each offset in physical points and bind *absolute* raw positions,
    # page geometry and every pen lift to the live revision for staged comparison.
    digest = sha256(_packed((*media, *crop, unit, rotation, width, *inset)))
    strokes = op["strokes"]
    paths = array(get(item, "InkList"), len(strokes))
    origin = None
    x0 = y0 = float("inf")
    x1 = y1 = -x0
    for path, stroke in zip(paths, strokes, strict=True):
        coordinates = array(path, 2 * len(stroke))
        digest.update(pack("<I", len(stroke)))
        for i, (px, py) in enumerate(stroke):
            if i % 128 == 0:
                guard(cancel)
            x, y = number(next(coordinates)), number(next(coordinates))
            digest.update(_packed((x, y)))
            command(b"l" if i else b"m", (x, y))
            if origin is None:
                origin = x * unit - px, y * unit + py
            if abs(x * unit - px - origin[0]) > 0.011 or abs(y * unit + py - origin[1]) > 0.011:
                raise ValueError(_ERROR)
            x0, y0, x1, y1 = min(x, x0), min(y, y0), max(x, x1), max(y, y1)
    if drawing.read() != b"S\n":
        raise ValueError(_ERROR)
    expected = (x0 - inset[0], y0 - inset[1], x1 + inset[2], y1 + inset[3])
    # The extra appearance padding can extend beyond the sheet. The actual
    # stroked line, including the round ends, must remain visible. Allow one
    # binary32 rounding of the derived padding on very large scales. Live and
    # staged /Rect and /BBox values are still compared exactly by mark_verify.
    margin = min(x0 - crop.x0, y0 - crop.y0, crop.x1 - x1, crop.y1 - y1)
    if margin * unit < op["width"] / 2 - 0.005 or any(
        abs(a - b) > 0.005 / unit + abs(b) * 2**-23 for a, b in zip(rect, expected, strict=True)
    ):
        raise ValueError(_ERROR)
    guard(cancel)
    return digest.digest()
