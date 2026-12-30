"""Share the same reading sequence between selection, text export and translation."""

from math import isfinite

import pymupdf as pdf

from .page_objects import page_text, page_textpage, paint_log, text_trace, view_rotation

_REVIEW = (
    "This page includes invisible text. Check word order, figures and units against the scan.",
)
_PAINT = pdf.mupdf.FZ_STEXT_FILLED | pdf.mupdf.FZ_STEXT_STROKED


def _start(text):
    """Check just the first character to avoid another render pass on digital pages."""
    for bi, block in enumerate(text.this):
        if block.m_internal.type == pdf.mupdf.FZ_STEXT_BLOCK_TEXT:
            for li, line in enumerate(block):
                char = line.m_internal.first_char
                if char:
                    direction = line.m_internal.dir
                    return bool(char.flags & _PAINT), (direction.x, direction.y), (bi, li, line)
    return True, (1.0, 0.0), None


def _read(page, text, *, words=False, review=True):
    # MuPDF sorts in unrotated page coordinates. This is correct for ordinary
    # horizontal text, even when the viewer has turned the page sideways.
    painted, direction, first = _start(text)
    sideways = direction in ((0, -1), (-1, 0), (0, 1))
    hidden_only = False
    notes = ()
    if (review and not words) or not painted:
        area = page.rect * ~view_rotation(page)
        operations = [
            op
            for op, box in paint_log(page)
            if op == "ignore-text" or (op in ("fill-text", "stroke-text") and area.intersects(box))
        ]
        if "ignore-text" in operations:
            notes = _REVIEW
            if not painted and "fill-text" not in operations and "stroke-text" not in operations:
                hidden_only = True
                lines = _lines(page, text, operations.count("ignore-text"))
                if lines:
                    return (text.extractWORDS() if words else lines), notes
    if sideways:
        rows = _projected_rows(text, direction)
        if rows:
            if words:
                return [w for row in rows for w in row], notes
            return "\n".join(" ".join(w[4] for w in row) for row in rows), notes
        if review and not words:
            notes += (
                "Reading order is uncertain. Check lines, labels and amounts against the original.",
            )
        if hidden_only:
            return (text.extractWORDS() if words else text.extractText()), notes
    result = page_text(page, "words" if words else "text", textpage=text, sort=True)
    if first and painted and direction == (1, 0):
        result = _inline_number(first, page, text, result, words)
    return result, notes


def _inline_number(first, page, text, result, words):
    """Fix a reversed, joined title and smaller OCR number on one baseline.

    MuPDF sorts by the bottom of the word boxes. Only repair the leading
    pair if two separate native lines verify it. Preserve the rest verbatim.
    """
    bi, li, line = first
    title = line.m_internal
    number = title.next
    if not number or not number.first_char or number.first_char.flags & _PAINT:
        return result
    if title.wmode or number.wmode or (number.dir.x, number.dir.y) != (1, 0):
        return result
    y = title.first_char.origin.y
    if any(
        abs(c.origin.y - y) >= 0.05 for c in (title.last_char, number.first_char, number.last_char)
    ):
        return result
    if title.bbox.x1 >= number.bbox.x0 or title.first_char.size <= number.first_char.size:
        return result

    # Check both views of the same clipped TextPage so the selection and
    # exported text agree even if other words precede or follow the pair.
    tokens = result if words else page_text(page, "words", textpage=text, sort=True)
    if len(tokens) < 2:
        return result
    right, left = tokens[:2]
    if left[5:] != (bi, li, 0) or right[5:] != (bi, li + 1, 0):
        return result
    if not left[4].isalpha() or not right[4].isascii() or not right[4].isdecimal():
        return result
    source = page_text(page, "text", textpage=text, sort=True) if words else result
    heading, newline, body = source.partition("\n")
    if heading.strip() != right[4] + left[4]:
        return result
    if words:
        return [left, right, *tokens[2:]]
    return left[4] + " " + right[4] + newline + body


