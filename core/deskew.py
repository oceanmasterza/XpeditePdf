"""Straighten one complete opaque scan by changing its placement, never its samples.

Initial scope is an unrestricted PDF through 1.7 with no navigation, actions,
forms, signatures, tagging or layers. A leaf must have zero-origin paper
12–14,400 points each way, no custom units, print boxes, crop or annotations,
and an optional quarter-turn. Accept one direct image draw in one short page
program, including inert ReportLab text setup. Use page review's 12 MP,
32 MiB encoded and 4 KiB program limits. Only 1/8-bit gray or RGB with
device colours or a simple embedded ICC profile up to 4 MiB. No OCR
overlays, clips, masks, JPX/JBIG2, inline images, partial scans or Forms.
"""

from math import isfinite

import pymupdf as pdf

from .engine import guard, restrictions
from .ink import check_ink
from .page_copy import _check_catalog
from .page_crop import _geometry, _pages
from .page_objects import check_rotation
from .page_review import _int, _Sheet
from .placements import check_resource
from .scan_geometry import _angle, _size, geometry

m = pdf.mupdf
_UNSUPPORTED = "Choose an uncropped page containing just one full-page opaque scan."
_PAGE = {"Type", "Parent", "Resources", "MediaBox", "CropBox", "Contents", "Rotate", "Trans"}
_STREAM = {"Length", "Filter", "DecodeParms"}
_FILTERS = {"FlateDecode", "LZWDecode", "ASCII85Decode", "ASCIIHexDecode", "RunLengthDecode"}
_MAX_PROFILE = 4 << 20
_IMAGE = _STREAM | {
    "Type",
    "Subtype",
    "Width",
    "Height",
    "ColorSpace",
    "BitsPerComponent",
    "Decode",
    "Interpolate",
    "Intent",
    "Name",
}


def validate(op):
    if (
        type(op) is not dict
        or op.keys() != {"kind", "page", "clockwise"}
        or op["kind"] != "deskew"
        or type(op["page"]) is not int
        or not 0 <= op["page"] < 2**31
    ):
        raise ValueError("Invalid scan correction.")
    _angle(op["clockwise"])


def streams(width, height, clockwise):
    """Boundaries are explicit even if the scan program ends in a comment."""
    operands = " ".join(f"{v:.10f}" for v in geometry(width, height, clockwise))
    return f"q\n{operands} cm\n".encode("ascii"), b"\nQ\n"


def _placement(page, image):
    # Read in display coordinates without temporarily rewriting /Rotate.
    display = page.get_displaylist(annots=False)
    text = pdf.TextPage(display.get_textpage(flags=pdf.TEXT_PRESERVE_IMAGES))
    images = text.extractIMGINFO()
    if (
        len(images) != 1
        or images[0]["has-mask"]
        or images[0]["colorspace"] not in (1, 3)
        or images[0]["width"] != _int(image, "Width")
        or images[0]["height"] != _int(image, "Height")
    ):
        raise ValueError(_UNSUPPORTED)
    matrix = pdf.Matrix(images[0]["transform"])
    if not all(map(isfinite, matrix)):
        raise ValueError(_UNSUPPORTED)
    return matrix


def _plain_stream(doc, obj, *, image=False):
    ref = m.pdf_to_num(obj)
    if not ref or set(doc.xref_get_keys(ref)) - (_IMAGE if image else _STREAM):
        raise ValueError(_UNSUPPORTED)
    filters = m.pdf_dict_gets(obj, "Filter")
    if not filters.m_internal:
        return
    supported = _FILTERS | {"DCTDecode", "CCITTFaxDecode"} if image else _FILTERS
    if m.pdf_is_array(filters):
        if not 1 <= m.pdf_array_len(filters) <= 4:
            raise ValueError(_UNSUPPORTED)
        for i in range(m.pdf_array_len(filters)):
            if m.pdf_to_name(m.pdf_array_get(filters, i)) not in supported:
                raise ValueError(_UNSUPPORTED)
    elif m.pdf_to_name(filters) not in supported:
        raise ValueError(_UNSUPPORTED)


def _colour(doc, owner, image, cancel):
    # Resource defaults can override even an explicit DeviceRGB or DeviceGray.
    resources = m.pdf_dict_gets_inheritable(owner, "Resources")
    spaces = m.pdf_dict_gets(resources, "ColorSpace")
    if any(m.pdf_dict_gets(spaces, key).m_internal for key in ("DefaultRGB", "DefaultGray")):
        raise ValueError(_UNSUPPORTED)
    if _int(image, "BitsPerComponent") not in (1, 8):
        raise ValueError(_UNSUPPORTED)
    space = m.pdf_dict_gets(image, "ColorSpace")
    if m.pdf_to_name(space) in ("DeviceGray", "DeviceRGB"):
        return
    if m.pdf_array_len(space) != 2 or m.pdf_to_name(m.pdf_array_get(space, 0)) != "ICCBased":
        raise ValueError(_UNSUPPORTED)
    profile = m.pdf_array_get(space, 1)
    n = _int(profile, "N")
    alternate = m.pdf_dict_gets(profile, "Alternate")
    filters = m.pdf_dict_gets(profile, "Filter")
    if (
        n not in (1, 3)
        or not m.pdf_is_stream(profile)
        or not 0 < _int(profile, "Length") <= _MAX_PROFILE
        or set(doc.xref_get_keys(m.pdf_to_num(profile))) - {"N", "Length", "Filter", "Alternate"}
        or (
            alternate.m_internal
            and m.pdf_to_name(alternate) != ("DeviceRGB" if n == 3 else "DeviceGray")
        )
        or (filters.m_internal and m.pdf_to_name(filters) != "FlateDecode")
    ):
        raise ValueError(_UNSUPPORTED)
    # Check declared profile size before a renderer can expand the stream.
    stream = m.pdf_open_stream(profile)
    data = bytearray(65536)
    length = size = 0
    while True:
        guard(cancel)
        read = stream.fz_read(m.python_buffer_data(data), len(data))
        if not read:
            break
        if not size:
            length = int.from_bytes(data[:4], "big")
            if (
                read < 128
                or length > _MAX_PROFILE
                or data[36:40] != b"acsp"
                or data[16:20] != (b"RGB " if n == 3 else b"GRAY")
            ):
                raise ValueError(_UNSUPPORTED)
        size += read
        if size > length:
            raise ValueError(_UNSUPPORTED)
    if stream.m_internal.error or not size or size != length:
        raise ValueError(_UNSUPPORTED)


