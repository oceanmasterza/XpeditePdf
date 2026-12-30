"""One page of local navigation targets. Never send PDF actions or labels to the UI."""

import pymupdf as pdf

from .engine import guard
from .outline import _BAD_PDF, _page_index
from .page_crop import _geometry, _number, _rect
from .page_objects import check_inheritance

m = pdf.mupdf
_get = m.pdf_dict_gets
MAX_ITEMS = 512
MAX_ANNOTS = 4096
_MAX_NAME_BYTES = 1024
_FLAGS = m.PDF_ANNOT_IS_PRINT | m.PDF_ANNOT_IS_LOCKED | m.PDF_ANNOT_IS_LOCKED_CONTENTS
_ARGS = {"Fit": 0, "FitB": 0, "FitH": 1, "FitBH": 1, "FitV": 1, "FitBV": 1, "XYZ": 3, "FitR": 4}


def _placement(page):
    # The native transform includes inherited rotation, crop origin and UserUnit.
    # Loading a Page would also instantiate its links and appearances.
    check_inheritance(page.m_internal, m.pdf_to_num(page), {})
    crop = _geometry(page)[0]
    box, transform = m.FzRect(), m.FzMatrix()
    m.pdf_page_obj_transform(page, box, transform)
    matrix = pdf.Matrix(transform)
    area = crop * matrix
    if pdf.Rect(box) != crop or not all(0 < n <= 2_000_000 for n in (area.width, area.height)):
        raise ValueError("Cannot place page links reliably.")
    return crop, matrix, pdf.Rect(0, 0, area.width, area.height)


def _view_page(doc, src, dest, cache):
    """Reject malformed view parameters, though we only jump to the page."""
    if not m.pdf_is_array(dest) or m.pdf_array_len(dest) < 2:
        return None
    view = m.pdf_to_name(m.pdf_array_get(dest, 1))
    if _ARGS.get(view) != m.pdf_array_len(dest) - 2:
        return None
    args = [m.pdf_array_get(dest, i) for i in range(2, m.pdf_array_len(dest))]
    if view == "FitR":
        left, bottom, right, top = map(_number, args)
        if not (left < right and bottom < top):
            return None
    else:
        values = [None if m.pdf_is_null(arg) else _number(arg) for arg in args]
        if view == "XYZ" and values[2] is not None and values[2] < 0:
            return None
    return _page_index(doc, src, m.pdf_array_get(dest, 0), cache)


def _destination(doc, src, link, cache):
    action = _get(link, "A")
    dest = _get(link, "Dest")
    if action.m_internal:
        kind = _get(action, "Type")
        if (
            dest.m_internal
            or m.pdf_is_stream(action)
            or (kind.m_internal and m.pdf_to_name(kind) != "Action")
            or m.pdf_to_name(_get(action, "S")) != "GoTo"
            or m.pdf_dict_len(action) > 3
            or any(
                m.pdf_to_name(m.pdf_dict_get_key(action, i)) not in ("Type", "S", "D")
                for i in range(m.pdf_dict_len(action))
            )
        ):
            return None
        dest = _get(action, "D")
    if not (m.pdf_is_name(dest) or m.pdf_is_string(dest)):
        return _view_page(doc, src, dest, cache)
    if m.pdf_is_string(dest) and m.pdf_to_str_len(dest) > _MAX_NAME_BYTES:
        return None
    # Byte keys are distinct from integer page refs. Serializing the bounded
    # scalar keeps the PDF type and any embedded zero bytes in UTF-16 strings.
    key = m.fz_buffer_extract(pdf.JM_object_to_buffer(m.pdf_resolve_indirect_chain(dest), 1, 1))
    if key in cache:
        return cache[key]
    # MuPDF gives the legacy dictionary priority even for string keys in
    # the name tree. With both present, readers can disagree on the page.
    root = _get(m.pdf_trailer(src), "Root")
    if _get(root, "Dests").m_internal and _get(_get(root, "Names"), "Dests").m_internal:
        return None
    dest = m.pdf_lookup_dest(src, dest)
    if m.pdf_is_dict(dest):
        if m.pdf_is_stream(dest) or any(_get(dest, k).m_internal for k in ("S", "Next", "AA")):
            return None
        dest = _get(dest, "D")
    target = _view_page(doc, src, dest, cache)
    # Cache both hits and misses. A hex PDF string uses two bytes per source
    # byte plus delimiters. Unusually long names can still work uncached.
    if len(cache) < 2 * MAX_ITEMS and len(key) <= 2 * _MAX_NAME_BYTES + 2:
        cache[key] = target
    return target


def _item(doc, src, page, link, placement, cache):
    kind, owner, flags = (_get(link, key) for key in ("Type", "P", "F"))
    if (
        m.pdf_is_stream(link)
        or (kind.m_internal and m.pdf_to_name(kind) != "Annot")
        or (
            owner.m_internal
            and (m.pdf_to_num(owner), m.pdf_to_gen(owner))
            != (m.pdf_to_num(page), m.pdf_to_gen(page))
        )
        or (flags.m_internal and (not m.pdf_is_int(flags) or m.pdf_to_int64(flags) & ~_FLAGS))
        or any(_get(link, key).m_internal for key in ("OC", "QuadPoints", "AA", "PA"))
    ):
        return None
    crop, matrix, screen = placement
    visible = _rect(_get(link, "Rect")) & crop
    if visible.is_empty:
        return None
    rect = (visible * matrix) & screen
    if rect.is_empty:
        return None
    target = _destination(doc, src, link, cache)
    return None if target is None else [*rect, target]


def _scan(doc, index, items, cancel):
    src = pdf._as_pdf_document(doc)
    page = m.pdf_lookup_page_obj(src, index)
    annots = _get(page, "Annots")
    if not m.pdf_is_array(annots):
        return not m.pdf_is_null(annots), False
    size = m.pdf_array_len(annots)
    if not size:
        return False, False
    partial = truncated = size > MAX_ANNOTS
    placement = _placement(page)
    cache = {}
    for i in range(min(size, MAX_ANNOTS)):
        guard(cancel)
        try:
            link = m.pdf_array_get(annots, i)
            subtype = _get(link, "Subtype")
            if not m.pdf_is_name(subtype):
                partial = True
                continue
            if m.pdf_to_name(subtype) != "Link":
                continue
            item = _item(doc, src, page, link, placement, cache)
            if item is None:
                partial = True
            elif len(items) == MAX_ITEMS:
                return True, True
            else:
                items.append(item)
        except _BAD_PDF:
            partial = True
    return partial, truncated


def read(session, index, cancel):
    """Return display-point rectangles and local zero-based target pages in PDF order."""
    guard(cancel)
    session.unchanged()
    doc = session.doc
    if type(index) is not int or not 0 <= index < len(doc):
        raise ValueError("Choose a page in this document.")
    items = []
    try:
        partial, truncated = _scan(doc, index, items, cancel)
    except _BAD_PDF:
        partial, truncated = True, False
    guard(cancel)
    session.unchanged()
    result = dict(
        index=index, revision=session.revision, count=len(doc), items=items, partial=partial
    )
    if truncated:
        result["truncated"] = True
    return result
