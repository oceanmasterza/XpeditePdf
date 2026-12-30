"""Checked MuPDF grafts shared by page export and document assembly."""

import pymupdf as pdf

from .engine import check_page_objects, guard, restrictions

m = pdf.mupdf

# Explicitly account for document structures that could otherwise disappear or
# retain references to pages outside the exported part.
_CATALOG = {"Type", "Pages", "Version", "PageLayout", "PageMode", "Lang", "Metadata", "Info"}
_REASONS = {
    "Outlines": "bookmarks",
    "Dests": "named link destinations",
    "Names": "named destinations, scripts or attachments",
    "PageLabels": "custom page labels",
    "Threads": "article threads",
    "StructTreeRoot": "accessibility tags",
    "MarkInfo": "document tagging",
    "OCProperties": "optional content layers",
    "OutputIntents": "colour profiles",
    "OpenAction": "opening actions",
    "AA": "automatic actions",
    "AF": "attached files",
    "Collection": "portfolio attachments",
    "ViewerPreferences": "document-specific viewing and print preferences",
}
_PAGE = {
    "Type",
    "Parent",
    "Contents",
    "Resources",
    "MediaBox",
    "CropBox",
    "BleedBox",
    "TrimBox",
    "ArtBox",
    "Rotate",
    "UserUnit",
    "Annots",
}
_EXTRA = {"Group", "Trans", "Dur", "Tabs", "Metadata", "LastModified", "Thumb", "PZ"}
_MARKUP = {
    "Highlight",
    "Underline",
    "StrikeOut",
    "Squiggly",
    "Line",
    "Square",
    "Circle",
    "Polygon",
    "PolyLine",
    "Ink",
    "Caret",
    "Stamp",
    "FreeText",
    "Text",  # Unlinked notes only. The checks below refuse Popup and replies.
}


def check_document(session):
    session.unchanged()
    doc = session.doc
    reason = session.reason or restrictions(doc)
    if reason:
        raise ValueError(reason)
    _check_catalog(doc, "Page export")


def _check_catalog(doc, operation):
    if not doc.permissions & pdf.PDF_PERM_COPY or not doc.permissions & pdf.PDF_PERM_ASSEMBLE:
        raise ValueError("This document restricts copying or page assembly.")
    if m.pdf_version(pdf._as_pdf_document(doc)) > 17:
        raise ValueError(f"{operation} supports PDF versions through 1.7.")
    for key in doc.xref_get_keys(doc.pdf_catalog()):
        if key not in _CATALOG:
            feature = _REASONS.get(key, "an unsupported document property")
            raise ValueError(f"{operation} cannot safely preserve {feature}.")


def _graft_key(graft, source, target, key):
    obj = m.pdf_dict_gets(source, key)
    if obj.m_internal:
        m.pdf_dict_puts(target, key, m.pdf_graft_mapped_object(graft, obj))


def _checked_annotations(source_page, number, cancel, *, local_links=False):
    # PyMuPDF 1.28.2 insert_pdf(annots=True) removes /P and /Popup from
    # *source* annotation dictionaries. Only modify a shallow dictionary copy.
    entries = m.pdf_dict_gets(source_page, "Annots")
    if not entries.m_internal:
        return
    if not m.pdf_is_array(entries):
        raise ValueError(f"Page {number} has an invalid annotation list.")
    size = m.pdf_array_len(entries)
    for i in range(size):
        guard(cancel)
        original = m.pdf_array_get(entries, i)
        subtype = m.pdf_to_name(m.pdf_dict_gets(original, "Subtype"))
        if subtype == "Link" and local_links:
            yield original
            continue
        if subtype == "Link":
            raise ValueError(f"Page {number} contains a link. Copying links is not supported yet.")
        if subtype == "FileAttachment":
            raise ValueError(f"Page {number} includes a file attachment.")
        if subtype not in _MARKUP:
            raise ValueError(f"Page {number} has an unsupported annotation or form field.")
        for key in ("Popup", "IRT", "Parent", "A", "AA", "Dest", "StructParent", "OC", "AF"):
            if m.pdf_dict_gets(original, key).m_internal:
                raise ValueError(f"Cannot preserve a linked annotation or reply on page {number}.")
        yield original


