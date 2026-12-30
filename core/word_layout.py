"""Read structured page content for editable, reflowing exports in source coordinates."""

import re
from dataclasses import dataclass
from math import isfinite
from unicodedata import east_asian_width

import pymupdf as pdf

from .engine import guard
from .page_objects import line_art, page_text, page_textpage, paint_log, stroke_boxes, view_rotation
from .search_images import has_labels
from .word_highlight import marker, split_marks

_TEXT = pdf.TEXTFLAGS_DICT & ~(pdf.TEXT_PRESERVE_IMAGES | pdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE)
_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffd\ufffe\uffff]")
_BULLET = re.compile(r"^[•▪◦]\s+")


@dataclass
class Paragraph:
    box: pdf.Rect
    spans: list[dict]
    heading: int = 0
    bullet: bool = False


@dataclass
class Picture:
    box: pdf.Rect
    index: int
    density: float


@dataclass
class Table:
    box: pdf.Rect
    rows: list[list[list[Paragraph]]]


_PAINTED = pdf.mupdf.FZ_STEXT_FILLED | pdf.mupdf.FZ_STEXT_STROKED


def _overpaint(page, commands, cancel):
    """Catch later drawings covering earlier words. This is not a redaction test."""
    fills = []
    strokes = None
    for seq in reversed(range(len(commands))):
        op, box = commands[seq][:2]
        if op == "stroke-path":
            if strokes is None:
                strokes = stroke_boxes(line_art(page), commands, cancel)
            visible = strokes.get(seq, box)
            if visible is not None:
                fills.append(visible)
        elif op in ("fill-path", "fill-image", "fill-shade"):
            fills.append(box)
        if not fills or op not in ("fill-text", "stroke-text"):
            continue
        x0, y0, x1, y1 = box
        for i, (left, top, right, bottom) in enumerate(fills):
            if i % 2048 == 0:
                guard(cancel)
            # A text operation can cover several baselines. A filled strip
            # across just one of them can conceal part of the paragraph.
            if min(right, x1) - max(left, x0) > 0.5 and min(bottom, y1) - max(top, y0) > min(
                2, 0.4 * (y1 - y0)
            ):
                raise ValueError("A later drawing may cover text. Export could expose it.")


def _contrast(display, rotation, line, span):
    """Look for ink in a span before making it editable. A heuristic only."""
    if not span["text"].strip():
        return
    box = pdf.Rect(span["bbox"])
    size = span["size"]
    if line["dir"] == (1, 0) and any(c.isalnum() for c in span["text"]):
        # Exclude rules, borders and text from adjacent lines near the edges
        # of the font's full bounding box. Sample within the body of letters.
        baseline = span["origin"][1]
        box.y0 = max(box.y0, baseline - size * 0.61)
        box.y1 = min(box.y1, baseline + size * 0.02)
    box = box * rotation
    zoom = min(3, 1600 / max(box.width, box.height, 1), max(1, 18 / size))
    pix = display.get_pixmap(matrix=pdf.Matrix(zoom, zoom), clip=box)
    pixels = pix.samples
    # Test RGB channels separately. A flat red field has a wide range if the
    # channels are mixed together, even when no lettering can be seen.
    if not pixels or all(max(ch) - min(ch) < 12 for ch in (pixels[i::3] for i in range(3))):
        raise ValueError("Some text has no visible contrast or may be hidden.")
    color = span["color"]
    if min(color >> 16, (color >> 8) & 255, color & 255) >= 216:
        # The original coloured background isn't part of the reflowed document.
        span["color"] = 0x172A36


