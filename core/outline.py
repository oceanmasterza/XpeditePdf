"""Read PDF outline dictionaries iteratively. Never pass actions to the UI."""

from time import monotonic

import pymupdf as pdf

from .engine import guard

m = pdf.mupdf
_get = m.pdf_dict_gets

# Keep even a pessimistically escaped JSON response below the 64 MiB pipe bound.
MAX_ITEMS = 100_000
MAX_DEPTH = 64
MAX_CHARS = 4_000_000
MAX_TITLE = 512
_BIDI_CONTROLS = dict.fromkeys((*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
_VIEWS = frozenset(("XYZ", "Fit", "FitH", "FitV", "FitR", "FitB", "FitBH", "FitBV"))
_BAD_PDF = (m.FzErrorBase, ValueError, RuntimeError, OverflowError)


def _title(node):
    value = _get(node, "Title")
    if not m.pdf_is_string(value):
        return "Untitled bookmark", True
    if m.pdf_to_str_len(value) > 8192:
        return "Oversized bookmark title", True
    text = m.pdf_to_text_string(value).encode("utf-8", "replace").decode()
    text = " ".join(text.translate(_BIDI_CONTROLS).split())
    if not text:
        return "Untitled bookmark", True
    if len(text) > MAX_TITLE:
        return text[: MAX_TITLE - 1] + "…", True
    return text, False


def _target(doc, src, node, cache):
    """Allow a direct destination or a single local GoTo. Never interpret a URI."""
    action, dest = _get(node, "A"), _get(node, "Dest")
    if _get(node, "AA").m_internal:
        return None
    if action.m_internal:
        if (
            dest.m_internal
            or m.pdf_to_name(_get(action, "S")) != "GoTo"
            or _get(action, "Next").m_internal
        ):
            return None
        dest = _get(action, "D")
    if m.pdf_is_name(dest) or m.pdf_is_string(dest):
        dest = m.pdf_lookup_dest(src, dest)
        if m.pdf_is_dict(dest):
            dest = _get(dest, "D")
    if not m.pdf_is_array(dest) or m.pdf_array_len(dest) < 2:
        return None
    if m.pdf_to_name(m.pdf_array_get(dest, 1)) not in _VIEWS:
        return None
    return _page_index(doc, src, m.pdf_array_get(dest, 0), cache)


def _page_index(doc, src, page, cache):
    """Map a resolved local Page reference to its position in the current page tree."""
    ref = m.pdf_to_num(page)
    if not ref or m.pdf_to_name(_get(page, "Type")) != "Page":
        return None
    if ref not in cache:
        index = m.pdf_lookup_page_number(src, page)
        cache[ref] = index if 0 <= index < len(doc) and doc.page_xref(index) == ref else None
    return cache[ref]


def read(session, cancel, progress):
    """Return pre-order [depth, plain title, zero-based page or None] for one revision."""
    guard(cancel)
    session.unchanged()
    doc = session.doc
    src = pdf._as_pdf_document(doc)
    root = _get(_get(m.pdf_trailer(src), "Root"), "Outlines")
    items, warnings = [], []
    result = dict(items=items, warnings=warnings, count=len(doc), revision=session.revision)
    if not root.m_internal:
        return result
    first = _get(root, "First")
    if not first.m_internal:
        if not m.pdf_is_dict(root) or _get(root, "Last").m_internal:
            warnings.append("The bookmark tree is damaged.")
        return result
    stack = [(first, 0)]
    seen, cache = set(), {}
    chars = 0
    damaged = shortened = False
    # /Count can omit collapsed children. Only use it as a progress hint.
    estimated = min(MAX_ITEMS, abs(m.pdf_to_int(_get(root, "Count"))))
    previous = monotonic()
    while stack:
        guard(cancel)
        if len(items) >= MAX_ITEMS:
            warnings.append("Only part of this large bookmark tree is shown.")
            break
        node, depth = stack.pop()
        try:
            ref = m.pdf_to_num(node)
            if not ref or ref in seen or depth >= MAX_DEPTH or not m.pdf_is_dict(node):
                damaged = True
                continue
            seen.add(ref)
            title, clipped = _title(node)
            shortened |= clipped
            chars += len(title)
            if chars > MAX_CHARS:
                warnings.append("Only part of this large bookmark tree is shown.")
                break
            try:
                target = _target(doc, src, node, cache)
            except _BAD_PDF:
                target = None
            items.append([depth, title, target])
            # LIFO visits a subtree before the next sibling and stores at most
            # one deferred sibling per level. Ignore Prev and Parent pointers.
            for key, level in (("Next", depth), ("First", depth + 1)):
                child = _get(node, key)
                if child.m_internal:
                    stack.append((child, level))
        except _BAD_PDF:
            damaged = True
        if len(items) < estimated and monotonic() - previous >= 0.1:
            progress(len(items), estimated)
            previous = monotonic()
    if damaged:
        warnings.append("Skipped damaged, repeated or excessively deep entries.")
    if shortened:
        warnings.append("Some titles were shortened or unavailable.")
    if items:
        progress(len(items), len(items))
    guard(cancel)
    session.unchanged()
    return result
