"""Shrink one visible PDF page without moving its contents or deleting margins.

Verify the ordered raw page programs on save. This does not prove the contents of
indirect resources such as fonts, images or Form XObjects, or compare all pixels.
"""

from itertools import zip_longest
from math import isfinite
from struct import pack, unpack

import pymupdf as pdf

from . import stream_check
from .engine import guard
from .history import reindex
from .page_objects import check_inheritance

m = pdf.mupdf
_GEOMETRY = "Cannot verify this page's boxes, scale or rotation."
_NAVIGATION = "Cannot crop safely with these bookmarks, links or actions."
_ANNOTATION = "The crop could clip an annotation or link. Keep it inside the page."
_VERIFY = "Page crop verification failed. The copy was not saved."


def validate(op):
    """Check both the requested command and the persisted replay operands."""
    if (
        not isinstance(op, dict)
        or set(op) != {"kind", "page", "margins"}
        or op["kind"] != "crop_page"
        or type(op["page"]) is not int
        or op["page"] < 0
    ):
        raise ValueError("Invalid page crop.")
    sides = op["margins"]
    if (
        type(sides) is not list
        or len(sides) != 4
        or not all(type(x) is int and 0 <= x < 1000 for x in sides)
        or not any(sides)
        or sides[0] + sides[2] >= 1000
        or sides[1] + sides[3] >= 1000
    ):
        raise ValueError("Use margins in tenths of a percent. Keep part of the page.")


# Read the same limited profile from a working MuPDF dictionary or the staged
# pypdf page sequence. pypdf resolves inheritable page keys when flattening.
def _get(obj, key):
    if isinstance(obj, m.PdfObj):
        getter = m.pdf_dict_gets_inheritable if key in ("MediaBox", "Rotate") else m.pdf_dict_gets
        value = getter(obj, key)
        return value if value.m_internal else None
    return obj["/" + key] if "/" + key in obj else None


def _number(value):
    if isinstance(value, m.PdfObj):
        if not m.pdf_is_number(value):
            raise ValueError(_GEOMETRY)
        number = m.pdf_to_real(value)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        # Native reals are binary32. Compare after reading back the writer's
        # shortest decimal representation rather than rounding decimal places.
        number = unpack("<f", pack("<f", float(value)))[0]
    else:
        raise ValueError(_GEOMETRY)
    if not isfinite(number):
        raise ValueError(_GEOMETRY)
    return number


def _name(obj, key):
    value = _get(obj, key)
    if isinstance(value, m.PdfObj):
        return m.pdf_to_name(value)
    return str(value).removeprefix("/") if value is not None else ""


def _items(obj, limit):
    if isinstance(obj, m.PdfObj):
        if not m.pdf_is_array(obj) or m.pdf_array_len(obj) > limit:
            raise ValueError(_GEOMETRY)
        for i in range(m.pdf_array_len(obj)):
            yield m.pdf_array_get(obj, i)
    elif isinstance(obj, list) and len(obj) <= limit:
        yield from obj
    else:
        raise ValueError(_GEOMETRY)


def _rect(obj):
    coords = tuple(_number(v) for v in _items(obj, 4))
    if len(coords) != 4 or coords[0] >= coords[2] or coords[1] >= coords[3]:
        raise ValueError(_GEOMETRY)
    return pdf.Rect(coords)


def _geometry(node):
    if isinstance(node, m.PdfObj):
        for i in range(m.pdf_dict_len(node)):
            key = m.pdf_to_name(m.pdf_dict_get_key(node, i))
            if key in ("UserUnit", "ArtBox", "TrimBox", "BleedBox") and m.pdf_is_null(
                m.pdf_dict_get_val(node, i)
            ):
                raise ValueError(_GEOMETRY)
    media = _rect(_get(node, "MediaBox"))
    crop = _get(node, "CropBox")
    if crop is None and isinstance(node, m.PdfObj):
        inherited = m.pdf_dict_gets_inheritable(node, "CropBox")
        crop = inherited if inherited.m_internal else None
    box = media if crop is None else _rect(crop)
    scale = _get(node, "UserUnit")
    unit = 1 if scale is None else _number(scale)
    angle = _get(node, "Rotate")
    if angle is None:
        rotation = 0
    elif isinstance(angle, m.PdfObj) and m.pdf_is_int(angle):
        rotation = m.pdf_to_int64(angle)
    elif isinstance(angle, int) and not isinstance(angle, bool):
        rotation = int(angle)
    else:
        raise ValueError(_GEOMETRY)
    if not 0 < unit <= 75000 or rotation % 90 or box not in media:
        raise ValueError(_GEOMETRY)
    other = tuple(
        _rect(value) if (value := _get(node, key)) is not None else None
        for key in ("TrimBox", "ArtBox", "BleedBox")
    )
    return box, media, rotation, unit, other