def _read_lines(page, cancel, mark, *, literal=False):
    """Retain shaped span order within a line, including RTL text."""
    blocks = page_text(page, "rawdict" if mark or literal else "dict", flags=_TEXT)["blocks"]
    rotation = view_rotation(page)
    seen = set()
    display = None
    for block in blocks:
        guard(cancel)
        for line in block.get("lines", ()):
            if literal:
                for span in line["spans"]:
                    # Keep per-character provenance until after assigning lines
                    # to cells. A gap outside the selected grids is irrelevant.
                    span["text"] = "".join(c["c"] for c in span["chars"])
            source = split_marks(line["spans"], mark) if mark else line["spans"]
            spans = [s for s in source if s["text"]]
            if not spans:
                continue
            for span in spans:
                if (
                    span["alpha"] < 32
                    or not span["char_flags"] & _PAINTED
                    or span["char_flags"] & pdf.mupdf.FZ_STEXT_CLIPPED
                ):
                    raise ValueError("Invisible text or OCR cannot be exported safely.")
                if _INVALID.search(span["text"]):
                    raise ValueError(
                        "An unsupported character could not be read. Check the PDF fonts."
                    )
                if not isfinite(span["size"]) or not 0 < span["size"] <= 1638:
                    raise ValueError("A text size is outside the supported range.")
                if display is None:
                    display = page.get_displaylist()
                _contrast(display, rotation, line, span)
            if not literal and not any(s["text"].strip() for s in spans):
                continue
            if literal and (line["dir"] != (1, 0) or line["wmode"]):
                raise ValueError("Cannot verify the reading direction of this table.")
            box = pdf.Rect(line["bbox"])
            if box.is_empty or not all(map(isfinite, box)):
                raise ValueError("Unusable text coordinates.")
            origin = tuple(round(n, 1) for n in spans[0]["origin"])
            if origin in seen:
                raise ValueError("Multiple lines occupy the same position. Check for hidden text.")
            seen.add(origin)
            first = spans[0]
            # Heading levels are suggestions for ordinary prose, never PDF tags.
            size = first["size"]
            heading = 0
            if first["flags"] & pdf.TEXT_FONT_BOLD:
                heading = 1 if size >= 21 else 2 if size >= 15 else 0
            match = None if literal else _BULLET.match(first["text"])
            if match:
                first["text"] = first["text"][match.end() :]
            yield block["number"], Paragraph(box, spans, heading, bool(match))


def _join(a, b):
    """Join prose lines only within one native block and one column."""
    left, right = a.spans[-1], b.spans[0]
    size = left["size"]
    if (
        a.bullet
        or b.bullet
        or a.heading != b.heading
        or abs(size - right["size"]) > 0.5
        or abs(a.box.x0 - b.box.x0) > size * 1.5
        or not size * 0.5 < b.box.y0 - a.box.y1 + b.box.height < size * 1.8
    ):
        return False
    before, after = left["text"][-1:], right["text"][:1]
    if (
        before
        and after
        and not (
            before.isspace()
            or after.isspace()
            or before in "-‐"
            or east_asian_width(before) in "WF"
            and east_asian_width(after) in "WF"
        )
    ):
        left["text"] += " "
    a.spans.extend(b.spans)
    a.box |= b.box
    return True


def _flow(lines):
    previous = None
    out = []
    for block, line in lines:
        if block != previous or not _join(out[-1], line):
            out.append(line)
        previous = block
    return out


def _order(items, width):
    """Prefer a clear two-column gutter over row interleaving."""

    def key(item):
        return (item.box.y0, item.box.x0)

    ordered_y = sorted(items, key=key)
    if len(items) < 6:
        return ordered_y
    if any(not isinstance(i, Paragraph) or i.heading for i in items):
        # A spanning title or illustration separates runs of prose. Preserve
        # the run's own gutter, even when the title crosses both columns.
        body, out = [], []
        for item in ordered_y:
            if isinstance(item, Paragraph) and not item.heading:
                body.append(item)
            else:
                out.extend(_order(body, width))
                body.clear()
                out.append(item)
        return out + _order(body, width)
    ordered = sorted(items, key=lambda item: item.box.x0)
    edge = 0
    for split, item in enumerate(ordered):
        if 3 <= split <= len(ordered) - 3 and item.box.x0 - edge > max(24, width * 0.05):
            a, b = sorted(ordered[:split], key=key), sorted(ordered[split:], key=key)
            if max(a[0].box.y0, b[0].box.y0) < min(a[-1].box.y0, b[-1].box.y0):
                return a + b
        edge = max(edge, item.box.x1)
    return ordered_y


