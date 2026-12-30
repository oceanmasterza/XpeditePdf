"""Keep content insertions local to the page, even with inherited PDF resources."""

from math import isfinite

import pymupdf as pdf

m = pdf.mupdf
_ATTRS = {"MediaBox", "CropBox", "Rotate", "Resources"}


def view_rotation(page):
    """Unrotated top-left coordinates to the displayed PDF page, in points."""
    # The pinned binding bases the translation on the *unscaled* crop
    # width and height. Its text and image coordinates include UserUnit.
    # The rendered page rectangle already has both scale and rotation.
    angle = page.rotation
    if angle == 0:
        return pdf.Matrix(1, 1)
    box = page.rect
    if angle == 90:
        return pdf.Matrix(0, 1, -1, 0, box.width, 0)
    if angle == 180:
        return pdf.Matrix(-1, 0, 0, -1, box.width, box.height)
    if angle == 270:
        return pdf.Matrix(0, -1, 1, 0, 0, box.height)
    raise ValueError("Expected a quarter-turn page rotation.")


def _properties(node):
    # An explicit null and an absent key both yield None from dict_gets.
    # Enumerate keys and read borrowed values while the owning document is live.
    media = False
    parent = None
    for i in range(m.ll_pdf_dict_len(node)):
        key = m.ll_pdf_to_name(m.ll_pdf_dict_get_key(node, i))
        if key in _ATTRS:
            value = m.ll_pdf_dict_get_val(node, i)
            if m.ll_pdf_is_null(value):
                raise ValueError(f"Cannot preserve an explicitly null page property ({key}).")
            if key == "Rotate":
                # PyMuPDF 1.28.2 reports 0 for /Rotate 45, while MuPDF
                # renders a quarter turn. Check before normalizing or
                # narrowing a PDF integer to the renderer's signed int.
                angle = m.ll_pdf_to_int64(value) if m.ll_pdf_is_int(value) else None
                if angle is None or angle % 90 or angle != m.ll_pdf_to_int(value):
                    raise ValueError("Invalid page rotation. Expected whole quarter turns.")
            elif key == "MediaBox":
                media = True
        elif key == "Parent":
            parent = m.ll_pdf_dict_get_val(node, i)
            if parent is None:
                raise ValueError("Cannot resolve the page inheritance chain.")
    return media, parent


def check_inheritance(owner, ref, cache):
    """Read native objects only while the owning document is alive and unmodified."""
    visited = []
    boxes = []
    node = owner
    while True:
        if ref <= 0 or ref in visited or len(visited) >= 128:
            raise ValueError("Cannot resolve the page inheritance chain.")
        if ref in cache:
            if not visited:
                raise ValueError("Invalid page previously used as a page tree node.")
            media, depth = cache[ref]
            if depth + len(visited) > 128:
                raise ValueError("Cannot resolve the page inheritance chain.")
            break
        if visited and not m.ll_pdf_is_dict(node):
            raise ValueError("Cannot resolve the page inheritance chain.")
        has_box, parent = _properties(node)
        visited.append(ref)
        boxes.append(has_box)
        if parent is None:
            media, depth = False, 0
            break
        node = parent
        ref = m.ll_pdf_to_num(parent)
    for i in range(len(visited) - 1, 0, -1):
        depth += 1
        media = media or boxes[i]
        cache[visited[i]] = media, depth
    if not media and not boxes[0]:
        raise ValueError("A page is missing its required MediaBox.")


def check_rotation(page):
    """Check one OCR page and its ancestors against the same rules as edits."""
    native = pdf._as_pdf_document(page.parent)
    owner = m.ll_pdf_lookup_page_obj(native.m_internal, page.number)
    check_inheritance(owner, m.ll_pdf_to_num(owner), {})


def _read_appearance(page, read, *args, **kwargs):
    """Restore exact local rotation even if a 1.28.2 read operation fails."""
    if not page.rotation:
        return read(*args, **kwargs)
    # Text extraction and trace devices set Rotate=0 in the page dictionary.
    # The binding only restores an integer on normal return. Keep the actual
    # object alive, preserving indirect values and inheritance on both paths.
    doc = page.parent
    node = m.pdf_lookup_page_obj(pdf._as_pdf_document(doc), page.number)
    local = m.pdf_dict_gets(node, "Rotate")
    if "Rotate" in doc.xref_get_keys(page.xref) and m.pdf_is_null(local):
        raise ValueError("Cannot inspect a null page rotation.")
    try:
        return read(*args, **kwargs)
    finally:
        if local.m_internal:
            m.pdf_dict_puts(node, "Rotate", local)
        else:
            m.pdf_dict_dels(node, "Rotate")