def _destination(annot):
    target, action = _get(annot, "Dest"), _get(annot, "A")
    if _get(annot, "AA") is not None:
        raise ValueError(_NAVIGATION)
    if action is not None:
        if target is not None or _get(action, "Next") is not None:
            raise ValueError(_NAVIGATION)
        kind = _name(action, "S")
        if kind == "URI":
            uri = _get(action, "URI")
            if isinstance(uri, m.PdfObj):
                if not m.pdf_is_string(uri) or m.pdf_to_str_len(uri) > 8192:
                    raise ValueError(_NAVIGATION)
                uri = m.pdf_to_text_string(uri)
            if not isinstance(uri, str) or not uri:
                raise ValueError(_NAVIGATION)
            return None, kind, uri
        if kind != "GoTo":
            raise ValueError(_NAVIGATION)
        target = _get(action, "D")
        if target is None:
            raise ValueError(_NAVIGATION)
    if target is None:
        return None
    values = list(_items(target, 5))
    if len(values) not in (2, 5):
        raise ValueError(_NAVIGATION)
    page, mode, *args = values
    if isinstance(page, m.PdfObj):
        ref = (m.pdf_to_num(page), m.pdf_to_gen(page))
        if not ref[0] or _name(page, "Type") != "Page":
            raise ValueError(_NAVIGATION)
        mode = m.pdf_to_name(mode)
    else:
        ref = page.idnum, page.generation
        mode = str(mode).removeprefix("/")
    if mode == "Fit" and not args:
        return ref, mode, ()
    if mode != "XYZ" or len(args) != 3:
        raise ValueError(_NAVIGATION)
    x, y, zoom = args
    if isinstance(zoom, m.PdfObj):
        empty = m.pdf_is_null(zoom)
    else:
        from pypdf.generic import NullObject

        empty = isinstance(zoom, NullObject)
    zoom = None if empty else _number(zoom)
    if zoom is not None and zoom < 0:
        raise ValueError(_NAVIGATION)
    return ref, mode, (_number(x), _number(y), zoom)


def _annotations(node, cancel):
    entries = _get(node, "Annots")
    if entries is None:
        return
    for ref in _items(entries, 100_000):
        guard(cancel)
        annot = ref if isinstance(ref, m.PdfObj) else ref.get_object()
        flags = _get(annot, "F")
        points = _get(annot, "QuadPoints")
        try:
            destination = _destination(annot)
        except ValueError as exc:
            raise ValueError(_NAVIGATION) from exc
        yield (
            _name(annot, "Subtype"),
            _rect(_get(annot, "Rect")),
            0 if flags is None else _number(flags),
            () if points is None else tuple(_number(v) for v in _items(points, 65536)),
            destination,
        )


def _pages(doc, wanted, cancel):
    """Incoming links can originate anywhere. Skip bare pages without loading content."""
    native = pdf._as_pdf_document(doc)
    for index in range(len(doc)):
        if index % 128 == 0:
            guard(cancel)
        page = m.ll_pdf_lookup_page_obj(native.m_internal, index)
        if m.ll_pdf_dict_gets(page, "AA"):
            raise ValueError(_NAVIGATION)
        if index in wanted or m.ll_pdf_dict_gets(page, "Annots"):
            yield index, m.pdf_lookup_page_obj(native, index)


