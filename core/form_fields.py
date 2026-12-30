"""Page-ordered navigation metadata for visible AcroForm widgets. No value reads."""

from math import isfinite
from time import monotonic

import pymupdf as pdf

from .engine import allows_copy, guard
from .page_objects import check_inheritance
from .worker import MAX_FORM_CHARS, MAX_FORM_ROWS

m = pdf.mupdf
_get = m.pdf_dict_gets
# Allow 12 bytes per escaped character, plus 300 bytes per row in a 64 MiB frame.
MAX_FIELDS = MAX_FORM_ROWS
MAX_CHARS = MAX_FORM_CHARS
MAX_NAME = 512
MAX_LABEL = 128
MAX_DEPTH = 64
_HIDDEN = pdf.PDF_ANNOT_IS_INVISIBLE | pdf.PDF_ANNOT_IS_HIDDEN | pdf.PDF_ANNOT_IS_NO_VIEW
_DAMAGED = "Cannot list fields safely. The form has invalid or repeated widget references."
_LARGE = "This form is too large to list safely. No partial list was returned."
_SIGNATURES = "Signature fields may be empty. Signatures have not been verified."
_SKIPPED = "Some controls have conditional visibility or unsupported positioning and were omitted."
_SCREEN_ONLY = (
    "Some visible fields have the print flag off. They may be missing from printed copies."
)
_LABELS = "Some field labels were withheld because they were too long or unsuitable for display."


def _kind(field_type, flags):
    if field_type == "Tx":
        return "Password" if flags & pdf.PDF_TX_FIELD_IS_PASSWORD else "Text box"
    if field_type == "Btn":
        if flags & pdf.PDF_BTN_FIELD_IS_PUSHBUTTON:
            return "Push button"
        return "Radio button" if flags & pdf.PDF_BTN_FIELD_IS_RADIO else "Checkbox"
    if field_type == "Ch":
        return "Dropdown" if flags & pdf.PDF_CH_FIELD_IS_COMBO else "List box"
    return "Signature" if field_type == "Sig" else "Unknown"


def _flags(value):
    if m.pdf_is_null(value):
        return 0
    if not m.pdf_is_int(value) or not 0 <= m.pdf_to_int64(value) <= 0xFFFFFFFF:
        raise ValueError("The form contains invalid flags.")
    return m.pdf_to_int64(value)


def _text(value, limit):
    if m.pdf_is_null(value):
        return ""
    if m.pdf_is_string(value) and m.pdf_to_str_len(value) <= 4 * limit + 2:
        # The binding truncates single-byte strings at NUL. UTF-16 uses zero
        # bytes normally and preserves embedded NULs in its decoded result.
        prefix, length = m.pdf_to_string(value)
        raw = prefix.encode("utf-8", "surrogateescape")
        if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
            if length % 2:
                raise ValueError("A field name has invalid encoding.")
        elif len(raw) != length:
            raise ValueError("A field name has invalid encoding.")
        text = m.pdf_to_text_string(value)
        if text.isprintable() and len(text) <= limit and "\ufffd" not in text:
            return text
    raise ValueError("A field name is too long or unsuitable for display.")


def _ref(obj):
    if not m.pdf_to_num(obj):
        raise ValueError(_DAMAGED)
    return m.pdf_to_num(obj), m.pdf_to_gen(obj)


def _children(array, owner, parents, cancel):
    """Index only references. Do not materialize sibling fields or their appearances."""
    if not m.pdf_is_array(array):
        raise ValueError(_DAMAGED)
    if len(parents) + m.pdf_array_len(array) > 2 * MAX_FIELDS:
        raise ValueError(_LARGE)
    for i in range(m.pdf_array_len(array)):
        guard(cancel)
        key = _ref(m.pdf_array_get(array, i))
        if key in parents:
            raise ValueError(_DAMAGED)
        parents[key] = owner


def _describe(widget, parents, warnings, cancel):
    # Walk upwards from a visible control, requiring the inverse link at every level.
    # A radio group can legitimately name several distinct widgets.
    chain, visited = [], set()
    node = widget
    while not m.pdf_is_null(node):
        guard(cancel)
        if len(chain) >= MAX_DEPTH or not m.pdf_is_dict(node):
            raise ValueError(_DAMAGED)
        key = _ref(node)
        if key in visited:
            raise ValueError(_DAMAGED)
        visited.add(key)
        parent = _get(node, "Parent")
        owner = None if m.pdf_is_null(parent) else _ref(parent)
        if key not in parents and owner is not None:
            _children(_get(parent, "Kids"), owner, parents, cancel)
        if key not in parents or parents[key] != owner:
            raise ValueError(_DAMAGED)
        chain.append(node)
        node = parent

    def inherited(key):
        for item in chain:
            value = _get(item, key)
            if not m.pdf_is_null(value):
                return value
        return m.PdfObj()

    flags = _flags(inherited("Ff"))
    kind = _kind(m.pdf_to_name(inherited("FT")), flags)
    parts = [_text(_get(item, "T"), MAX_NAME) for item in reversed(chain)]
    name = ".".join(part for part in parts if part)
    if len(name) > MAX_NAME:
        raise ValueError("A field name is too long to display.")
    label = ""
    if kind == "Signature":
        warnings.add(_SIGNATURES)
    if kind not in ("Password", "Signature", "Unknown"):
        try:
            label = _text(inherited("TU"), MAX_LABEL)
        except ValueError:
            warnings.add(_LABELS)
    return dict(
        name=name,
        label=label,
        kind=kind,
        read_only=bool(flags & pdf.PDF_FIELD_IS_READ_ONLY),
        required=bool(flags & pdf.PDF_FIELD_IS_REQUIRED),
    )


