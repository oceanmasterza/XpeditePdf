"""Reject references to page instructions outside the chosen range.

Use read-only MuPDF object access. No input stream is decoded. An indirect
reference to an excluded Contents stream can copy a whole page without copying
its Page dictionary. Retained images, fonts and metadata may still be shared.
"""

from contextlib import contextmanager

import pymupdf as pdf

from .engine import guard
from .page_copy import _CATALOG, _checked_annotations
from .references import properties, reachable

m = pdf.mupdf


def _contents(native, index, found, cancel):
    page = m.pdf_lookup_page_obj(native, index)
    contents = m.pdf_dict_gets(page, "Contents")
    ref = m.pdf_to_num(contents)
    if ref:
        found.add(ref)
    if m.pdf_is_array(contents):
        for pos in range(m.pdf_array_len(contents)):
            if pos and not pos % 128:
                guard(cancel)
            ref = m.pdf_to_num(m.pdf_array_get(contents, pos))
            if ref:
                found.add(ref)


@contextmanager
def record_changes(doc, op, cancel):
    """Record lost page and stream refs on the candidate. Undo starts fresh."""
    indices = (
        [layer["page"] for layer in op["layers"]] if op["kind"] == "ocr_range" else [op["page"]]
    )
    native = pdf._as_pdf_document(doc)
    before = set()
    for index in indices:
        guard(cancel)
        _contents(native, index, before, cancel)
    deleting = op["kind"] == "delete"
    if deleting:
        before.add(doc.page_xref(indices[0]))
    yield
    if not deleting:
        after = set()
        for index in indices:
            guard(cancel)
            _contents(native, index, after, cancel)
        before.difference_update(after)
    if before:
        if not hasattr(doc, "_removed_page_objects"):
            doc._removed_page_objects = set()
        doc._removed_page_objects.update(before)


def check_removals(doc, cancel):
    """Save Copy can have a broader catalog than the two range writers."""
    removed = getattr(doc, "_removed_page_objects", None)
    if not removed:
        return
    native = pdf._as_pdf_document(doc)
    excluded = removed - content_refs(doc, cancel)
    if excluded:
        _check_roots(iter((m.pdf_trailer(native),)), excluded, set(), cancel)
    _verify_read(doc)


def _verify_read(doc):
    if doc.is_repaired:
        raise ValueError("The document needed repair while checking page references.")


def inspection_refs(doc, partial, cancel):
    """Prepare a single source inventory for every output in the batch."""
    refs = content_refs(doc, cancel) if partial else set()
    refs.update(getattr(doc, "_removed_page_objects", ()))
    _verify_read(doc)
    return refs


def content_refs(doc, cancel):
    """Collect stream and array references once for the entire split job."""
    native = pdf._as_pdf_document(doc)
    result = set()
    for index in range(len(doc)):
        if not index % 128:
            guard(cancel)
        _contents(native, index, result, cancel)
    return result


def _roots(native, first, last, cancel, local_links):
    trailer = m.pdf_trailer(native)
    yield m.pdf_dict_gets(trailer, "Info")
    catalog = m.pdf_dict_gets(trailer, "Root")
    for key in _CATALOG - {"Pages", "Type"}:
        yield m.pdf_dict_gets(catalog, key)
    for index in range(first, last):
        guard(cancel)
        page = m.pdf_lookup_page_obj(native, index)
        yield from properties(page, ("Parent", "Annots"))
        for key in ("Resources", "MediaBox", "CropBox", "Rotate"):
            if not m.pdf_dict_gets(page, key).m_internal:
                yield m.pdf_dict_get_inheritable(page, pdf.PDF_NAME(key))
        for mark in _checked_annotations(page, index + 1, cancel, local_links=local_links):
            # Both writers attach the new annotation dictionary to its new page.
            # Import rewrites local destinations without grafting their page trees.
            link = local_links and m.pdf_to_name(m.pdf_dict_gets(mark, "Subtype")) == "Link"
            yield from properties(mark, ("P", "A", "Dest") if link else ("P",))


def check_contents(doc, first, last, cancel, all_refs, *, local_links=False):
    """Traverse retained roots only, allowing genuinely shared page content."""
    if not all_refs:
        return
    native = pdf._as_pdf_document(doc)
    wanted = set()
    for index in range(first, last):
        if not index % 128:
            guard(cancel)
        _contents(native, index, wanted, cancel)
    if not all_refs <= wanted:
        _check_roots(_roots(native, first, last, cancel, local_links), all_refs, wanted, cancel)
    _verify_read(doc)


def _check_roots(roots, all_refs, wanted, cancel):
    for ref in reachable(roots, cancel):
        if ref in all_refs and ref not in wanted:
            raise ValueError("The page tree references excluded or superseded content.")
