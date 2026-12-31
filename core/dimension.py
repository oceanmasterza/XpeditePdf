"""Static dimension artwork in physical page points for a single PDF Ink mark."""

from math import dist

from .freehand import COLOURS, margin
from .measurement import METRES, measure

# Single-line lettering on a 6 by 10 point grid. A vertical bar lifts the pen.
_GLYPHS = {
    "0": "10 50 61 69 5a 1a 09 01 10",
    "1": "02 30 3a|0a 6a",
    "2": "01 10 50 61 64 0a 6a",
    "3": "00 50 61 64 55 25|55 66 69 5a 0a",
    "4": "5a 50 06 66",
    "5": "60 00 05 55 66 69 5a 0a",
    "6": "60 30 03 09 1a 5a 69 66 55 05",
    "7": "00 60 2a",
    "8": "15 04 01 10 50 61 64 55 15 06 09 1a 5a 69 66 55",
    "9": "55 64 61 50 10 01 04 15 55|64 67 3a 0a",
    ".": "09 0a",
    "m": "0a 04 14 35 3a|35 54 64 6a",
    "c": "64 14 05 09 1a 6a",
    "k": "00 0a|64 07 6a",
    "i": "00 01|04 0a",
    "n": "0a 04 14 25 44 54 65 6a",
    "f": "60 40 22 2a|05 55",
    "t": "21 29 3a 6a|04 54",
}


def dimension(points, scale, unit, extent, flip=False):
    """Place a straight dimension and its label on the selected side."""
    length, area = measure(points, scale, unit)
    if area is not None or dist(*points) < 8:
        raise ValueError("Choose a longer two-point segment for the dimension.")
    # Keep six significant digits, matching the readout without exponent notation.
    from decimal import Decimal

    value = format(Decimal(f"{length:.6g}"), "f")
    if len(value) > 15:
        raise ValueError("Choose another unit for a shorter label.")
    label = f"{value} {unit}"
    (x, y), (a, b) = sorted(points)
    span = dist(*points)
    ux, uy = (a - x) / span, (b - y) / span

    def point(along, across):
        return [x + ux * along - uy * across, y + uy * along + ux * across]

    strokes = [[point(0, 0), point(span, 0)]]
    for end in (0, span):
        strokes.append([point(end, -4), point(end, 4)])
    advances = [3 if c in ".i" else 5 if c == " " else 8 for c in label]
    offset = (span - sum(advances) + 2) / 2
    top = 6 if flip else -16
    for char, advance in zip(label, advances, strict=True):
        if char != " ":
            for path in _GLYPHS[char].split("|"):
                strokes.append(
                    [point(offset + int(p[0]), top + int(p[1], 16)) for p in path.split()]
                )
        offset += advance
    edge = margin(1)
    w, h = extent
    if any(
        not (edge <= px <= w - edge and edge <= py <= h - edge)
        for line in strokes
        for px, py in line
    ):
        raise ValueError("Dimension crosses the page edge. Flip the label or move the endpoints.")
    ratio = scale * 72 / METRES["in"]
    return dict(
        strokes=strokes,
        width=1,
        colour=COLOURS[0],
        comment=f"Distance {label}\nDrawing scale 1:{ratio:.10g} at the original page size. Static estimate.",
    )