def _projected_rows(text, direction):
    """Order clipped words along the text's own axes, independent of page turns.

    OCR can put each label and amount in a separate one-word block, all
    labels before all amounts. Neither drawing order nor page y/x then
    recovers the rows. Keep the original word tuples for selection and
    decline mixed directions, vertical writing and uncertain row gaps.
    """
    from unicodedata import bidirectional

    words = text.extractWORDS()
    if not 0 < len(words) <= 16384 or sum(len(w[4]) for w in words) > 125000:
        return None
    dx, dy = direction
    baselines = {}
    for bi, block in enumerate(text.this):
        if block.m_internal.type != pdf.mupdf.FZ_STEXT_BLOCK_TEXT:
            continue
        for li, line in enumerate(block):
            item = line.m_internal
            if not item.first_char:
                continue
            if item.wmode or (item.dir.x, item.dir.y) != direction:
                return None
            start, end = item.first_char.origin, item.last_char.origin
            v = start.y * dx - start.x * dy
            if abs(v - (end.y * dx - end.x * dy)) < 0.05:
                baselines[bi, li] = v

    placed = []
    for n, word in enumerate(words):
        x, y, r, b, value = word[:5]
        if not all(map(isfinite, word[:4])) or x >= r or y >= b:
            return None
        if any(bidirectional(c) in ("R", "AL", "AN", "RLO", "RLE", "RLI") for c in value):
            return None
        left = min(x * dx + y * dy, r * dx + b * dy)
        centre = ((y + b) * dx - (x + r) * dy) / 2
        height = abs((b - y) * dx - (r - x) * dy)
        baseline = baselines.get(word[5:7])
        if baseline is not None and abs(baseline - centre) > height / 2:
            baseline = None
        placed.append((centre, n, height, left, baseline))

    # Compare against the first centre of each row. Comparing just neighbours
    # would allow a staircase of slightly offset words to join unrelated rows.
    anchor = size = last = 0.0
    row_baseline = None
    rows = []
    for centre, n, height, left, baseline in sorted(placed):
        # A large heading and small inline date can have distant centres
        # while sharing an exact baseline in separate native text lines.
        aligned = (
            row_baseline is not None
            and baseline is not None
            and abs(baseline - row_baseline) < 0.05
        )
        if not rows or (not aligned and centre - anchor > 0.4 * min(size, height)):
            if rows and centre - last < 0.6 * max(size, height):
                return None
            anchor, size, row_baseline = centre, height, baseline
            rows.append([])
        rows[-1].append((left, n))
        last = centre
    # Never use the word's spelling to break a geometric tie.
    return [[words[n] for _, n in sorted(row)] for row in rows]


def selection_words(page, *, textpage=None):
    """Keep the native geometry, word IDs and crop used to draw selections."""
    text = textpage if textpage is not None else page_textpage(page, flags=pdf.TEXTFLAGS_WORDS)
    return _read(page, text, words=True)[0]


def _lines(page, text, count):
    """Recognise the word separators written by ocr.overlay.apply.

    The trace describes *all* text, including content outside the visible
    crop. Use only its word boundaries and only if every word matches the
    normal clipped extraction exactly. Never output characters from a trace.
    """
    if not 0 < count <= 16384:
        return None
    words = text.extractWORDS()
    if len(words) != count or sum(len(w[4]) for w in words) > 125000:
        return None
    runs = [r for r in text_trace(page) if r["type"] == 3]
    if len(runs) != count:
        return None
    parts = []
    previous = row = None
    for run, word in zip(runs, words, strict=True):
        value = word[4]
        chars = run["chars"]
        if (
            run["font"] != "Helvetica"
            or run["dir"] != runs[0]["dir"]
            or len(chars) not in (len(value), len(value) + 1)
            or any(ch[0] != ord(letter) for ch, letter in zip(chars, value))
        ):
            return None
        continues = len(chars) > len(value)
        if not value or (continues and chars[-1][0] != 32):
            return None
        origin = chars[0][2]
        if previous is not None:
            dx, dy = origin[0] - previous[0], origin[1] - previous[1]
            x, y = run["dir"]
            if not (dx * x + dy * y > 0 and abs(dx * y - dy * x) < 0.05):
                return None
        elif run["dir"] == (1, 0):
            # Some foreign overlays write bottom-up with explicit spaces.
            # Respect a return to the top of a different column.
            if row and abs(origin[0] - row[0]) < 2 and origin[1] < row[1] - 0.05:
                return None
            row = origin
        previous = origin if continues else None
        parts.extend((value, " " if continues else "\n"))
    # Many other writers emit a drawing command per word without literal
    # spaces. Treating those as separate lines would scramble older scans.
    return "".join(parts) if parts[-1] == "\n" and " " in parts else None


def extracted(page, *, selection="", review=True, textpage=None):
    """Return text and page-specific review notes. Never add words to a selection."""
    if selection:
        hidden = any(op == "ignore-text" for op, *_ in paint_log(page))
        return selection, _REVIEW if hidden else ()
    text = textpage if textpage is not None else page_textpage(page, flags=pdf.TEXTFLAGS_TEXT)
    return _read(page, text, review=review)