def _listed(native, first, last, cancel):
    """Borrow raw annotation references only during a read-only page walk."""
    guard(cancel)
    for index in range(first, last):
        if not index % 128:
            guard(cancel)
        page = m.ll_pdf_lookup_page_obj(native.m_internal, index)
        entries = m.ll_pdf_dict_gets(page, "Annots")
        if entries is None:
            continue
        for slot in range(m.ll_pdf_array_len(entries)):
            if not slot % 128:
                guard(cancel)
            item = m.ll_pdf_array_get(entries, slot)
            if item is not None:
                yield index, item


def _ref(obj):
    return m.ll_pdf_to_num(obj), m.ll_pdf_to_gen(obj)


def check_note_links(doc, first, last, cancel):
    """A reply or popup can refer back to a note with no link of its own."""
    count = len(doc)
    if first == 0 and last == count:
        # _checked_annotations already refuses replies and popups in the copy.
        return
    native = pdf._as_pdf_document(doc)
    notes = set()
    for _, item in _listed(native, first, last, cancel):
        if m.ll_pdf_to_name(m.ll_pdf_dict_gets(item, "Subtype")) == "Text":
            ref = _ref(item)
            if ref[0]:
                notes.add(ref)
    if not notes:
        return
    # Only object references identify a relationship. /NM can be shared
    # across independent pages, including duplicates made in this session.
    for start, stop in ((0, first), (last, count)):
        for index, item in _listed(native, start, stop, cancel):
            if _ref(m.ll_pdf_dict_gets(item, "IRT")) in notes or (
                m.ll_pdf_to_name(m.ll_pdf_dict_gets(item, "Subtype")) == "Popup"
                and _ref(m.ll_pdf_dict_gets(item, "Parent")) in notes
            ):
                raise ValueError(
                    f"Cannot copy a note linked to a reply or popup on page {index + 1}."
                )
    guard(cancel)


def _annotations(graft, dest, source_page, target_page, number, cancel, links=None):
    if not m.pdf_dict_gets(source_page, "Annots").m_internal:
        return
    copied = m.pdf_dict_put_array(target_page, pdf.PDF_NAME("Annots"), 0)
    for original in _checked_annotations(
        source_page, number, cancel, local_links=links is not None
    ):
        item = m.pdf_copy_dict(original)
        m.pdf_dict_dels(item, "P")
        target = (
            links.prepare(item)
            if links is not None and m.pdf_to_name(m.pdf_dict_gets(item, "Subtype")) == "Link"
            else None
        )
        item = m.pdf_graft_mapped_object(graft, item)
        if target is not None:
            links.pending.append((item, target))
        m.pdf_dict_puts(item, "P", target_page)
        m.pdf_array_push(copied, m.pdf_add_object(dest, item))


def copy_range(source, output, first, last, cancel, tick):
    src = pdf._as_pdf_document(source)
    dest = pdf._as_pdf_document(output)
    graft = m.pdf_new_graft_map(dest)
    trailer, new_trailer = m.pdf_trailer(src), m.pdf_trailer(dest)
    _graft_key(graft, trailer, new_trailer, "Info")
    catalog, new_catalog = m.pdf_dict_gets(trailer, "Root"), m.pdf_dict_gets(new_trailer, "Root")
    for key in sorted(_CATALOG - {"Pages", "Type"}):
        _graft_key(graft, catalog, new_catalog, key)
    _pages(source, src, dest, graft, 0, first, last, cancel, tick)


def _check_keys(doc, index):
    keys = set(doc.xref_get_keys(doc.page_xref(index)))
    if keys - _PAGE - _EXTRA:
        raise ValueError(f"Page {index + 1} has properties that cannot be copied safely.")
    return keys


def _page_defaults(page):
    # A leaf moved into a different /Pages branch could inherit a foreign
    # rotation, crop or font. Override inherited values when the source
    # provided none. MuPDF grafts the explicit and inherited source values.
    for key in ("Rotate", "CropBox", "Resources"):
        name = pdf.PDF_NAME(key)
        if (
            m.pdf_dict_gets(page, key).m_internal
            or not m.pdf_dict_get_inheritable(page, name).m_internal
        ):
            continue
        if key == "Rotate":
            m.pdf_dict_put_int(page, name, 0)
        elif key == "CropBox":
            m.pdf_dict_puts(page, key, m.pdf_dict_get_inheritable(page, pdf.PDF_NAME("MediaBox")))
        else:
            m.pdf_dict_put_dict(page, name, 0)