def _check(page, cancel):
    doc = page.parent
    reason = restrictions(doc)
    if reason:
        raise ValueError(reason)
    _check_catalog(doc, "Straightening")
    check_rotation(page)
    native = pdf._as_pdf_document(doc)
    owner = m.pdf_lookup_page_obj(native, page.number)
    crop, media, _, unit, extra = _geometry(owner)
    transition = m.pdf_dict_gets(owner, "Trans")
    if (
        set(doc.xref_get_keys(page.xref)) - _PAGE
        or (transition.m_internal and (not m.pdf_is_dict(transition) or m.pdf_dict_len(transition)))
        or crop != media
        or media.x0
        or media.y0
        or unit != 1
        or any(extra)
    ):
        raise ValueError(_UNSUPPORTED)
    _size(media.width, media.height)
    body = m.pdf_dict_gets(owner, "Contents")
    if m.pdf_is_array(body):
        if m.pdf_array_len(body) != 1:
            raise ValueError(_UNSUPPORTED)
        body = m.pdf_array_get(body, 0)
    _plain_stream(doc, body)
    # A coordinate destination elsewhere could continue to point at the
    # old content position. Ordinary comments on other sheets can stay.
    for _, node in _pages(doc, set(), cancel):
        entries = m.pdf_dict_gets(node, "Annots")
        if not m.pdf_is_array(entries) or m.pdf_array_len(entries) > 100_000:
            raise ValueError(_UNSUPPORTED)
        for i in range(m.pdf_array_len(entries)):
            guard(cancel)
            entry = m.pdf_array_get(entries, i)
            if not m.pdf_is_dict(entry) or any(
                m.pdf_dict_gets(entry, key).m_internal for key in ("A", "AA", "Dest")
            ):
                raise ValueError("Cannot straighten a document containing links or actions.")

    # The page-review lexer accepts one named Do, balanced q/Q, matrices
    # and inert text setup. It rejects clipping, text draws and marked content.
    sheet = _Sheet(doc, page.number, bytearray(65536), cancel)
    if len(sheet.streams) != 1 or not sheet.draw or len(sheet.images) != 1:
        raise ValueError(_UNSUPPORTED)
    image = m.pdf_dict_gets(sheet.objects, sheet.draw)
    _plain_stream(doc, image, image=True)
    _colour(doc, owner, image, cancel)
    check_resource(doc, m.pdf_to_num(image))
    check_ink(page, cancel, protect_images=True)
    placement = _placement(page, image)
    a, b, c, d, _, _ = placement
    # The bounding box alone can match even for sheared or rotated artwork.
    # No tolerance here: fitting an oversized scan would expose hidden pixels.
    if (
        not ((a and d and b == c == 0) or (b and c and a == d == 0))
        or pdf.Rect(0, 0, 1, 1) * placement != page.rect
        or doc.is_repaired
    ):
        raise ValueError(_UNSUPPORTED)
    guard(cancel)
    return owner, media, body, image, placement


def _scan(page, cancel):
    guard(cancel)
    try:
        return _check(page, cancel)
    except ValueError as exc:
        if str(exc):
            raise
        raise ValueError(_UNSUPPORTED) from exc
    except (m.FzErrorBase, RuntimeError, LookupError, TypeError, ArithmeticError) as exc:
        raise ValueError(_UNSUPPORTED) from exc


def check(page, cancel):
    """Validate without changing the displayed document or retaining native objects."""
    _scan(page, cancel)


def apply(page, op, cancel):
    """Only for a disposable candidate. Never update an existing shared stream."""
    guard(cancel)
    validate(op)
    if op["page"] != page.number:
        raise ValueError("Choose the original scan again.")
    owner, media, body, image, placement = _scan(page, cancel)
    angle = op["clockwise"]
    head, tail = streams(media.width, media.height, angle)
    doc = page.parent
    native = pdf._as_pdf_document(doc)
    contents = m.pdf_new_array(native, 3)

    def new(data):
        return m.pdf_add_stream(native, pdf.JM_BufferFromBytes(data), m.pdf_new_dict(native, 1), 0)

    m.pdf_array_push(contents, new(head))
    m.pdf_array_push(contents, body)
    m.pdf_array_push(contents, new(tail))
    guard(cancel)
    m.pdf_dict_puts(owner, "Contents", contents)
    guard(cancel)
    # The display device has y down. A centre rotation commutes with /Rotate.
    box = page.rect
    expected = placement * pdf.Matrix(*geometry(box.width, box.height, -angle))
    actual = _placement(page, image)
    if (
        doc.is_repaired
        or pdf.Rect(0, 0, 1, 1) * actual not in box
        or any(abs(a - b) > 0.005 for a, b in zip(actual, expected, strict=True))
    ):
        raise ValueError("The corrected scan could not be verified on the page.")
    guard(cancel)
