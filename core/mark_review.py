"""Find and review visible PDF annotations. Keep imported marks read-only."""

import re
from collections import Counter
from math import atan2, isfinite
from time import monotonic

import pymupdf as pdf

from .engine import allows_copy, guard
from .mark_history import project
from .markup import subtype
from .worker import MAX_MARK_CHARS, MAX_MARK_ROWS

_VISIBLE_TYPES = ("Highlight", "StrikeOut", "Underline", "Squiggly", "Text", "Ink")
_SKIP_FLAGS = pdf.PDF_ANNOT_IS_INVISIBLE | pdf.PDF_ANNOT_IS_HIDDEN | pdf.PDF_ANNOT_IS_NO_VIEW
_TOO_LARGE = (
    "The document list supports up to 50,000 marks and 2,000,000 characters including authors. "
    "Review one page at a time."
)
_INVALID = "A comment could not be read in full. No partial list was returned."
_INVALID_AUTHOR = "A comment author could not be read in full. No partial list was returned."
_AUTHOR_LIMIT = 512


class AuthorUnavailable(ValueError):
    """The complete comment list can be retried without optional author labels."""


def note_bounds(annotation, area):
    """Bound work and cache size during rendering. Review rechecks the actual note."""
    result = []
    try:
        for _ in range(128):
            if not annotation:
                break
            if (
                annotation.pdf_annot_type() == pdf.PDF_ANNOT_TEXT
                and not annotation.pdf_annot_flags() & _SKIP_FLAGS
            ):
                obj = annotation.pdf_annot_obj()
                if all(pdf.mupdf.pdf_is_null(obj.pdf_dict_gets(k)) for k in ("OC", "IRT")):
                    rect = pdf.Rect(annotation.pdf_bound_annot()) & area
                    if not rect.is_empty:
                        result.append(list(rect))
            annotation = annotation.pdf_next_annot()
    except (RuntimeError, ValueError, pdf.mupdf.FzErrorBase):
        # An unreadable annotation must not prevent viewing a rendered page.
        return []
    return result


def _raw_area(page, item):
    """Intersect CropBox and mark rectangle in unrotated PDF coordinates."""
    m = pdf.mupdf
    raw_page = page.this.pdf_page_from_fz_page().obj()
    crop = m.FzRect()
    m.pdf_page_obj_transform(raw_page, crop, m.FzMatrix())
    return pdf.Rect(crop) & pdf.Rect(m.pdf_dict_get_rect(item, m.pdf_new_name("Rect")))


def _overlaps(area, points):
    """Positive-area convex quad intersection, accepting perimeter or Z order."""
    x, y = zip(*points)
    if not area.intersects(pdf.Rect(min(x), min(y), max(x), max(y))):
        return False
    # Separating axis test. The bounds check covers the rectangle's axes.
    # Sort around the centroid to check each edge of the actual quadrilateral.
    cx, cy = sum(x) / 4, sum(y) / 4
    quad = sorted(points, key=lambda p: atan2(p[1] - cy, p[0] - cx))
    for i, (ax, ay) in enumerate(quad):
        bx, by = quad[(i + 1) % 4]
        tx, ty = quad[(i + 2) % 4]
        dx, dy = bx - ax, by - ay
        if dx * (ty - ay) <= dy * (tx - ax):  # degenerate or non-convex
            return False
        # Even the rectangle corner furthest to the left of this directed
        # edge must lie strictly on its inside. A shared edge alone is empty.
        px = area.x0 if dy > 0 else area.x1
        py = area.y1 if dx > 0 else area.y0
        if dx * (py - ay) <= dy * (px - ax):
            return False
    return True


def _text_on_sheet(page, item, cancel):
    # Text markup may have generous /Rect padding. Require an actual marked
    # region, not just a sliver of the appearance or its bounding box.
    m = pdf.mupdf
    area = _raw_area(page, item)
    points = m.pdf_dict_gets(item, "QuadPoints")
    count = m.pdf_array_len(points)
    if area.is_empty or count % 8:
        return False
    for start in range(0, count, 8):
        guard(cancel)
        values = [m.pdf_array_get(points, i) for i in range(start, start + 8)]
        if not all(map(m.pdf_is_number, values)):
            continue
        coords = list(map(m.pdf_to_real, values))
        if all(map(isfinite, coords)) and _overlaps(area, list(zip(coords[::2], coords[1::2]))):
            return True
    return False


def _ink_on_sheet(page, item, cancel):
    """Do not expose a comment based solely on invisible appearance padding.

    Count only a real InkList vertex inside both the page and the raw mark
    rectangle. Paths crossing the sheet with every vertex outside are omitted.
    """
    m = pdf.mupdf
    area = _raw_area(page, item)
    if area.is_empty:
        return False
    paths = m.pdf_dict_gets(item, "InkList")
    for i in range(m.pdf_array_len(paths)):
        guard(cancel)
        points = m.pdf_array_get(paths, i)
        count = m.pdf_array_len(points)
        if count < 4 or count % 2:
            continue
        for j in range(0, count, 2):
            if j % 256 == 0:
                guard(cancel)
            x, y = m.pdf_array_get(points, j), m.pdf_array_get(points, j + 1)
            if (
                m.pdf_is_number(x)
                and m.pdf_is_number(y)
                and area.x0 <= m.pdf_to_real(x) <= area.x1
                and area.y0 <= m.pdf_to_real(y) <= area.y1
            ):
                return True
    return False


