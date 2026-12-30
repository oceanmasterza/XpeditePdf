"""Present a full screen-intent page as an RGB frame without extracting text."""

from math import floor, isfinite, sqrt

import pymupdf as pdf

from . import ink
from .engine import guard
from .worker import strip_height

_EDGE = 8192
_PIXELS = 12_000_000
_STALE = "The document changed. Restart the presentation."


def _fit(box, width, height):
    """Match Reader's render limits even when MuPDF rounds both edges up."""
    w, h = box.width, box.height
    if not all(map(isfinite, box)) or box.is_empty or box.is_infinite or max(w, h) > 2_000_000:
        raise ValueError("Invalid presentation page dimensions.")
    scale = min(width / w, height / h, sqrt(_PIXELS / (w * h)))
    matrix = pdf.Matrix(scale, scale)
    bounds = (box * matrix).irect
    if bounds.width * bounds.height > _PIXELS:
        # Scale down the whole page rather than clipping its bottom or right edge.
        scale = min(floor(w * scale) / w, floor(h * scale) / h)
        matrix = pdf.Matrix(scale, scale)
        bounds = (box * matrix).irect
    if (
        not 0 < bounds.width <= width
        or not 0 < bounds.height <= height
        or bounds.width * bounds.height > _PIXELS
    ):
        raise ValueError("Cannot fit this page on the presentation screen.")
    return matrix, bounds


def frame(session, cancel, *, index, revision, width, height, _source=None):
    """Render the visible CropBox, including unsaved changes and screen annotations."""
    guard(cancel)
    if any(type(n) is not int or not 0 < n < 2**31 for n in (width, height)):
        raise ValueError("Invalid presentation screen dimensions.")
    if (
        type(revision) is not int
        or revision != session.revision
        or (_source is not None and revision)
    ):
        raise ValueError(_STALE)
    session.unchanged()
    document = session.doc if _source is None else _source.document
    if type(index) is not int or not 0 <= index < len(document):
        raise ValueError("Invalid presentation page number.")
    page = document[index]
    matrix, bounds = _fit(page.rect, min(_EDGE, width), min(_EDGE, height))
    guard(cancel)
    ink.require_raster(page)
    guard(cancel)
    raster = page.get_pixmap(matrix=matrix, colorspace=pdf.csRGB, alpha=False, annots=True)
    guard(cancel)
    session.unchanged()
    if session.revision != revision:
        raise ValueError(_STALE)
    strip_height(raster.width, raster.height)
    if raster.irect != bounds or raster.n != 3 or raster.alpha or raster.stride != 3 * raster.width:
        raise ValueError("Unexpected presentation image dimensions.")
    data = dict(index=index, revision=revision, width=raster.width, height=raster.height)
    return data, raster
