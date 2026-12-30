"""Keep large images file-backed while building a single contiguous PDF range.

MuPDF's page graft eagerly loads every referenced stream. A disposable replay
can instead prune its tree and copy raw streams individually during writing.
"""

from contextlib import contextmanager

import pymupdf as pdf

from . import page_copy
from .engine import guard

m = pdf.mupdf
IMAGE_THRESHOLD = 32 * 1024**2
_TRAILER = {
    "Root",
    "Info",
    "Size",
    "ID",
    "Prev",
    "XRefStm",
    "Type",
    "W",
    "Index",
    "Length",
    "Filter",
    "DecodeParms",
}


def _resources(native, index):
    page = m.pdf_lookup_page_obj(native, index)
    obj = m.pdf_dict_get_inheritable(page, m.PDF_ENUM_NAME_Resources)
    # An inherited direct dictionary has no object number. The number of
    # its top-level owning /Pages or /Page dictionary is stable instead.
    key = m.pdf_to_num(obj) or (-m.pdf_obj_parent_num(obj) if obj.m_internal else 0)
    return obj, key


def _new(obj, visited):
    ref = m.pdf_to_num(obj)
    if ref:
        if ref in visited:
            return False
        visited.add(ref)
    return bool(obj.m_internal)


def _image_streams(resources, visited, cancel):
    """Iterate raw stream references, without materialising images.

    A repeated Form name must not terminate the scan of its siblings.
    Keep no native object in the caller's cross-page cache.
    """
    stack = [resources]
    while stack:
        guard(cancel)
        current = stack.pop()
        if not _new(current, visited):
            continue
        for key in ("XObject", "Pattern"):
            table = m.pdf_dict_gets(current, key)
            if not _new(table, visited):
                continue
            for pos in range(m.pdf_dict_len(table)):
                if not pos % 128:
                    guard(cancel)
                obj = m.pdf_dict_get_val(table, pos)
                if not _new(obj, visited):
                    continue
                if m.pdf_to_name(m.pdf_dict_gets(obj, "Subtype")) != "Image":
                    nested = m.pdf_dict_gets(obj, "Resources")
                    if nested.m_internal:
                        stack.append(nested)
                    continue
                if m.pdf_is_stream(obj):
                    yield obj
                for name in ("SMask", "Mask"):
                    mask = m.pdf_dict_gets(obj, name)
                    if _new(mask, visited) and m.pdf_is_stream(mask):
                        yield mask


def use_selection(session, first, last, cancel):
    """Only for substantial image payloads on a known, reproducible base."""
    doc = session.doc
    if session.stamp[2] < IMAGE_THRESHOLD or any(
        op["kind"] in ("append", "insert_pdf") for op in session.past
    ):
        return False
    if set(doc.xref_get_keys(-1)) - _TRAILER:
        return False
    native = pdf._as_pdf_document(doc)
    if m.pdf_version(native) < 15:
        return False
    seen = set()
    size = 0
    for index in range(first, last):
        guard(cancel)
        resources, key = _resources(native, index)
        if key and key in seen:
            continue
        if key < 0:
            seen.add(key)
        for stream in _image_streams(resources, seen, cancel):
            size += max(0, m.pdf_to_int64(m.pdf_dict_gets(stream, "Length")))
            if size >= IMAGE_THRESHOLD:
                return True
    return False


def release_images(native, images, cancel):
    guard(cancel)
    if len(images) > 16:
        # Each targeted eviction scans the store. Avoid quadratic work for
        # a crowded sheet by releasing its document's cached objects together.
        m.pdf_empty_store(native)
    else:
        for ref in images:
            guard(cancel)
            m.pdf_purge_object_from_store(native, ref)


def _page_images(native, index, cancel, previous=None):
    obj, key = _resources(native, index)
    if key and previous is not None and previous[0] == key:
        return previous
    return key, {m.pdf_to_num(image) for image in _image_streams(obj, set(), cancel)}


def image_window(source, last):
    """Keep shared images across adjacent pages during signature comparison."""
    ahead = {}

    def release(doc, index, cancel):
        guard(cancel)
        native = pdf._as_pdf_document(doc)
        current = ahead.pop(id(doc), None) or _page_images(native, index, cancel)
        if index + 1 < (last if doc is source else len(doc)):
            following = _page_images(native, index + 1, cancel, current)
            ahead[id(doc)] = following
            if following is current or following[1] == current[1]:
                # Large common dictionaries can name every sheet's image.
                # Only a single shared image warrants retaining its tiles.
                return len(current[1]) > 1
            expired = current[1] - following[1]
            release_images(native, expired, cancel)
            return bool(expired)
        release_images(native, current[1], cancel)
        return True

    return release


def _validate_leaves(doc, first, last, cancel):
    source = pdf._as_pdf_document(doc)
    for index in range(first, last):
        guard(cancel)
        page_copy._check_keys(doc, index)
        page = m.pdf_lookup_page_obj(source, index)
        for _ in page_copy._checked_annotations(page, index + 1, cancel):
            pass