def _document(session, cancel):
    guard(cancel)
    session.unchanged()
    if not allows_copy(session):
        raise ValueError("This document restricts copying comments.")
    return session.doc


def _check(session, index, cancel):
    doc = _document(session, cancel)
    if type(index) is not int or not 0 <= index < len(doc):
        raise ValueError("Choose a page in this document.")
    return doc


def _annotations(page, cancel):
    # Page.annots enumerates every /NM then searches the list again per xref.
    # Keep the page alive while walking MuPDF's annotation list just once.
    annotation = page.this.pdf_page_from_fz_page().pdf_first_annot()
    while annotation:
        guard(cancel)
        yield annotation
        annotation = annotation.pdf_next_annot()


def _visible(page, cancel):
    m = pdf.mupdf
    area = page.rect
    for annotation in _annotations(page, cancel):
        if annotation.pdf_annot_flags() & _SKIP_FLAGS:
            continue
        kind = m.pdf_string_from_annot_type(annotation.pdf_annot_type())
        if kind not in _VISIBLE_TYPES:
            continue
        # pdf_bound_annot is already in displayed points. The pinned binding's
        # Annot.rect removes the rotation with an unscaled crop translation.
        rect = pdf.Rect(annotation.pdf_bound_annot())
        if not area.intersects(rect):
            continue
        # Do not expose comments on conditional layers or detached replies.
        item = annotation.pdf_annot_obj()
        if any(item.pdf_dict_gets(key).m_internal for key in ("OC", "IRT")):
            continue
        if kind == "Ink":
            if not _ink_on_sheet(page, item, cancel):
                continue
        elif kind != "Text" and not _text_on_sheet(page, item, cancel):
            continue
        yield annotation, kind, area & rect


def _has_annotations(native, index):
    # Annots is not inherited. Skip empty pages without loading their
    # resources or constructing native annotation appearances.
    m = pdf.mupdf
    obj = m.pdf_lookup_page_obj(native, index)
    return m.pdf_array_len(m.pdf_dict_gets(obj, "Annots"))


def find_marks(session, index, direction, cancel, progress):
    """Search strictly beyond the current page without reading comment strings."""
    doc = _check(session, index, cancel)
    if type(direction) is not int or direction not in (-1, 1):
        raise ValueError("Choose forward or backward search.")
    stop = len(doc) if direction == 1 else -1
    pages = range(index + direction, stop, direction)
    total = len(pages)
    result = None
    native = pdf._as_pdf_document(doc)
    if total:
        progress(0, total)
    deadline = monotonic() + 0.05
    for done, current in enumerate(pages, 1):
        guard(cancel)
        if _has_annotations(native, current) and any(_visible(doc[current], cancel)):
            result = current
        if result is not None or done == total or monotonic() >= deadline:
            guard(cancel)
            session.unchanged()
            progress(done, total)
            deadline = monotonic() + 0.05
        if result is not None:
            break
    guard(cancel)
    session.unchanged()
    return dict(index=result)


def _comment(annotation, remaining):
    m = pdf.mupdf
    value = annotation.pdf_annot_obj().pdf_dict_gets("Contents")
    if m.pdf_is_null(value):
        return ""
    if not m.pdf_is_string(value):
        raise ValueError(_INVALID)
    # Bound conversion before allocating Python text. Allow a UTF-8 BOM and
    # up to four encoded bytes per Python character (including UTF-16 pairs).
    if m.pdf_to_str_len(value) > 4 * remaining + 3:
        raise ValueError(_TOO_LARGE)
    prefix, length = m.pdf_to_string(value)
    raw = prefix.encode("utf-8", "surrogateescape")
    # Outside UTF-16 a NUL terminates the binding's string before its real end.
    utf16 = raw.startswith((b"\xfe\xff", b"\xff\xfe"))
    if not utf16 and len(raw) != length:
        raise ValueError(_INVALID)
    comment = m.pdf_annot_contents(annotation) or ""
    if len(comment) > remaining:
        raise ValueError(_TOO_LARGE)
    # UTF-16 NULs can survive decoding. Reject them explicitly, as well as
    # incomplete code units, malformed surrogate pairs and invalid UTF-8.
    if "\x00" in comment:
        raise ValueError(_INVALID)
    try:
        if utf16:
            if len(comment.encode("utf-16-be")) + 2 != length:
                raise ValueError(_INVALID)
        else:
            comment.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(_INVALID) from None
    return comment