def _pages(
    source, src, dest, graft, offset, first, last, cancel, tick, *, inserting=False, links=None
):
    for index in range(first, last):
        guard(cancel)
        source_page = m.pdf_lookup_page_obj(src, index)
        keys = _check_keys(source, index)
        position = offset + index - first
        m.pdf_graft_mapped_page(graft, position if inserting else -1, src, index)
        target_page = m.pdf_lookup_page_obj(dest, position)
        if offset or inserting:
            _page_defaults(target_page)
        for key in sorted(keys & _EXTRA):
            _graft_key(graft, source_page, target_page, key)
        _annotations(graft, dest, source_page, target_page, index + 1, cancel, links)
        if tick and index + 1 < last:
            tick(index + 1)


def check_import(source):
    if restrictions(source):
        raise ValueError("Cannot merge a protected, repaired or potentially signed file.")
    _check_catalog(source, "Merge")


def append_pages(output, source, cancel):
    insert_pages(output, source, 0, len(source), len(output), cancel)


def insert_pages(output, source, first, last, at, cancel):
    """Graft into the disposable revision without replacing its existing catalog."""
    guard(cancel)
    check_import(source)
    if not 0 <= first < last <= len(source) or not 0 <= at <= len(output):
        raise ValueError("Invalid page range or position.")
    check_page_objects(source, cancel)
    if last - first != len(source):
        from .range_check import check_contents, inspection_refs

        check_note_links(source, first, last, cancel)
        check_contents(
            source, first, last, cancel, inspection_refs(source, True, cancel), local_links=True
        )
    from .import_links import Links

    src = pdf._as_pdf_document(source)
    dest = pdf._as_pdf_document(output)
    links = Links(src, first, last, at)
    before = len(output)
    if m.pdf_version(src) > m.pdf_version(dest):
        output.xref_set_key(output.pdf_catalog(), "Version", f"/1.{m.pdf_version(src) % 10}")
    _pages(
        source,
        src,
        dest,
        m.pdf_new_graft_map(dest),
        at,
        first,
        last,
        cancel,
        None,
        inserting=at < before,
        links=links,
    )
    links.bind(output, dest, cancel)
    output._reset_page_refs()
    guard(cancel)
    if len(output) != before + last - first or source.is_repaired or output.is_repaired:
        raise ValueError("Could not verify merged pages.")


def duplicate_page(doc, index, cancel, *, append=False):
    """Keep page-specific resources in scope and reject lossy reply copies."""
    _check_keys(doc, index)
    native = pdf._as_pdf_document(doc)
    page = m.pdf_lookup_page_obj(native, index)
    count = sum(1 for _ in _checked_annotations(page, index + 1, cancel))
    if count:
        check_note_links(doc, index, index + 1, cancel)
    inherited = _inherited(page)
    position = len(doc) if append else index + 1
    doc.fullcopy_page(index, to=position if position < len(doc) else -1)
    copy = m.pdf_lookup_page_obj(native, position)
    _restore_inheritance(copy, inherited)
    found = 0
    for mark in _checked_annotations(copy, position + 1, cancel):
        m.pdf_dict_puts(mark, "P", copy)
        found += 1
    if found != count:
        raise ValueError("Could not preserve all annotations in the duplicate.")


def _inherited(page):
    # Moving or duplicating a leaf may change its parent /Pages node.
    inherited = {}
    for key in ("MediaBox", "Rotate", "CropBox", "Resources"):
        if not m.pdf_dict_gets(page, key).m_internal:
            value = m.pdf_dict_get_inheritable(page, pdf.PDF_NAME(key))
            if value.m_internal:
                inherited[key] = value
    return inherited


def _restore_inheritance(page, inherited):
    for key, value in inherited.items():
        m.pdf_dict_puts(page, key, value)
    _page_defaults(page)


def move_page(doc, index, target):
    if target == index or target < 0 or target >= len(doc):
        raise ValueError("Choose a different destination page.")
    native = pdf._as_pdf_document(doc)
    ref = doc.page_xref(index)
    inherited = _inherited(m.pdf_lookup_page_obj(native, index))
    doc.move_page(
        index, target if target < index else (target + 1 if target + 1 < len(doc) else -1)
    )
    if doc.page_xref(target) != ref:
        raise ValueError("Could not verify the new page position.")
    _restore_inheritance(m.pdf_lookup_page_obj(native, target), inherited)
