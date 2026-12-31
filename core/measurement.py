"""Measurements in a single uniformly scaled drawing viewport."""

from math import dist, fsum, isfinite

METRES = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "in": 0.0254, "ft": 0.3048}
MAX_POINTS = 128


def drawing_scale(paper, actual):
    """Convert a paper-to-real ratio to metres per physical PDF point."""
    if not all(isfinite(n) and 0 < n <= 100_000_000 for n in (paper, actual)):
        raise ValueError("Enter positive drawing and actual lengths in the same unit.")
    scale = (actual / paper) * METRES["in"] / 72
    if not isfinite(scale) or scale <= 0:
        raise ValueError("Check the drawing ratio.")
    return scale


def calibration(start, end, length, unit):
    """Return metres per page coordinate, independent of display magnification."""
    span = dist(start, end)
    if not isfinite(span) or span <= 0 or not isfinite(length) or length <= 0:
        raise ValueError("Use two distinct endpoints and a positive known length.")
    scale = length * METRES[unit] / span
    if not isfinite(scale) or scale <= 0:
        raise ValueError("Check the reference length.")
    return scale


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _crosses(a, b, c, d):
    for i in (0, 1):
        if max(a[i], b[i]) < min(c[i], d[i]) or max(c[i], d[i]) < min(a[i], b[i]):
            return False
    return _cross(a, b, c) * _cross(a, b, d) <= 0 and _cross(c, d, a) * _cross(c, d, b) <= 0


def measure(points, scale, unit):
    """Two points give distance. Three or more define a closed simple polygon."""
    if not 2 <= len(points) <= MAX_POINTS or not isfinite(scale) or scale <= 0:
        raise ValueError("Check the scale and number of points.")
    if any(len(p) != 2 or not all(map(isfinite, p)) for p in points):
        raise ValueError("Invalid point.")
    if len(set(map(tuple, points))) != len(points):
        raise ValueError("Choose distinct points. The outline closes automatically.")
    factor = scale / METRES[unit]
    if len(points) == 2:
        return dist(*points) * factor, None
    edges = list(zip(points, [*points[1:], points[0]], strict=True))
    for i, (a, b) in enumerate(edges):
        for j in range(i + 2, len(edges)):
            if i == 0 and j == len(edges) - 1:
                continue
            if _crosses(a, b, *edges[j]):
                raise ValueError("Outline crosses itself. Undo a point and follow the boundary.")
    area = abs(fsum(_cross(points[0], a, b) for a, b in edges)) / 2
    if not area:
        raise ValueError("Choose points that enclose an area.")
    return fsum(dist(a, b) for a, b in edges) * factor, area * factor * factor
