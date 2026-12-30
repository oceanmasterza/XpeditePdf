"""Detect conflicting invisible glyphs before selecting or translating a page."""

from math import floor, isfinite

import pymupdf as pdf

from .page_objects import page_textpage, text_trace, view_rotation

_PAINT = pdf.mupdf.FZ_STEXT_FILLED | pdf.mupdf.FZ_STEXT_STROKED
_CLIP = pdf.mupdf.FZ_STEXT_CLIPPED


def _guard(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Text inspection cancelled.")


def _separate_rows(spans, cancel):
    """Prove disjoint glyphs without allocating a spatial grid for simple scans.

    Only all-invisible horizontal runs qualify. Repeated positions, overprints,
    kerning, superscripts and uncertain row gaps use the full comparison.
    """
    rows = {}
    for run in spans:
        if run["type"] != 3 or run.get("dir") != (1, 0):
            return False
        for i, (_, _, _, box) in enumerate(run["chars"]):
            if i % 1024 == 0:
                _guard(cancel)
            x, y, right, bottom = box
            if not (
                -2e6 < x < right < 2e6
                and -2e6 < y < bottom < 2e6
                and right - x < 1024
                and bottom - y < 1024
            ):
                return False
            key = y, bottom
            if x < rows.get(key, -2e6):
                return False
            rows[key] = right
    last = -2e6
    for top, bottom in sorted(rows):
        if top < last:
            return False
        last = bottom
    return True


def _uncertain(page, cancel, textpage):
    _guard(cancel)
    if textpage is None:
        textpage = page_textpage(page, flags=pdf.TEXTFLAGS_TEXT)
    # A clipping-only run can be absent from both the trace and paint log.
    # Inspect the same clipped text being selected or exported before spans
    # with different visibility are joined into a single word.
    has_hidden = False
    for block in textpage.extractDICT()["blocks"]:
        _guard(cancel)
        for line in block.get("lines", ()):
            tail = None
            for span in line["spans"]:
                value = span["text"]
                if not value:
                    continue
                flags = span["char_flags"]
                visible = bool(flags & _PAINT)
                if value.strip():
                    if flags & _CLIP or (visible and not span["alpha"]):
                        return True
                    if tail is not None and tail != visible and not value[0].isspace():
                        return True
                    has_hidden |= not visible
                tail = None if value[-1].isspace() else visible
    if not has_hidden:
        return False
    # Only the overlap check needs the wider trace. Never output its text.
    _guard(cancel)
    area = page.rect * ~view_rotation(page)
    spans = text_trace(page)
    if not any(run["type"] == 3 for run in spans):
        return True
    if sum(len(run["chars"]) for run in spans) > 125_000:
        return True
    if _separate_rows(spans, cancel):
        return False
    hidden = {}
    cells, checks = 0, 0
    # Index only the invisible glyphs. Compare these with each other and
    # every painted glyph, regardless of the order of the PDF operations.
    for invisible in (True, False):
        for run_id, run in enumerate(spans):
            if (run["type"] == 3) != invisible:
                continue
            for i, (code, _, _, box) in enumerate(run["chars"]):
                if i % 1024 == 0:
                    _guard(cancel)
                if chr(code).isspace():
                    continue
                if not all(map(isfinite, box)):
                    return True
                x, y, r, b = box
                if x >= area.x1 or y >= area.y1 or r <= area.x0 or b <= area.y0:
                    continue
                if r <= x or b <= y:
                    continue
                # MuPDF may join adjacent values even when the hidden suffix
                # precedes the painted prefix in separate extracted lines.
                direction = run.get("dir", (1, 0))
                vertical = abs(direction[1]) > 0.99
                gap = 0 if invisible else 0.2 * (r - x if vertical else b - y)
                x0, y0, x1, y1 = (floor(v / 16) for v in (x - gap, y - gap, r + gap, b + gap))
                cells += (x1 - x0 + 1) * (y1 - y0 + 1)
                if cells > 500_000:
                    return True
                for col in range(x0, x1 + 1):
                    for row in range(y0, y1 + 1):
                        key = col, row
                        neighbours = hidden.get(key, ())
                        checks += len(neighbours)
                        if checks > 1_000_000:
                            return True
                        for prior, ordinal, bounds in neighbours:
                            left, top, right, bottom = bounds
                            if prior == run_id and ordinal + 1 == i and all(direction):
                                # Consecutive diagonal letters have intersecting
                                # bounds. Only allow a forward advance. One run
                                # can contain a complete overprinted second word.
                                u, v = direction
                                advance = (x + r - left - right) * u + (y + b - top - bottom) * v
                                if advance > 0.4 * min(r - x, b - y):
                                    continue
                            dx = min(right, r) - max(left, x)
                            dy = min(bottom, b) - max(top, y)
                            width = 0.5 * min(right - left, r - x)
                            height = 0.5 * min(bottom - top, b - y)
                            if not invisible:
                                if vertical:
                                    height = -gap
                                else:
                                    width = -gap
                            if dx >= width and dy >= height:
                                return True
                        if invisible:
                            hidden.setdefault(key, []).append((run_id, i, box))
    return False


def uncertain(page, cancel=None, *, textpage=None):
    """Do not infer which of two overlapping layers the author intended."""
    try:
        return _uncertain(page, cancel, textpage)
    except InterruptedError:
        raise
    except (ValueError, RuntimeError, TypeError, KeyError, OverflowError, MemoryError):
        return True


def cuts_number(page, cancel=None):
    """Detect partial numeric words, including a cut between two complete glyphs.

    Use unclipped words only as geometry evidence. Never return their values
    or use them to fill in the clipped selection.
    """
    m = pdf.mupdf
    node = m.pdf_lookup_page_obj(pdf._as_pdf_document(page.parent), page.number)
    crop = m.pdf_dict_gets_inheritable(node, "CropBox")
    if not crop.m_internal:
        return False
    media = m.pdf_dict_gets_inheritable(node, "MediaBox")
    if m.pdf_to_rect(crop) == m.pdf_to_rect(media):
        return False
    _guard(cancel)
    visible = page.rect * ~view_rotation(page)
    source = page_textpage(
        page, flags=pdf.TEXTFLAGS_WORDS & ~pdf.TEXT_MEDIABOX_CLIP, clip=pdf.INFINITE_RECT()
    )
    for i, word in enumerate(source.extractWORDS()):
        if i % 1024 == 0:
            _guard(cancel)
        if any(letter.isdecimal() for letter in word[4]):
            box = pdf.Rect(word[:4])
            if visible.intersects(box) and box not in visible:
                return True
    return False


def check_numbers(page, cancel):
    if cuts_number(page, cancel):
        raise ValueError(
            f"The crop on page {page.number + 1} may cut through a number. "
            "Use the uncropped page or adjust its margins."
        )


def require_separate(page, cancel):
    _guard(cancel)
    check_numbers(page, cancel)
    textpage = page_textpage(page, flags=pdf.TEXTFLAGS_TEXT)
    if uncertain(page, cancel, textpage=textpage):
        raise ValueError(
            f"Page {page.number + 1} may contain overlapping text layers or hidden characters. "
            "Letters or numbers could merge with other text. Exclude this page."
        )
    return textpage
