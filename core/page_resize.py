"""Fit one visible PDF page to a new physical sheet, preserving vector artwork."""

from math import isfinite

import pymupdf as pdf

from .engine import guard
from .number_pages import _contents, _stream
from .page_crop import _annotations, _check_navigation, _geometry, _items, _number, _pages
from .page_objects import check_inheritance
from .text_layers import check_numbers

m = pdf.mupdf
_get = m.pdf_dict_gets
_UNSAFE = "Cannot safely resize this page's boxes or drawing scale."
_MARK = "Resize before adding comments. This annotation cannot be scaled safely."


def validate(op):
    if (
        op.keys() != {"kind", "page", "width", "height"}
        or op["kind"] != "resize_page"
        or any(type(op[key]) is not int for key in ("page", "width", "height"))
        or not 0 <= op["page"] < 2**31
        or not all(1200 <= op[key] <= 1440000 for key in ("width", "height"))
    ):
        raise ValueError("Use a page size from 12 to 14,400 points on each side.")


def _decimal(n):
    if not isfinite(n) or abs(n) > 10**7:
        raise ValueError(_UNSAFE)
    return f"{n:.12f}".rstrip("0").rstrip(".")


def _put_rect(node, key, rect):
    saved = m.FzRect(*rect)
    if min(rect.width, rect.height, pdf.Rect(saved).width, pdf.Rect(saved).height) <= 0 or any(
        abs(x - y) > 0.01 for x, y in zip(rect, pdf.Rect(saved))
    ):
        raise ValueError(_UNSAFE)
    m.pdf_dict_put_rect(node, pdf.PDF_NAME(key), saved)


def _target(mark, coords, transform):
    action = _get(mark, "A")
    if action.m_internal:
        action = m.pdf_copy_dict(action)
        m.pdf_dict_puts(mark, "A", action)
        owner, key = action, "D"
    else:
        owner, key = mark, "Dest"
    array = m.pdf_copy_array(_get(owner, key))
    point = pdf.Point(*coords[:2]) * transform
    for i, value in enumerate(point, 2):
        m.pdf_array_put(array, i, m.pdf_new_real(value))
    m.pdf_dict_puts(owner, key, array)


def _shape(mark, kind, rect, flags, points, transform):
    if kind not in {"Link", "Square", "Circle", "Highlight", "Underline", "StrikeOut", "Squiggly"}:
        raise ValueError(_MARK)
    if int(flags) & (pdf.PDF_ANNOT_IS_NO_ZOOM | pdf.PDF_ANNOT_IS_NO_ROTATE) or any(
        _get(mark, key).m_internal
        for key in ("IRT", "Popup", "Parent", "StructParent", "OC", "AA", "BE")
    ):
        raise ValueError(_MARK)
    if kind != "Link" and not m.pdf_is_stream(_get(_get(mark, "AP"), "N")):
        raise ValueError(_MARK)
    _put_rect(mark, "Rect", rect * transform)
    if points:
        array = m.pdf_copy_array(_get(mark, "QuadPoints"))
        for i in range(0, len(points), 2):
            point = pdf.Point(*points[i : i + 2]) * transform
            for j, value in enumerate(point):
                m.pdf_array_put(array, i + j, m.pdf_new_real(value))
        m.pdf_dict_puts(mark, "QuadPoints", array)
    for key, limit in (("Border", 3), ("RD", 4)):
        old = _get(mark, key)
        if old.m_internal:
            numbers = [_number(n) for n in _items(old, limit)]
            if len(numbers) != limit:
                raise ValueError(_MARK)
            array = m.pdf_copy_array(old)
            for i, n in enumerate(numbers):
                m.pdf_array_put(array, i, m.pdf_new_real(n * transform.a))
            m.pdf_dict_puts(mark, key, array)
    style = _get(mark, "BS")
    if style.m_internal:
        if not m.pdf_is_dict(style) or _get(style, "D").m_internal:
            raise ValueError(_MARK)
        style = m.pdf_copy_dict(style)
        width = _get(style, "W")
        m.pdf_dict_puts(
            style, "W", m.pdf_new_real((_number(width) if width.m_internal else 1) * transform.a)
        )
        m.pdf_dict_puts(mark, "BS", style)