def _catalog(doc):
    return m.pdf_dict_gets(m.pdf_trailer(pdf._as_pdf_document(doc)), "Root")


def _share_inherited_resources(doc, first, last, cancel):
    # Selection copies inherited entries down to each leaf. A direct dictionary
    # naming every sheet's pictures would then be written once per page.
    # Promote at the defining ancestor, only on the disposable replay.
    native = pdf._as_pdf_document(doc)
    visited = set()
    for index in range(first, last):
        guard(cancel)
        node = m.pdf_lookup_page_obj(native, index)
        if m.pdf_dict_gets(node, "Resources").m_internal:
            continue
        while True:
            node = m.pdf_dict_gets(node, "Parent")
            ref = m.pdf_to_num(node)
            if not ref or ref in visited:
                break
            visited.add(ref)
            value = m.pdf_dict_gets(node, "Resources")
            if not value.m_internal:
                continue
            if not m.pdf_to_num(value) and m.pdf_is_dict(value):
                shared = m.pdf_add_object(native, m.pdf_copy_dict(value))
                m.pdf_dict_puts(node, "Resources", shared)
            break


def _normalize_flat_tree(doc, cancel):
    # The native selector flattens inheritance into each leaf but keeps the
    # old /Pages root. Its /Resources may refer only to discarded pages.
    root = m.pdf_dict_gets(_catalog(doc), "Pages")
    ref = m.pdf_to_num(root)
    attrs = {"Resources", "Rotate", "MediaBox", "CropBox"}
    keys = set(doc.xref_get_keys(ref))
    if keys - attrs - {"Type", "Count", "Kids"}:
        raise ValueError("Unsupported root page tree properties")
    inherited = {key: m.pdf_dict_gets(root, key) for key in keys & attrs}
    kids = m.pdf_dict_gets(root, "Kids")
    if not m.pdf_is_array(kids) or m.pdf_array_len(kids) != len(doc):
        raise ValueError("The retained page tree is not flat")
    for index in range(len(doc)):
        guard(cancel)
        page = m.pdf_array_get(kids, index)
        if (
            m.pdf_to_name(m.pdf_dict_gets(page, "Type")) != "Page"
            or m.pdf_to_num(m.pdf_dict_gets(page, "Parent")) != ref
        ):
            raise ValueError("Could not verify the new page tree")
        for key, value in inherited.items():
            if not m.pdf_dict_gets(page, key).m_internal:
                m.pdf_dict_puts(page, key, value)
    for key in inherited:
        m.pdf_dict_dels(root, key)


def _rebind_annotations(doc, first, tick, cancel):
    # Create a fresh array and independent dictionaries, including where a
    # source reuses one annotation across pages. Never retain an old /P link.
    native = pdf._as_pdf_document(doc)
    for index in range(len(doc)):
        guard(cancel)
        page = m.pdf_lookup_page_obj(native, index)
        if index:
            tick(first + index)
        if not m.pdf_dict_gets(page, "Annots").m_internal:
            continue
        new = m.pdf_new_array(native, 0)
        for original in page_copy._checked_annotations(page, index + 1, cancel):
            item = m.pdf_copy_dict(original)
            m.pdf_dict_puts(item, "P", page)
            m.pdf_array_push(new, m.pdf_add_object(native, item))
        m.pdf_dict_puts(page, "Annots", new)


def _reset_trailer(doc):
    # Only the catalog and checked Info dictionary carry over to this new
    # file. Even fields normally used to describe the previous xref stream
    # can keep excluded pages alive during MuPDF's garbage collection.
    native = pdf._as_pdf_document(doc)
    trailer = m.pdf_trailer(native)
    m.pdf_dict_put_int(trailer, pdf.PDF_NAME("Size"), doc.xref_length())
    for key in doc.xref_get_keys(-1):
        if key not in ("Root", "Info", "Size"):
            m.pdf_dict_dels(trailer, key)


@contextmanager
def selected(session, first, last, cancel, tick):
    _validate_leaves(session.doc, first, last, cancel)
    with session._candidate(session.past, cancel) as temp:
        if len(temp) != len(session.doc) or temp.is_repaired:
            raise ValueError("Could not reproduce the edited document.")
        guard(cancel)
        root = _catalog(temp)
        props = {k: m.pdf_dict_gets(root, k) for k in page_copy._CATALOG - {"Type", "Pages"}}
        _share_inherited_resources(temp, first, last, cancel)
        temp.select(range(first, last))
        guard(cancel)
        # MuPDF's selector rebuilds the catalog with Type and Pages only.
        root = _catalog(temp)
        for key, value in props.items():
            if value.m_internal:
                m.pdf_dict_puts(root, key, value)
        _normalize_flat_tree(temp, cancel)
        _rebind_annotations(temp, first, tick, cancel)
        _reset_trailer(temp)
        guard(cancel)
        if len(temp) != last - first or temp.is_repaired:
            raise ValueError("Could not retain the selected pages.")
        yield temp
