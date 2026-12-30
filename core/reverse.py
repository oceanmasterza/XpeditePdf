"""Reverse an inclusive range on the disposable working revision.

A PDF destination normally references the page object itself. Keep those
objects, all intermediate /Pages nodes and the original catalog in place.
Only change existing leaf positions, with explicit inheritance on crossings.
"""

import pymupdf as pdf

from .engine import guard
from .page_copy import _page_defaults
from .retained import _share_inherited_resources

m = pdf.mupdf


def validate(op):
    if (
        op.keys() != {"kind", "page", "first", "last"}
        or op["kind"] != "reverse"
        or any(type(op[key]) is not int for key in ("page", "first", "last"))
        or not 0 <= op["page"] < 2**31
        or not 0 <= op["first"] < op["last"] < 2**31
    ):
        raise ValueError("Choose two or more consecutive pages in ascending order.")


def _inheritance_root(parent):
    # Most large books split their page tree into short blocks. A move
    # between branches with no intervening overrides inherits the exact
    # same values, so avoid copying the shared boxes and fonts per page.
    for _ in range(128):
        if any(
            m.pdf_dict_gets(parent, key).m_internal
            for key in ("MediaBox", "CropBox", "Resources", "Rotate")
        ):
            return m.pdf_to_num(parent)
        parent = m.pdf_dict_gets(parent, "Parent")
        if not parent.m_internal:
            return None
    raise ValueError("Cannot verify the page inheritance chain.")


def apply(doc, op, cancel):
    validate(op)
    first, last = op["first"], op["last"]
    count = len(doc)
    if last >= count or op["page"] >= count:
        raise ValueError("The selected range is outside this document.")
    check_document(doc)
    permute(doc, first, range(last - first, -1, -1), cancel)


def check_document(doc):
    if not doc.permissions & pdf.PDF_PERM_ASSEMBLE:
        raise ValueError("This document restricts page assembly.")
    unsupported = {"PageLabels", "StructTreeRoot", "MarkInfo", "Threads"}
    if any(doc.xref_get_key(doc.pdf_catalog(), key)[0] != "null" for key in unsupported):
        raise ValueError("Cannot reorder pages with labels, tags or article threads.")


def permute(doc, first, order, cancel, *, tick=None):
    """Replace a span using relative source offsets without changing any page object."""
    count = len(doc)
    last = first + len(order) - 1
    guard(cancel)
    native = pdf._as_pdf_document(doc)
    positions = {}
    leaves = []
    parents = {}
    owners = []
    for index in range(first, last + 1):
        if not index % 128:
            guard(cancel)
            if tick and index > first:
                tick(index - first)
        page = m.pdf_lookup_page_obj(native, index)
        parent = m.pdf_dict_gets(page, "Parent")
        owner = m.pdf_to_num(parent)
        ref = m.pdf_to_num(page)
        if not ref or not owner or ref in positions:
            raise ValueError("Cannot identify unique page positions.")
        positions[ref] = len(leaves)
        leaves.append(page)
        owners.append(owner)
        parents[owner] = parent

    roots = {owner: _inheritance_root(node) for owner, node in parents.items()}
    if len(set(roots.values())) > 1:
        _share_inherited_resources(doc, first, last + 1, cancel)

    # Read each affected Kids array once. Modify a private copy so an
    # indirect array shared with an unrelated structure stays unchanged.
    for owner, parent in parents.items():
        guard(cancel)
        children = m.pdf_dict_gets(parent, "Kids")
        if (
            m.pdf_to_name(m.pdf_dict_gets(parent, "Type")) != "Pages"
            or not m.pdf_is_array(children)
            or not 0 < m.pdf_array_len(children) <= count
        ):
            raise ValueError("Invalid page tree branch.")
        rebuilt = m.pdf_copy_array(children)
        for slot in range(m.pdf_array_len(children)):
            if not slot % 128:
                guard(cancel)
            ref = m.pdf_to_num(m.pdf_array_get(children, slot))
            index = positions.pop(ref, None)
            if index is None:
                continue
            if owners[index] != owner:
                raise ValueError("The parent of a page is inconsistent.")
            if tick and not len(positions) % 128:
                tick(2 * len(order) - len(positions))
            source = order[index]
            replacement = leaves[source]
            if owners[source] != owner:
                changed = roots[owners[source]] != roots[owner]
                if changed:
                    m.pdf_flatten_inheritable_page_items(replacement)
                m.pdf_dict_puts(replacement, "Parent", parent)
                if changed:
                    _page_defaults(replacement)
            m.pdf_array_put(rebuilt, slot, replacement)
        m.pdf_dict_puts(parent, "Kids", rebuilt)

    # Invalidate both bindings' page lookups before checking the new order.
    doc._reset_page_refs()
    # PyMuPDF 1.28.2 also memoizes named destinations as page numbers.
    vars(doc).pop("_resolved_names", None)
    m.pdf_set_page_tree_cache(native, 0)
    m.pdf_set_page_tree_cache(native, 1)
    if positions or len(doc) != count:
        raise ValueError("Could not account for all page positions.")
    for offset, source in enumerate(order):
        expected = leaves[source]
        if not offset % 128:
            guard(cancel)
            if tick and offset:
                tick(2 * len(order) + offset)
        actual = m.pdf_lookup_page_obj(native, first + offset)
        if (
            m.pdf_to_num(actual) != m.pdf_to_num(expected)
            or m.pdf_to_gen(actual) != m.pdf_to_gen(expected)
            or m.pdf_to_num(m.pdf_dict_gets(actual, "Parent")) != owners[offset]
        ):
            raise ValueError("Could not verify the new page order.")
    if doc.is_repaired:
        raise ValueError("The page tree required repair.")
    guard(cancel)
