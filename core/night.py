"""Locate areas to leave in their original colours on the reading canvas."""

from collections import OrderedDict
from math import isfinite
from threading import Event

import pymupdf as pdf

from .ink import check_ink
from .page_objects import check_rotation, paint_log, view_rotation
from .paint_colours import MAX_PAINTS, paint_colours

_PAINT = pdf.mupdf.FZ_STEXT_FILLED | pdf.mupdf.FZ_STEXT_STROKED
_GRAPHIC = {"fill-image", "fill-path", "stroke-path", "fill-shade"}
_LIMIT = 96
_CHROMA = 24


class RegionCache:
    """Eight recent sets of point coordinates, independent of zoom or DPI.

    Never retain page wrappers, characters, paint logs or secondary rasters.
    An edit, undo, redo or recovery changes the session revision.
    """

    def __init__(self):
        self._entries = OrderedDict()
        self._revision = None

    def get(self, revision, page, textpage):
        if self._revision != revision:
            self._entries.clear()
            self._revision = revision
        key = page.number, page.rotation, tuple(page.rect)
        if key in self._entries:
            self._entries.move_to_end(key)
        else:
            boxes = protected_regions(page, textpage)
            self._entries[key] = None if boxes is None else tuple(map(tuple, boxes))
            if len(self._entries) > 8:
                self._entries.popitem(last=False)
        cached = self._entries[key]
        return None if cached is None else [list(box) for box in cached]


def _coloured_ink(page, log, project):
    """Match colour to actual ink, including strokes and off-page origins.

    The clipped text page can report only the fill colour of a stroked run
    or omit an italic glyph whose overhang still enters the crop.
    """
    ink = set()
    paints = paint_colours(page, log)
    if not paints:
        return None
    for index, colour in paints:
        if max(colour) - min(colour) > _CHROMA / 255:
            box = project(log[index][1])
            if not box.is_empty:
                ink.add(tuple(box))
                if len(ink) > _LIMIT:
                    return None
    return ink


def _regions(page, textpage):
    if textpage.parent != page:
        return None
    # An image in a tiled pattern is logged only once. Type 3 glyphs can
    # contain images that do not appear in the drawing log at all.
    check_rotation(page)
    check_ink(page, Event(), protect_images=True)
    area, turn = page.rect, view_rotation(page)
    log = paint_log(page)
    if len(log) > MAX_PAINTS:
        return None
    boxes, labels = set(), set()

    def project(coords):
        if len(coords) != 4 or not all(map(isfinite, coords)):
            raise ValueError("Invalid paint bounds.")
        box = pdf.Rect(coords) * turn
        if box.is_empty or box.is_infinite or area in box:
            raise ValueError("Cannot isolate this drawing.")
        return box & area

    for kind, bounds in log:
        if kind in ("fill-text", "stroke-text", "ignore-text"):
            continue
        if kind not in _GRAPHIC:
            return None
        box = project(bounds)
        if not box.is_empty:
            boxes.add(tuple(box))
            if len(boxes) > _LIMIT:
                return None

    # Use the clipped text page already built by the viewer for labels.
    # Coloured labels and their background stay together. A scanned page
    # with only invisible OCR text needs no colour change.
    visible = False
    remaining = 16384
    for block in textpage.extractDICT()["blocks"]:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                remaining -= 1
                flags = span["char_flags"]
                if remaining < 0 or flags & pdf.mupdf.FZ_STEXT_CLIPPED:
                    return None
                if not flags & _PAINT or not span["text"].strip():
                    continue
                if span["alpha"] != 255:
                    return None
                visible = True
                rgb = span["color"]
                r, g, b = rgb >> 16, rgb >> 8 & 255, rgb & 255
                if max(r, g, b) - min(r, g, b) > _CHROMA:
                    label = project(span["bbox"])
                    if not label.is_empty:
                        labels.add(tuple(label))
                        if len(labels) > _LIMIT:
                            return None
    if not visible:
        return None
    ink = _coloured_ink(page, log, project)
    if ink is None or len(ink) * len(labels) > 4096:
        return None
    # Use the original label to test intersections. Growing the query box
    # on each match could chain unrelated labels together.
    unmatched = ink.copy()
    for label in labels:
        original = pdf.Rect(label)
        merged = pdf.Rect(original)
        found = False
        for bounds in ink:
            if original.intersects(bounds):
                merged.include_rect(bounds)
                unmatched.discard(bounds)
                found = True
        if not found or area in merged:
            return None
        boxes.add(tuple(merged))
    boxes.update(unmatched)
    return [list(box) for box in sorted(boxes)] if len(boxes) <= _LIMIT else None


def protected_regions(page, textpage):
    """Return displayed point rectangles, [] for plain text or None to skip.

    This optional display pass must never turn a readable page into an error.
    It changes neither the page colours nor the original raster buffers.
    """
    try:
        return _regions(page, textpage)
    except (
        ArithmeticError,
        AttributeError,
        LookupError,
        MemoryError,
        ReferenceError,
        RuntimeError,
        TypeError,
        ValueError,
        pdf.mupdf.FzErrorBase,
    ):
        return None