def _geometry(page):
    # Native PDF-to-display transform includes CropBox, inherited rotation and UserUnit.
    check_inheritance(page.m_internal, m.pdf_to_num(page), {})
    box, transform = m.FzRect(), m.FzMatrix()
    m.pdf_page_obj_transform(page, box, transform)
    matrix = pdf.Matrix(transform)
    visible = pdf.Rect(box) * matrix
    if not all(0 < n <= 2_000_000 for n in (visible.width, visible.height)):
        raise ValueError("Cannot position fields on this page size.")
    return matrix, pdf.Rect(0, 0, visible.width, visible.height)


def _rectangle(widget, flags, matrix, area):
    coords = _get(widget, "Rect")
    if m.pdf_array_len(coords) != 4 or not all(
        m.pdf_is_number(m.pdf_array_get(coords, n)) for n in range(4)
    ):
        raise ValueError("A form widget has invalid bounds.")
    box = pdf.Rect(m.pdf_to_rect(coords))
    if not all(map(isfinite, box)) or box.is_empty:
        raise ValueError("A form widget has invalid bounds.")
    rect = box * matrix
    if flags & pdf.PDF_ANNOT_IS_NO_ROTATE:
        # The top-left corner moves with the page but the control stays upright.
        x, y = pdf.Point(box.x0, box.y1) * matrix
        w, h = rect.width, rect.height
        if matrix.b:
            w, h = h, w
        rect = pdf.Rect(x, y, x + w, y + h)
    return area & rect


def read(session, cancel, progress):
    """List controls in page and annotation order without loading Page or Widget objects."""
    guard(cancel)
    session.unchanged()
    doc = session.doc
    if not allows_copy(session):
        raise ValueError("This document restricts copying form details.")
    native = pdf._as_pdf_document(doc)
    root = _get(m.pdf_trailer(native), "Root")
    form = _get(root, "AcroForm")
    if not m.pdf_is_null(_get(form, "XFA")):
        raise ValueError("XFA forms cannot be listed safely.")
    warnings, fields, parents, seen = set(), [], {}, set()
    if _get(root, "Perms").m_internal or _get(form, "SigFlags").m_internal:
        warnings.add(_SIGNATURES)
    if not m.pdf_is_null(form):
        _children(_get(form, "Fields"), None, parents, cancel)
    chars, count = 0, len(doc)
    deadline = monotonic() + 0.1
    for index in range(count):
        guard(cancel)
        page = m.pdf_lookup_page_obj(native, index)
        entries = _get(page, "Annots")
        if not m.pdf_is_null(entries) and not m.pdf_is_array(entries):
            raise ValueError(_DAMAGED)
        geometry = None
        for i in range(m.pdf_array_len(entries)):
            guard(cancel)
            widget = m.pdf_array_get(entries, i)
            subtype = _get(widget, "Subtype")
            if not m.pdf_is_name(subtype):
                raise ValueError(_DAMAGED)
            if m.pdf_to_name(subtype) != "Widget":
                continue
            ref = _ref(widget)
            owner = _get(widget, "P")
            if ref in seen or (not m.pdf_is_null(owner) and _ref(owner) != _ref(page)):
                raise ValueError(_DAMAGED)
            if len(seen) >= MAX_FIELDS:
                raise ValueError(_LARGE)
            seen.add(ref)
            flags = _flags(_get(widget, "F"))
            if flags & _HIDDEN:
                continue
            if (
                flags & (pdf.PDF_ANNOT_IS_NO_ZOOM | pdf.PDF_ANNOT_IS_TOGGLE_NO_VIEW)
                or _get(widget, "OC").m_internal
            ):
                warnings.add(_SKIPPED)
                continue
            if geometry is None:
                geometry = _geometry(page)
            rect = _rectangle(widget, flags, *geometry)
            if rect.is_empty:
                continue
            if not flags & pdf.PDF_ANNOT_IS_PRINT:
                warnings.add(_SCREEN_ONLY)
            field = _describe(widget, parents, warnings, cancel)
            chars += len(field["name"]) + len(field["label"])
            if chars > MAX_CHARS:
                raise ValueError(_LARGE)
            fields.append(dict(index=index, rect=list(rect), **field))
        if progress and (index + 1 == count or monotonic() >= deadline):
            progress(index + 1, count)
            deadline = monotonic() + 0.1
    guard(cancel)
    session.unchanged()
    return dict(fields=fields, warnings=sorted(warnings))