def _author(annotation, remaining):
    """Read only the annotation title. It is an unverified label supplied by the PDF."""
    m = pdf.mupdf
    limit = min(remaining, _AUTHOR_LIMIT)
    too_long = (
        "A comment author exceeds 512 characters. Review one page at a time."
        if limit == _AUTHOR_LIMIT
        else _TOO_LARGE
    )
    try:
        value = annotation.pdf_annot_obj().pdf_dict_gets("T")
        if m.pdf_is_null(value):
            return ""
        if not m.pdf_is_string(value):
            raise ValueError
        if m.pdf_to_str_len(value) > 4 * limit + 3:
            raise AuthorUnavailable(too_long)
        prefix, length = m.pdf_to_string(value)
        raw = prefix.encode("utf-8", "surrogateescape")
        if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
            # The C string stops at zero bytes and MuPDF's text conversion
            # can silently combine invalid surrogates. Serialize the bounded
            # string as ASCII hex to recover the full bytes for strict decoding.
            string = m.pdf_resolve_indirect_chain(value)
            encoded = m.fz_buffer_extract(pdf.JM_object_to_buffer(string, 1, 1))
            if len(encoded) != 2 * length + 2 or not (
                encoded.startswith(b"<") and encoded.endswith(b">")
            ):
                raise ValueError
            author = bytes.fromhex(encoded[1:-1].decode("ascii")).decode("utf-16")
        elif len(raw) != length:
            raise ValueError
        elif raw.startswith(b"\xef\xbb\xbf"):
            author = raw[3:].decode("utf-8")
        else:
            author = m.pdf_to_text_string(value) or ""
            author.encode("utf-8")
    except AuthorUnavailable:
        raise
    except (
        m.FzErrorSyntax,
        m.FzErrorFormat,
        m.FzErrorArgument,
        TypeError,
        ValueError,
        RuntimeError,
    ):
        raise AuthorUnavailable(_INVALID_AUTHOR) from None
    if raw.startswith((b"\xfe\xff", b"\xff\xfe", b"\xef\xbb\xbf")) and "\x1b" in author:
        # Unicode PDF strings can switch language inside a name. Remove only
        # complete language or language-country labels after strict decoding.
        author = re.sub(r"\x1b(?:[a-zA-Z]{2}){1,2}\x1b", "", author)
    if "\x00" in author:
        raise AuthorUnavailable(_INVALID_AUTHOR)
    if len(author) > limit:
        raise AuthorUnavailable(too_long)
    return author


def _collect(page, index, cancel, rows, remaining, authors, author_chars):
    for annotation, kind, _ in _visible(page, cancel):
        if len(rows) >= MAX_MARK_ROWS:
            raise ValueError(_TOO_LARGE)
        comment = _comment(annotation, remaining)
        remaining -= len(comment)
        if authors is not None:
            # Keep a separate count so a subsequent comment that fits on its
            # own can still trigger a retry without the preceding authors.
            if author_chars > remaining:
                raise AuthorUnavailable(_TOO_LARGE)
            author = _author(annotation, remaining - author_chars)
            author_chars += len(author)
            authors.append(author)
        rows.append([index, kind, comment])
    return remaining, author_chars


def document_marks(session, cancel, progress, *, include_authors=False):
    """List visible marks in order, optionally with unverified author labels."""
    if type(include_authors) is not bool:
        raise ValueError(_INVALID_AUTHOR)
    doc = _document(session, cancel)
    native = pdf._as_pdf_document(doc)
    total = len(doc)
    rows, remaining = [], MAX_MARK_CHARS
    authors = [] if include_authors else None
    author_chars = 0
    if progress:
        progress(0, total)
    deadline = monotonic() + 0.05
    loaded = 0
    try:
        for index in range(total):
            guard(cancel)
            if _has_annotations(native, index):
                remaining, author_chars = _collect(
                    doc[index], index, cancel, rows, remaining, authors, author_chars
                )
                loaded += 1
                if not loaded % 16:
                    pdf.TOOLS.store_shrink(100)
            done = index + 1
            if progress and (done == total or monotonic() >= deadline):
                guard(cancel)
                session.unchanged()
                progress(done, total)
                deadline = monotonic() + 0.05
    finally:
        pdf.TOOLS.store_shrink(100)
    guard(cancel)
    session.unchanged()
    return dict(rows=rows, authors=authors) if include_authors else dict(rows=rows)


def review(session, index, cancel):
    doc = _check(session, index, cancel)
    page = doc[index]
    pages = project(session.past)[0]
    local = pages.get(index, {})
    shared = {key for n, marks in pages.items() if n != index for key in marks if key in local}
    counts = Counter(item[2] for item in page.annot_xrefs()) if local else {}
    result = []
    for annotation, kind, rect in _visible(page, cancel):
        # Match Annot.info's content and ID without extracting unrelated metadata.
        comment = pdf.mupdf.pdf_annot_contents(annotation) or ""
        key = pdf.mupdf.pdf_to_text_string(annotation.pdf_annot_obj().pdf_dict_gets("NM")) or ""
        own = local.get(key)
        editable = (
            own is not None
            and not session.reason
            and key not in shared
            and counts[key] == 1
            and subtype(own) == kind
            and own["comment"] == comment
        )
        result.append(
            dict(
                kind=kind,
                identifier=key if editable else None,
                comment=comment,
                rect=list(rect),
            )
        )
    guard(cancel)
    session.unchanged()
    return dict(marks=result)
