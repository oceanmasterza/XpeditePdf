"""Extract literal cells of complete, ruled tables for review in the form shown."""

from itertools import zip_longest
from math import isfinite
from unicodedata import bidirectional, category

import pymupdf as pdf

from .engine import guard
from .page_objects import line_art, text_trace
from .search_images import has_labels
from .table_fonts import check_mappings
from .word_grid import detect, detection_page
from .word_layout import _table, visible_lines

_MARKS = "A picture or drawing in this table cannot be represented as text."


def _on(value, edges):
    # Use the same half-point snapping tolerance as the border detector.
    return any(abs(value - edge) <= 0.5 for edge in edges)


def _rule(path, xs, ys):
    """Accept grid strokes and flat, full-row backgrounds, never marks inside cells."""
    if not path or not path["items"]:
        return False
    if "s" in path["type"]:
        if path["stroke_opacity"] != 1 or path["dashes"] != "[] 0":
            return False
        smallest = min(b - a for axis in (xs, ys) for a, b in zip(axis, axis[1:]))
        if not 0 <= path["width"] < smallest / 2:
            return False
    for kind, *points in path["items"]:
        if kind == "re":
            x, y, right, bottom = points[0]
            if "f" in path["type"] and (
                path["fill_opacity"] != 1 or abs(x - xs[0]) > 0.5 or abs(right - xs[-1]) > 0.5
            ):
                return False
        elif kind == "l" and path["type"] == "s" and not path["closePath"]:
            (x, y), (right, bottom) = points
            if x != right and y != bottom:
                return False
        else:
            return False
        if not (_on(x, xs) and _on(right, xs) and _on(y, ys) and _on(bottom, ys)):
            return False
    return True


def _check_art(grid, commands, paths, cancel):
    bounds = grid[0][0] | grid[-1][-1]
    xs = [cell.x0 for cell in grid[0]] + [bounds.x1]
    ys = [row[0].y0 for row in grid] + [bounds.y1]
    for seq, (kind, rect) in enumerate(commands):
        if seq % 256 == 0:
            guard(cancel)
        if kind in ("fill-text", "stroke-text"):
            continue
        box = pdf.Rect(rect)
        if kind == "stroke-path":
            # A zero-width rule still paints a hairline on screen.
            box += (-0.5, -0.5, 0.5, 0.5)
        if bounds.intersects(box) and (
            kind not in ("fill-path", "stroke-path") or not _rule(paths.get(seq), xs, ys)
        ):
            raise ValueError(_MARKS)


def _check_characters(page, lines, cancel):
    """Compare actual painted characters with MuPDF's structured text.

    Extraction may suppress repeated digits that nearly overlap, even within
    one PDF string. Both readers must agree in order and position. Synthetic
    separators are checked separately for the lines assigned to cells.
    """
    extracted = (
        (c["c"], c["origin"])
        for _, line in lines
        for span in line.spans
        for c in span["chars"]
        if not c["synthetic"]
    )
    painted = (
        (chr(code), origin) for span in text_trace(page) for code, _, origin, _ in span["chars"]
    )
    for i, (a, b) in enumerate(zip_longest(extracted, painted)):
        if i % 1024 == 0:
            guard(cancel)
        if a != b:
            raise ValueError("Cannot verify all characters and their spacing on this page.")


def _value(lines):
    """Represent each native line once. Never join paragraphs or promote headings."""
    text = []
    previous = None
    for line in sorted(lines, key=lambda p: (p.box.y0, p.box.x0)):
        box = line.box
        if previous is not None:
            # Font boxes can touch even on separate lines. Reject overlapping
            # bodies and independently positioned runs on the same baseline.
            if previous.y1 - box.y0 > 0.25 * min(previous.height, box.height):
                raise ValueError("The order of text within a table cell is ambiguous.")
        previous = box
        # Structured text can infer separators from letter spacing and
        # preserve logical order even when the glyphs advance backwards.
        minimum_x = None
        for span in line.spans:
            for char in span["chars"]:
                x = char["origin"][0]
                if (
                    char["synthetic"]
                    or not isfinite(x)
                    or (minimum_x is not None and x <= minimum_x)
                ):
                    raise ValueError("Cannot verify the spacing of text in this table.")
                # Substantial overlap can conceal a digit even when the
                # extractor happens to retain every character.
                minimum_x = x + max(0, char["bbox"][2] - x) * 0.5
        value = "".join(span["text"] for span in line.spans)
        if any(
            category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} or bidirectional(c) in {"R", "AL", "AN"}
            for c in value
        ):
            raise ValueError("A cell contains unsupported control characters or text direction.")
        text.append(value)
    return "\n".join(text)


def extract(page, cancel, *, geometry=False):
    """Return complete text grids in unrotated, top-left page order, or [] if absent."""
    guard(cancel)
    # A page-only rotation copy may not carry the original structure tree.
    if page.rotation and has_labels(page.parent.this.fz_load_page(page.number)):
        raise ValueError("This page has alternative text or could not be read reliably.")
    with detection_page(page) as source:
        guard(cancel)
        grids = detect(source, strict=True)
        guard(cancel)
        if not grids:
            return []
        check_mappings(source, cancel)
        try:
            commands, lines = visible_lines(source, cancel, literal=True)
        except ValueError as exc:
            raise ValueError("Cannot verify all visible text on this page.") from exc
        _check_characters(source, lines, cancel)
        paths = {}
        for path in line_art(source):
            if path["type"] in ("s", "f", "fs"):
                paths[path["seqno"]] = path
                if path["type"] == "fs":
                    paths[path["seqno"] + 1] = path
        result = []
        for grid in grids:
            guard(cancel)
            _check_art(grid, commands, paths, cancel)
            table = _table(grid, lines, cancel, literal=True)
            if not table:
                continue
            if not all(map(isfinite, table.box)):
                raise ValueError("This table has invalid dimensions.")
            rows = []
            for row in table.rows:
                guard(cancel)
                rows.append([_value(cell) for cell in row])
            item = dict(box=list(table.box), rows=rows)
            if geometry:
                item["grid"] = [[list(cell) for cell in row] for row in grid]
            result.append(item)
        guard(cancel)
        return sorted(result, key=lambda table: (table["box"][1], table["box"][0]))
