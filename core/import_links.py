"""Rebind explicit local links after all incoming page objects have been created."""

import pymupdf as pdf

from .engine import guard
from .page_crop import _annotations, _destination, _rect

m = pdf.mupdf
_get = m.pdf_dict_gets
_LINK_KEYS = {
    "Type",
    "Subtype",
    "Rect",
    "P",
    "A",
    "Dest",
    "Border",
    "BS",
    "C",
    "F",
    "H",
    "Contents",
    "NM",
    "M",
    "AP",
    "AS",
    "QuadPoints",
}
_ERROR = "Cannot copy this link. Select all target pages and use explicit local destinations."


def _keys(obj, allowed):
    if not m.pdf_is_dict(obj) or m.pdf_is_stream(obj) or m.pdf_dict_len(obj) > len(allowed):
        raise ValueError(_ERROR)
    for index in range(m.pdf_dict_len(obj)):
        if m.pdf_to_name(m.pdf_dict_get_key(obj, index)) not in allowed:
            raise ValueError(_ERROR)


class Links:
    def __init__(self, src, first, last, at):
        self.src = src
        self.first = first
        self.last = last
        self.at = at
        self.pending = []

    def prepare(self, item):
        # item is already a private shallow copy. Never graft a page pointer
        # or its parent tree, even temporarily, for a forward reference.
        _keys(item, _LINK_KEYS)
        try:
            destination = _destination(item)
        except ValueError as exc:
            raise ValueError(_ERROR) from exc
        if not destination or not destination[0]:
            raise ValueError(_ERROR)
        action = _get(item, "A")
        # MuPDF sees a null dictionary value as absent. Omit that key so
        # readers exposing explicit nulls also see a single destination.
        m.pdf_dict_dels(item, "Dest" if action.m_internal else "A")
        if action.m_internal:
            _keys(action, {"S", "D", "Type"})
            if _get(action, "Type").m_internal and m.pdf_to_name(_get(action, "Type")) != "Action":
                raise ValueError(_ERROR)
            action = m.pdf_copy_dict(action)
            m.pdf_dict_puts(item, "A", action)
            owner, key = action, "D"
        else:
            owner, key = item, "Dest"
        array = m.pdf_copy_array(_get(owner, key))
        page = m.pdf_array_get(array, 0)
        index = m.pdf_lookup_page_number(self.src, page)
        if not self.first <= index < self.last:
            raise ValueError(_ERROR)
        actual = m.pdf_lookup_page_obj(self.src, index)
        if (m.pdf_to_num(actual), m.pdf_to_gen(actual)) != destination[0]:
            raise ValueError(_ERROR)
        m.pdf_array_put(array, 0, pdf.PDF_NAME("Page"))
        m.pdf_dict_puts(owner, key, array)
        return self.at + index - self.first, destination[1:]

    def bind(self, output, dest, cancel):
        if not self.pending:
            return
        if not hasattr(output, "_import_links"):
            output._import_links = {}
        for item, (index, view) in self.pending:
            guard(cancel)
            target = m.pdf_lookup_page_obj(dest, index)
            action = _get(item, "A")
            array = _get(action, "D") if action.m_internal else _get(item, "Dest")
            m.pdf_array_put(array, 0, target)
            expected = (_ref(target), *view)
            if _destination(item) != expected:
                raise ValueError(_ERROR)
            owner = _ref(_get(item, "P"))
            output._import_links.setdefault(owner, []).append((_rect(_get(item, "Rect")), expected))


def _ref(item):
    return m.pdf_to_num(item), m.pdf_to_gen(item)


def deleting(doc, index, cancel):
    links = doc._import_links
    removed = _ref(m.pdf_lookup_page_obj(pdf._as_pdf_document(doc), index))
    for owner, items in links.items():
        guard(cancel)
        if owner != removed and any(dest[0] == removed for _, dest in items):
            raise ValueError("Deleting this page would break an imported link.")
    links.pop(removed, None)


def verify(doc, staged, cancel):
    """Compare ordered link rectangles, target identities and views after writing."""
    native = pdf._as_pdf_document(doc)
    probe = pdf._as_pdf_document(staged) if isinstance(staged, pdf.Document) else None
    try:
        for owner, expected in doc._import_links.items():
            guard(cancel)
            position = m.pdf_lookup_page_number(native, m.pdf_new_indirect(native, *owner))
            if (
                not 0 <= position < len(doc)
                or _ref(m.pdf_lookup_page_obj(native, position)) != owner
            ):
                raise ValueError(_ERROR)
            page = m.pdf_lookup_page_obj(probe, position) if probe is not None else staged[position]
            actual = [
                (rect, dest)
                for subtype, rect, _, _, dest in _annotations(page, cancel)
                if subtype == "Link"
            ]
            if actual != expected:
                raise ValueError(_ERROR)
    except (
        ValueError,
        AttributeError,
        ArithmeticError,
        LookupError,
        TypeError,
        m.FzErrorBase,
    ) as exc:
        raise ValueError("Could not verify the imported links in the saved copy.") from exc
