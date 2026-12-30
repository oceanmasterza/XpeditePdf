"""Screen-only reading colours, applied once over the composed page and detail tiles."""

from math import ceil, isfinite

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QRegion


def _exposed(dirty, size, data):
    boxes = data["night_regions"]
    if not isinstance(boxes, list) or len(boxes) > 96:
        return None
    width, height = size.width(), size.height()
    sx, sy = width / data["size"][0], height / data["size"][1]
    image = data["image"]
    # Rounded raster extents and smooth interpolation can move an edge.
    # Include adjacent source pixels even on a magnified base preview.
    pad = ceil(2 * max(1, width / image.width(), height / image.height()))
    area = QRegion(dirty)
    for box in boxes:
        if (
            not isinstance(box, list)
            or len(box) != 4
            or not all(type(n) in (int, float) and 0 <= n <= 2_000_000 and isfinite(n) for n in box)
        ):
            return None
        x, y, r, b = box
        if x >= r or y >= b or r > data["size"][0] or b > data["size"][1]:
            return None
        rect = QRectF(x * sx, y * sy, (r - x) * sx, (b - y) * sy).toAlignedRect()
        rect.adjust(-pad, -pad, pad, pad)
        if dirty.intersects(rect):
            area = area.subtracted(QRegion(rect))
            if area.isEmpty():
                return None
    return area


def recolour(painter, dirty, size, data):
    area = _exposed(dirty, size, data)
    if area is None:
        return
    painter.save()
    try:
        painter.setClipRegion(area, Qt.ClipOperation.IntersectClip)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Exclusion)
        painter.fillRect(dirty, QColor(233, 227, 221))
    finally:
        painter.restore()


def restore(win):
    """Remove screen masks immediately without replacing pixels or reflowing the book."""
    for data in win.cache.values():
        data.pop("night_regions", None)
    for page in win.flow.pages.values() if win.flow else (win.canvas,):
        if page.data:
            page.data.pop("night_regions", None)
            page.update()
