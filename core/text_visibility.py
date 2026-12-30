"""Reject artwork that can supply contrast for otherwise invisible text."""

from math import isfinite

from .engine import guard
from .ink import check_ink
from .page_objects import line_art, stroke_boxes, text_trace

_UNSAFE = "A drawing behind the text could hide letters. Only clearly visible text is supported."


def _paths(paths, commands, cancel):
    """Identify plain fills, open rectangle interiors and individual grid rules."""
    rectangles, fills, rules = {}, {}, {}
    rule_budget = 4096  # Beyond this keep the original, conservative path bounds.
    for index, path in enumerate(paths):
        if index % 256 == 0:
            guard(cancel)
        seq = path.get("seqno")
        items = path.get("items", ())
        if type(seq) is not int or not 0 <= seq < len(commands):
            continue
        # ReportLab can emit an entire ruled grid as one path. Its overall
        # bounds contain every cell, but only the rule segments carry ink.
        if (
            path["type"] == "s"
            and not path.get("closePath")
            and 1 < len(items) <= min(256, rule_budget)
            and commands[seq][0] == "stroke-path"
            and all(v[0] == "l" and (v[1][0] == v[2][0] or v[1][1] == v[2][1]) for v in items)
        ):
            pad = max(
                0.5,
                path["width"] / 2,
                *(abs(a - b) for a, b in zip(path["rect"], commands[seq][1], strict=True)),
            )
            rules[seq] = [
                (min(x, u) - pad, min(y, v) - pad, max(x, u) + pad, max(y, v) + pad)
                for _, (x, y), (u, v) in items
            ]
            rule_budget -= len(items)
        if path.get("level") != 0 or len(items) != 1 or items[0][0] != "re":
            continue
        rect = items[0][1]
        if path["type"] in ("f", "fs") and (
            commands[seq][0] == "fill-path"
            and path.get("fill_opacity") == 1
            and path.get("fill")
            and tuple(rect) == tuple(commands[seq][1])
        ):
            rectangles[seq] = rect
            fills[seq] = path["fill"]
        if path["type"] in ("s", "fs"):
            seq += path["type"] == "fs"
            if seq >= len(commands) or commands[seq][0] != "stroke-path":
                continue
            # Exclude a table cell's outline, not the empty area it encloses.
            x, y, r, b = rect
            left, top, right, bottom = commands[seq][1]
            inset = max(0.5, path["width"] / 2, x - left, y - top, right - r, bottom - b)
            rectangles[seq] = x + inset, y + inset, r - inset, b - inset
    return rectangles, fills, rules


def _check_ink(page, backgrounds, crossings, cancel):
    """Match declared ink to the exact paint operation, not adjacent pixels."""
    seen = set()
    for span in text_trace(page):
        guard(cancel)
        seq = span["seqno"]
        if seq not in backgrounds:
            raise ValueError(_UNSAFE)
        seen.add(seq)
        foreground, background = span["color"], backgrounds[seq]
        if not (len(foreground) == len(background) == 3):
            raise ValueError(_UNSAFE)
        difference = max(abs(a - b) for a, b in zip(foreground, background, strict=True))
        contrast = difference * span["opacity"]
        if not isfinite(contrast) or contrast < 12 / 255:
            raise ValueError("Some letters have no visible contrast against their background.")
        if seq in crossings:
            # A label can straddle a cell boundary. Only permit a single
            # rule clear of the central half of every glyph in both axes.
            left, top, right, bottom = crossings[seq]
            for code, _, _, (x, y, r, b) in span["chars"]:
                if chr(code).isspace():
                    continue
                dx, dy = (r - x) / 4, (b - y) / 4
                if left < r - dx and right > x + dx and top < b - dy and bottom > y + dy:
                    raise ValueError(_UNSAFE)
    if seen != backgrounds.keys():
        raise ValueError(_UNSAFE)


def check_underlay(page, commands, cancel, *, paths=None):
    """Check earlier paint operations in unrotated page coordinates.

    A text operation must be clear of prior illustrations and rules or lie
    entirely in a flat area. Keep the separate contrast and overpaint checks.
    """
    check_ink(page, cancel)
    layers, backgrounds, crossings = [], {}, {}
    rectangles, fills, rules = {}, {}, {}
    strokes = None
    for seq, (op, box) in enumerate(commands):
        if seq % 256 == 0:
            guard(cancel)
        if op in ("fill-path", "stroke-path", "fill-image", "fill-shade"):
            if op in ("fill-path", "stroke-path") and strokes is None:
                if paths is None:
                    paths = line_art(page)
                rectangles, fills, rules = _paths(paths, commands, cancel)
                strokes = stroke_boxes(paths, commands, cancel, include_thin=True)
            if op == "stroke-path":
                box = strokes.get(seq, box)
                if box is None:
                    continue
                if seq in rules:
                    layers.extend((segment, None, None, True) for segment in rules[seq])
                    continue
                # A zero-width PDF hairline can still paint a full device pixel.
                left, top, right, bottom = box
                if right == left or bottom == top:
                    box = left - 0.5, top - 0.5, right + 0.5, bottom + 0.5
            if not all(map(isfinite, box)):
                raise ValueError(_UNSAFE)
            layers.append((box, rectangles.get(seq), fills.get(seq), False))
        elif op in ("fill-text", "stroke-text"):
            x, y, r, b = box
            backgrounds[seq] = (1.0, 1.0, 1.0)
            for i, (bounds, inside, fill, rule) in enumerate(layers):
                if i % 2048 == 0:
                    guard(cancel)
                left, top, right, bottom = bounds
                if right <= x or bottom <= y or r <= left or b <= top:
                    continue
                if rule and seq not in crossings:
                    crossings[seq] = bounds
                    continue
                if inside is None or not (
                    inside[0] <= x and inside[1] <= y and r <= inside[2] and b <= inside[3]
                ):
                    raise ValueError(_UNSAFE)
                if fill is not None:
                    backgrounds[seq] = fill
    _check_ink(page, backgrounds, crossings, cancel)