def _table(grid, lines, cancel, *, literal=False):
    """Move fully contained lines into cells exactly once. Ignore ambiguous grids."""
    box = grid[0][0] | grid[-1][-1]
    inside = [(n, line) for n, line in enumerate(lines) if line[1].box.intersects(box)]
    if not inside:
        return None
    moved = set()
    rows = []
    for row in grid:
        guard(cancel)
        cells = []
        for cell in row:
            matches = [(n, line) for n, line in inside if line[1].box in cell]
            if moved.intersection(n for n, _ in matches):
                return None
            moved.update(n for n, _ in matches)
            cells.append([line for _, line in matches])
        rows.append(cells)
    if len(moved) != len(inside):
        if literal:
            raise ValueError("Text crosses a table boundary. Check the source PDF.")
        return None
    lines[:] = [line for n, line in enumerate(lines) if n not in moved]
    if literal:
        return Table(box, [[[p for _, p in cell] for cell in row] for row in rows])
    return Table(box, [[_flow(cell) for cell in row] for row in rows])


def _pictures(page):
    # Store geometry only. Re-render the visible area later, never copy raw
    # image bytes, clipped pixels, EXIF fields or PDF image metadata.
    rotation = view_rotation(page)
    bounds = page.rect * ~rotation
    info = page_textpage(page, flags=pdf.TEXT_PRESERVE_IMAGES).extractIMGINFO(hashes=False)
    for image in info:
        box = pdf.Rect(image["bbox"])
        visible = box & bounds
        if visible.is_empty:
            continue
        density = max(image["width"] / box.width, image["height"] / box.height)
        yield Picture(visible, page.number, density)


def visible_lines(page, cancel, *, literal=False):
    """Share the visibility checks before applying format-specific reflow."""
    guard(cancel)
    if has_labels(page.parent.this.fz_load_page(page.number)):
        raise ValueError("This page has alternative text or could not be read reliably.")
    commands = paint_log(page)
    kinds = {op for op, *_ in commands}
    if "ignore-text" in kinds:
        raise ValueError("This page has invisible text or OCR. Choose a different page range.")
    mark = marker(page, commands)
    if any(k in kinds for k in ("fill-text", "stroke-text")):
        from .text_visibility import check_underlay

        paint = commands[:-1] if mark else commands
        _overpaint(page, paint, cancel)
        check_underlay(page, paint, cancel)
    lines = list(_read_lines(page, cancel, mark, literal=literal))
    if mark and not any(s["marked"] and s["text"].strip() for _, p in lines for s in p.spans):
        raise ValueError("Cannot match this highlight to visible text.")
    return commands, lines


def layout(page, cancel):
    """Read an open page. No text recognition, external assets or document writes."""
    from .text_layers import check_numbers

    check_numbers(page, cancel)
    commands, lines = visible_lines(page, cancel)
    kinds = {op for op, *_ in commands}
    has_text = bool(lines)
    items = list(_pictures(page)) if "fill-image" in kinds else []
    for i, pic in enumerate(items):
        guard(cancel)
        if any(pic.box.intersects(line.box) for _, line in lines):
            raise ValueError(
                "Text overlaps a picture. Exporting it could duplicate or expose text."
            )
        if any(pic.box.intersects(other.box) for other in items[:i]):
            raise ValueError("Overlapping pictures cannot be separated safely for export.")
    if lines and "stroke-path" in kinds:
        from .word_grid import grids

        for grid in grids(page):
            table = _table(grid, lines, cancel)
            if table:
                items.append(table)
    items.extend(_flow(lines))
    if not items and any(
        op in kinds
        for op in (
            "fill-image",
            "fill-path",
            "stroke-path",
            "fill-text",
            "stroke-text",
            "fill-shade",
        )
    ):
        raise ValueError("No editable content was found on a drawn page.")
    return _order(items, (page.rect * ~view_rotation(page)).width), has_text
