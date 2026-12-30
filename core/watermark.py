"""Astra running text programs. Keep original graphics streams and resources intact."""

import re
from hashlib import sha256
from math import cos, isfinite, radians, sin

import pymupdf as pdf

from .engine import guard
from .page_crop import _geometry

m = pdf.mupdf
_MARK = b"%AstraRunningV1 "
_RESET = b"\nn Q\n"
_NAME = rb"AstraNumber[0-9a-f]{24}(?:_[0-9]+)?"
_PROGRAM = re.compile(
    rb"\nn Q\nq\n(0 g|/" + _NAME + rb" gs\n0\.35 g)\nBT\n/(" + _NAME + rb") ([1-9][0-9]{0,2}) Tf\n"
    rb"(?:-?[0-9]+\.[0-9]{10} ){6}Tm\n<((?:[0-9a-f]{2}){1,128})> Tj\nET\nQ\n"
)
_BAD = "Cannot verify this running text. No changes were made."


def marked(category, body):
    """A format and integrity check only. It gives no proof of authorship."""
    key = category.encode("ascii")
    return _MARK + key + b" " + sha256(key + body).hexdigest().encode("ascii") + b"\n" + body


def _category(native, ref):
    # Inspect at most one small program, including for compressed external PDFs.
    stream = m.pdf_open_contents_stream(native, ref)
    data = bytearray(1024)
    n = stream.fz_read(m.python_buffer_data(data), len(data))
    if stream.m_internal.error:
        raise ValueError(_BAD)
    raw = bytes(data[:n])
    if not raw.startswith(_MARK):
        return None
    header, _, body = raw.partition(b"\n")
    name = header[len(_MARK) :].split(b" ", 1)[0]
    match = _PROGRAM.fullmatch(body)
    if (
        n == len(data)
        or name not in (b"header", b"footer", b"watermark")
        or not match
        or (name == b"watermark") != (match[1] != b"0 g")
        or not all(32 <= x <= 126 for x in bytes.fromhex(match[4].decode("ascii")))
        or raw != marked(name.decode("ascii"), body)
    ):
        raise ValueError(_BAD)
    return name.decode("ascii")


def locate(native, node, cancel):
    contents = m.pdf_dict_gets(node, "Contents")
    if not m.pdf_is_array(contents):
        return {}
    count = m.pdf_array_len(contents)
    if count > 4096:
        raise ValueError(_BAD)
    result = {}
    for i in range(count):
        guard(cancel)
        ref = m.pdf_array_get(contents, i)
        if not m.pdf_is_stream(ref) or m.pdf_dict_gets(ref, "F").m_internal:
            raise ValueError(_BAD)
        category = _category(native, ref)
        if category:
            if category in result:
                raise ValueError("More than one matching label occupies the same position.")
            result[category] = i
    return result


def remove(page, category, cancel):
    from .ink import check_ink
    from .number_pages import _program, _stream
    from .page_objects import check_rotation, page_resources

    check_rotation(page)
    check_ink(page, cancel)
    native = pdf._as_pdf_document(page.parent)
    node, _ = page_resources(page)
    index = locate(native, node, cancel).get(category)
    if index is None:
        return False
    body = m.pdf_dict_gets(node, "Contents")
    _program(native, body, set(), cancel)
    # Keep the closing graphics-state restore paired with the existing opening
    # save. Other overlays may wrap this program. Never mutate a shared stream.
    replacement = m.pdf_new_array(native, m.pdf_array_len(body))
    for i in range(m.pdf_array_len(body)):
        guard(cancel)
        ref = _stream(native, _RESET) if i == index else m.pdf_array_get(body, i)
        m.pdf_array_push(replacement, ref)
    _program(native, replacement, set(), cancel)
    m.pdf_dict_puts(node, "Contents", replacement)
    if category in locate(native, node, cancel) or page.parent.is_repaired:
        raise ValueError(_BAD)
    return True


def placement(page, node, text, angle, face):
    crop, *_ = _geometry(node)
    area, transform = m.FzRect(), m.FzMatrix()
    m.pdf_page_obj_transform(node, area, transform)
    transform = pdf.Matrix(transform)
    box = page.rect
    if (
        pdf.Rect(area) != crop
        or not all(map(isfinite, box))
        or box.x0
        or box.y0
        or max(box.width, box.height) > 2_000_000
    ):
        raise ValueError("Cannot determine the visible page area.")
    c, s = cos(radians(angle)), sin(radians(angle))
    width = face.text_length(text, fontsize=1)
    up, down = face.ascender, face.descender
    height = up - down
    size = int(
        min(
            128,
            (box.width - 48) * 0.87 / (width * c + height * s),
            (box.height - 100) * 0.87 / (width * s + height * c),
        )
    )
    if size < 9:
        raise ValueError("The watermark does not fit. Try shorter text or a different angle.")
    # In displayed coordinates a positive text angle rises to the right.
    x, y = width * size / 2, (up + down) * size / 2
    desired = pdf.Matrix(
        c, -s, -s, -c, box.width / 2 - x * c + y * s, box.height / 2 + x * s + y * c
    )
    matrix = desired * ~transform
    clip = pdf.Rect(0, down * size, width * size, up * size) * desired
    if (
        not all(map(isfinite, matrix))
        or not box.contains(clip)
        or any(abs(a - b) > 0.01 for a, b in zip(desired, matrix * transform, strict=True))
    ):
        raise ValueError("Cannot confirm the watermark position.")
    return " ".join(f"{n:.10f}" for n in matrix), size, clip


def pixels(page, clip):
    scale = min(1.5, 1400 / max(clip.width, clip.height))
    return page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=clip, colorspace=pdf.csRGB).samples