def text_trace(page):
    return _read_appearance(page, page.get_texttrace)


def page_text(page, *args, **kwargs):
    return _read_appearance(page, page.get_text, *args, **kwargs)


def page_textpage(page, **kwargs):
    return _read_appearance(page, page.get_textpage, **kwargs)


def page_search(page, query):
    return _read_appearance(page, page.search_for, query)


def stroke_boxes(paths, commands, cancel=None, *, include_thin=False):
    """Narrow a stroke only inside verified rectangular clips. Default to full bounds."""
    scopes, boxes = [], {}
    for i, path in enumerate(paths):
        if i % 1024 == 0 and cancel is not None and cancel.is_set():
            raise InterruptedError("Drawing inspection cancelled.")
        level, kind = path.get("level"), path.get("type")
        if type(level) is not int or not 0 <= level <= min(len(scopes), 128):
            return {}
        # Drop children on exit and replace a sibling scope at the same level.
        del scopes[level:]
        clip = scopes[-1] if scopes else None
        if kind in ("group", "clip"):
            if kind == "clip":
                items = path.get("items", ())
                if len(items) == 1 and items[0][0] == "re":
                    rect = pdf.Rect(items[0][1])
                    if clip is not None:
                        rect &= clip
                    if (
                        not rect.is_empty
                        and all(map(isfinite, rect))
                        and tuple(rect) == path.get("scissor")
                    ):
                        clip = rect
            scopes.append(clip)
            continue
        if kind not in ("s", "fs"):
            continue
        # Combined fill + stroke paths carry the sequence number of the fill.
        seq = path["seqno"] + (kind == "fs")
        if not 0 <= seq < len(commands) or commands[seq][0] != "stroke-path" or seq in boxes:
            return {}
        if (not include_thin and path.get("width", 2) < 2) or path.get("stroke_opacity") == 0:
            boxes[seq] = None
        elif clip is not None:
            boxes[seq] = pdf.Rect(commands[seq][1]) & clip
    return boxes


def line_art(page):
    return _read_appearance(page, page.get_cdrawings, extended=True)


def paint_log(page):
    return _read_appearance(page, page.get_bboxlog)


def detach_text_resources(page):
    # Page dictionaries are distinct, but PDF allows them to share arrays
    # of streams and resource dictionaries. Preserve each referenced object,
    # copying just the containers MuPDF may modify during text insertion.
    m = pdf.mupdf
    owner = m.pdf_lookup_page_obj(pdf._as_pdf_document(page.parent), page.number)
    resources = m.pdf_dict_gets_inheritable(owner, "Resources")
    if m.pdf_is_dict(resources):
        local = m.pdf_copy_dict(resources)
        fonts = m.pdf_dict_gets(resources, "Font")
        if m.pdf_is_dict(fonts):
            m.pdf_dict_puts(local, "Font", m.pdf_copy_dict(fonts))
        m.pdf_dict_puts(owner, "Resources", local)
    streams = m.pdf_dict_gets(owner, "Contents")
    if m.pdf_is_array(streams):
        m.pdf_dict_puts(owner, "Contents", m.pdf_copy_array(streams))


def page_resources(page):
    m = pdf.mupdf
    # Some readers treat an explicit null as an empty dictionary. Installing
    # inherited resources locally can then expose previously missing content.
    doc = page.parent
    ref = page.xref
    seen = set()
    while True:
        if ref in seen or len(seen) >= 128:
            raise ValueError("Cannot resolve the page resource inheritance chain.")
        seen.add(ref)
        if "Resources" in doc.xref_get_keys(ref):
            if doc.xref_get_key(ref, "Resources")[0] == "null":
                raise ValueError("Cannot safely inherit explicitly null page resources.")
            break
        kind, parent = doc.xref_get_key(ref, "Parent")
        if kind == "null":
            break
        if kind != "xref":
            raise ValueError("Unsupported page resource inheritance.")
        ref = int(parent.split()[0])
    owner = m.pdf_lookup_page_obj(pdf._as_pdf_document(page.parent), page.number)
    resources = m.pdf_dict_gets_inheritable(owner, "Resources")
    return owner, resources