def _links(doc, index, ref, transform, cancel):
    native = pdf._as_pdf_document(doc)
    for number, node in _pages(doc, {index}, cancel):
        entries = _get(node, "Annots")
        updated = None
        for slot, (kind, rect, flags, points, dest) in enumerate(_annotations(node, cancel)):
            incoming = dest and dest[0] == ref and dest[1] == "XYZ"
            if number != index and not incoming:
                continue
            if (m.pdf_to_num(node), m.pdf_to_gen(node)) in getattr(doc, "_import_links", {}):
                raise ValueError("Save and reopen the imported links before resizing this page.")
            if updated is None:
                updated = m.pdf_copy_array(entries)
            mark = m.pdf_copy_dict(m.pdf_array_get(entries, slot))
            if incoming:
                if kind != "Link":
                    raise ValueError(_MARK)
                _target(mark, dest[2], transform)
            if number == index:
                _shape(mark, kind, rect, flags, points, transform)
            m.pdf_dict_puts(mark, "P", node)
            m.pdf_array_put(updated, slot, m.pdf_add_object(native, mark))
        if updated is not None:
            m.pdf_dict_puts(node, "Annots", updated)


def apply(doc, op, cancel):
    guard(cancel)
    validate(op)
    index = op["page"]
    if index >= len(doc):
        raise ValueError("Choose a page in this document.")
    native = pdf._as_pdf_document(doc)
    node = m.pdf_lookup_page_obj(native, index)
    ref = m.pdf_to_num(node), m.pdf_to_gen(node)
    check_inheritance(node.m_internal, ref[0], {})
    # Resizing replaces the inherited CropBox with a drawing clip. A cut
    # number must stay blocked even after the original box disappears.
    check_numbers(doc[index], cancel)
    box, _, angle, unit, extra = _geometry(node)
    width, height = op["width"] / 100, op["height"] / 100
    if angle % 180:
        width, height = height, width
    if abs(width - box.width * unit) < 0.0051 and abs(height - box.height * unit) < 0.0051:
        raise ValueError("Choose a different page size.")
    scale = min(width / box.width, height / box.height)
    if not 0.0001 <= scale <= 10000:
        raise ValueError(_UNSAFE)
    x = (width - scale * box.width) / 2 - scale * box.x0
    y = (height - scale * box.height) / 2 - scale * box.y0
    transform = pdf.Matrix(scale, 0, 0, scale, x, y)
    media = pdf.Rect(0, 0, width, height)
    _check_navigation(doc, index, ref, angle, box, cancel)
    # Keep the original crop as a hard clip even if the new paper adds margins.
    matrix = " ".join(map(_decimal, (scale, 0, 0, scale, x, y)))
    clip = " ".join(map(_decimal, (box.x0, box.y0, box.width, box.height)))
    head = f"q\n{matrix} cm\n{clip} re W n\n".encode("ascii")
    contents = _contents(native, node, set(), cancel, head=head)
    m.pdf_array_push(contents, _stream(native, b"\nQ\n"))
    _links(doc, index, ref, transform, cancel)
    for key, area in zip(("TrimBox", "ArtBox", "BleedBox"), extra, strict=True):
        if area is not None:
            if area not in box:
                raise ValueError(_UNSAFE)
            _put_rect(node, key, area * transform)
    for key in ("MediaBox", "CropBox"):
        _put_rect(node, key, media)
    m.pdf_dict_dels(node, "UserUnit")
    m.pdf_dict_puts(node, "Contents", contents)
    doc._reset_page_refs()
    _check_navigation(doc, index, ref, angle, media, cancel)
    if doc.is_repaired or any(
        abs(a - b) > 0.01
        for a, b in zip(doc[index].rect[2:], (op["width"] / 100, op["height"] / 100))
    ):
        raise ValueError(_UNSAFE)
    guard(cancel)