def _check_navigation(doc, index, target, angle, box, cancel):
    root = _get(m.pdf_trailer(pdf._as_pdf_document(doc)), "Root")
    names = _get(root, "Names")
    if any(
        _get(root, k) is not None for k in ("Outlines", "Dests", "OpenAction", "AA", "Threads")
    ) or (names is not None and any(_get(names, k) is not None for k in ("Dests", "JavaScript"))):
        raise ValueError(_NAVIGATION)
    for i, node in _pages(doc, {index}, cancel):
        for subtype, rect, flags, points, dest in _annotations(node, cancel):
            if dest and dest[0] == target and dest[1] == "XYZ":
                x, y, _ = dest[2]
                if not box.x0 <= x <= box.x1 or not box.y0 <= y <= box.y1:
                    raise ValueError("The crop would hide a link destination.")
            if i != index:
                continue
            if (
                not subtype
                or rect not in box
                or flags < 0
                or flags != int(flags)
                or (angle % 360 and int(flags) & pdf.PDF_ANNOT_IS_NO_ROTATE)
                or len(points) % 8
                or any(not box.x0 <= p <= box.x1 for p in points[::2])
                or any(not box.y0 <= p <= box.y1 for p in points[1::2])
            ):
                raise ValueError(_ANNOTATION)
            if subtype == "Text":
                # MuPDF keeps the icon upright even when the file omits
                # NoRotate. Its top-left anchor needs space on all four sides.
                x, y = rect.x0, rect.y1
                radius = max(16, rect.width, rect.height)
                if pdf.Rect(x - radius, y - radius, x + radius, y + radius) not in box:
                    raise ValueError("Leave room around the note for later rotation.")


def apply(doc, op, cancel):
    """Edit only the leaf dictionary on the disposable candidate revision."""
    guard(cancel)
    validate(op)
    index = op["page"]
    if index >= len(doc):
        raise ValueError("Choose a page in this document.")
    node = m.pdf_lookup_page_obj(pdf._as_pdf_document(doc), index)
    ref = m.pdf_to_num(node)
    check_inheritance(node.m_internal, ref, {})
    box, media, angle, unit, other = _geometry(node)
    area, matrix = m.FzRect(), m.FzMatrix()
    m.pdf_page_obj_transform(node, area, matrix)
    if pdf.Rect(area) != box:
        raise ValueError(_GEOMETRY)
    # The four visible edges rotate clockwise. Undo that permutation before
    # taking percentages of the native, bottom-left page box.
    sides, turn = op["margins"], int(angle % 360) // 90
    left, top, right, bottom = sides[turn:] + sides[:turn]
    raw = (
        box.x0 + box.width * left / 1000,
        box.y0 + box.height * bottom / 1000,
        box.x1 - box.width * right / 1000,
        box.y1 - box.height * top / 1000,
    )
    saved = m.FzRect(*raw)
    crop = pdf.Rect(saved)
    if min(crop.width, crop.height) * unit < 12:
        raise ValueError("Keep at least 12 points of page width and height.")
    if crop == box or crop not in box or any(abs(a - b) * unit > 0.01 for a, b in zip(raw, crop)):
        raise ValueError(_GEOMETRY)
    _check_navigation(doc, index, (ref, m.pdf_to_gen(node)), angle, crop, cancel)
    guard(cancel)
    m.pdf_dict_put_rect(node, pdf.PDF_NAME("CropBox"), saved)
    m.pdf_page_obj_transform(node, area, matrix)
    if pdf.Rect(area) != crop or _geometry(node) != (crop, media, angle, unit, other):
        raise ValueError(_GEOMETRY)
    guard(cancel)


def verify(doc, staged, past, cancel):
    """Track surviving size and crop edits across later page operations."""
    guard(cancel)
    cropped = {}
    for op in past:
        if op["kind"] in ("crop_page", "resize_page"):
            cropped[op["page"]] = True
        else:
            cropped = reindex(cropped, op)
    if not cropped:
        return
    buffer = bytearray(256 * 1024)
    checked = set()
    try:
        with stream_check.stream_document(staged, next(iter(cropped))) as probe:
            target = pdf._as_pdf_document(probe)
            for i, node in _pages(doc, cropped, cancel):
                native = m.pdf_lookup_page_obj(target, i)
                saved = native if probe is staged else staged[i]
                if i in cropped:
                    if _get(saved, "CropBox") is None or _geometry(node) != _geometry(saved):
                        raise ValueError(_VERIFY)
                    stream_check.content(node, native, saved, buffer, checked, cancel)
                for a, b in zip_longest(_annotations(node, cancel), _annotations(saved, cancel)):
                    if a != b:
                        raise ValueError(_VERIFY)
    except (
        ValueError,
        AttributeError,
        ArithmeticError,
        LookupError,
        TypeError,
        m.FzErrorBase,
    ) as exc:
        if any(op["kind"] == "resize_page" for op in past):
            raise ValueError("Resized page verification failed. The copy was not saved.") from exc
        raise ValueError(_VERIFY) from exc
    guard(cancel)
