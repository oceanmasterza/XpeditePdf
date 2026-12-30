"""Compare the visible pages in original screen colours, including annotations."""

from math import isfinite

import pymupdf as pdf

from . import ink
from .engine import guard
from .page_crop import _geometry as page_boxes
from .page_objects import check_rotation
from .slides import _fit
from .worker import strip_height

_EDGE = 1536
_TILE = 64
_JOIN = 8
_INVALID = "Cannot compare this page at the selected resolution."


def _geometry(page, cancel):
    guard(cancel)
    if page is None:
        return 0, 0, 0
    check_rotation(page)
    # MuPDF may display default Letter dimensions for an empty page box,
    # or silently substitute a scale for an invalid UserUnit.
    node = page.this.pdf_page_from_fz_page().obj()
    crop = page_boxes(node)[0]
    area = pdf.mupdf.FzRect()
    pdf.mupdf.pdf_page_obj_transform(node, area, pdf.mupdf.FzMatrix())
    rect = page.rect
    if (
        pdf.Rect(area) != crop
        or not all(map(isfinite, rect))
        or rect.is_empty
        or rect.is_infinite
        or rect.x0
        or rect.y0
        or max(rect.width, rect.height) > 2_000_000
    ):
        raise ValueError(_INVALID)
    ink.require_raster(page)
    guard(cancel)
    return rect.width, rect.height, page.rotation


def _render(page, matrix, cancel):
    if page is None:
        return None
    bounds = (page.rect * matrix).irect
    if not (0 < bounds.width <= _EDGE and 0 < bounds.height <= _EDGE):
        raise ValueError(_INVALID)
    guard(cancel)
    pix = page.get_pixmap(matrix=matrix, colorspace=pdf.csRGB, alpha=False, annots=True)
    guard(cancel)
    if pix.irect != bounds or pix.n != 3 or pix.alpha or pix.stride != pix.width * 3:
        raise ValueError(_INVALID)
    return pix


def _equal(left, right, cancel):
    # The pixmaps own these views. Use bounded C-level byte comparisons,
    # not a per-channel Python loop or a probabilistic equality test.
    a, b = left.samples_mv, right.samples_mv
    step = left.stride * _TILE
    for pos in range(0, len(a), step):
        guard(cancel)
        if a[pos : pos + step].tobytes() != b[pos : pos + step].tobytes():
            return False
    return True


def _union(boxes):
    x0, y0, x1, y1 = zip(*boxes)
    return [min(x0), min(y0), max(x1), max(y1)]


def _regions(tiles, cancel):
    """Join nearby ink across tile boundaries without bridging a large gap."""
    boxes = []
    while tiles:
        pending, group = [tiles.popitem()], []
        while pending:
            guard(cancel)
            (x, y), box = pending.pop()
            group.append(box)
            x0, y0, x1, y1 = box
            for i in (x - 1, x, x + 1):
                for j in (y - 1, y, y + 1):
                    other = tiles.get((i, j))
                    if other is not None:
                        left, top, right, bottom = other
                        if max(x0 - right, left - x1, y0 - bottom, top - y1) <= _JOIN:
                            pending.append(((i, j), tiles.pop((i, j))))
        boxes.append(_union(group))
    if not boxes:
        raise ValueError("No visible region explains the pixel difference.")
    # On a densely scattered change, avoid covering the page with borders.
    return [_union(boxes)] if len(boxes) > 64 else sorted(boxes, key=lambda b: (b[1], b[0]))


def _differences(left, right, cancel):
    from PIL import Image, ImageChops

    # Decode one band at a time. Keep all RGB channels so that a change
    # between colours of equal brightness is visible to the comparison.
    tiles = {}
    for y in range(0, left.height, _TILE):
        guard(cancel)
        h = min(_TILE, left.height - y)
        size = left.width, h
        band = slice(y * left.stride, (y + h) * left.stride)
        with (
            Image.frombytes("RGB", size, left.samples_mv[band]) as a,
            Image.frombytes("RGB", size, right.samples_mv[band]) as b,
            ImageChops.difference(a, b) as diff,
        ):
            if not diff.getbbox():
                continue
            for x in range(0, left.width, _TILE):
                with diff.crop((x, 0, min(x + _TILE, left.width), h)) as tile:
                    if box := tile.getbbox():
                        x0, y0, x1, y1 = box
                        tiles[x // _TILE, y // _TILE] = x + x0, y + y0, x + x1, y + y1
    return _regions(tiles, cancel)


def assess(left, right, cancel, *, preview=False):
    """Return a scan code or (code, metadata, RGB pair) on a common point scale."""
    guard(cancel)
    if left is right is None:
        raise ValueError("Choose at least one page to compare.")
    a, b = _geometry(left, cancel), _geometry(right, cancel)
    area = pdf.Rect(0, 0, max(a[0], b[0]), max(a[1], b[1]))
    matrix, cell = _fit(area, _EDGE, _EDGE)
    code = "W" if right is None else "S" if left is None else "G" if a != b else ""
    if code in ("W", "S") and not preview:
        return code
    l_pix = _render(left, matrix, cancel)
    r_pix = _render(right, matrix, cancel)
    if not code:
        code = "=" if _equal(l_pix, r_pix, cancel) else "D"
    guard(cancel)
    if not preview:
        return code

    boxes = _differences(l_pix, r_pix, cancel) if code == "D" else []
    width, height = 2 * cell.width, cell.height
    strip_height(width, height)
    pair = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, width, height), False)
    pair.clear_with(255)
    data = dict(width=width, height=height, boxes=boxes)
    for key, x, pix in (("left", 0, l_pix), ("right", cell.width, r_pix)):
        guard(cancel)
        if pix is None:
            data[key] = [0, 0]
        else:
            data[key] = [pix.width, pix.height]
            pix.set_origin(x, 0)
            pair.copy(pix, pix.irect)
    guard(cancel)
    return code, data, pair
