"""Save the visible point of a displayed sheet, independent of device pixels."""

from PySide6.QtCore import QPoint, QTimer
from shiboken6 import isValid


def _axis(origin, page, viewport):
    start, end = max(0, origin), min(viewport, origin + page)
    if end <= start:
        return None
    if page > viewport:
        if origin == 0:
            return [0.0, 0.0]
        if origin + page == viewport:
            return [1.0, 1.0]
    # A short sheet in continuous mode can be near either edge, with
    # another page occupying the centre of the viewport.
    centre = (start + end) / 2
    return [(centre - origin) / page, centre / viewport]


def _ready(win):
    if (
        not isValid(win)
        or not win.ready
        or win.busy
        or not win.path
        or win.bridge.dead
        or win.bridge.stopping
        or not win.key
        or win.key[:3] != (win.state["revision"], win.index, win.zoom)
    ):
        return False
    page, paper = win.canvas, win.paper
    if (
        not isValid(page)
        or not isValid(paper)
        or page.isHidden()
        or paper.isHidden()
        or not page.data
        or page.data.get("index") != win.index
        or page.parentWidget() is not paper.viewport()
        or paper.viewport().size().isEmpty()
    ):
        return False
    if win.flow is None:
        return paper is win.single and paper.widget() is page
    return (
        paper is win.flow
        and paper.geometry_map is not None
        and paper.pages.get(win.index) is page
        and not paper.arranging
    )


def capture(win):
    """Return horizontal and vertical [page, viewport] fractions, or None.

    An inactive tab may still have a valid layout. Never activate it or
    consult the PDF to obtain a position.
    """
    if not _ready(win):
        return None
    page, viewport = win.canvas, win.paper.viewport()
    origin = page.mapTo(viewport, QPoint())
    x = _axis(origin.x(), page.width(), viewport.width())
    y = _axis(origin.y(), page.height(), viewport.height())
    return [x, y] if x and y else None


def _offset(axis, page, viewport):
    local = round(axis[0] * page - axis[1] * viewport)
    # Keep at least one pixel of the requested sheet on screen, even if
    # it was barely visible on a much larger display.
    return max(1 - viewport, min(page - 1, local))


def restore(win, anchor):
    """Apply a position to the current, newly drawn sheet. Return success."""
    if not _ready(win) or not win.navigation.active():
        return False
    if (
        not isinstance(anchor, (list, tuple))
        or len(anchor) != 2
        or not all(
            isinstance(axis, (list, tuple))
            and len(axis) == 2
            and all(type(x) in (float, int) and 0 <= x <= 1 for x in axis)
            for axis in anchor
        )
    ):
        return False
    x_axis, y_axis = map(tuple, anchor)
    page, paper = win.canvas, win.paper
    view = paper.viewport()
    hbar, vbar = paper.horizontalScrollBar(), paper.verticalScrollBar()
    flow = win.flow

    def apply():
        left = _offset(x_axis, page.width(), view.width())
        top = _offset(y_axis, page.height(), view.height())
        if flow is not None:
            # A virtual position may exceed 32 bits and the scrollbar can
            # be rounded to a far less precise unit. Use learned geometry.
            flow.arrange(flow.geometry_map.top(win.index) + top, left)
        else:
            hbar.setValue(left)
            vbar.setValue(top)

    def position():
        if flow is not None:
            return hbar.value(), flow.y - flow.geometry_map.top(win.index), flow.motion
        return hbar.value(), vbar.value()

    def identity():
        return (
            win.navigation.generation,
            win.open_generation,
            win.model.epoch,
            win.path,
            win.key,
            win.night,
            win.editor,
            win.window().size(),
        )

    def layout():
        return view.size(), hbar.maximum(), vbar.maximum()

    apply()
    initial, location, geometry = identity(), position(), layout()
    selection, hits = page.selected, page.hits

    def settle():
        # Qt can post the viewport resize after the initial render. A later
        # navigation, interaction or tab switch always supersedes this fix.
        if (
            win.canvas is page
            and win.paper is paper
            and win.flow is flow
            and _ready(win)
            and win.navigation.active()
            and identity() == initial
            and page.selected is selection
            and page.hits is hits
            and page.anchor is None
            and page.drag is None
            and position() == location
            and layout() != geometry
        ):
            apply()

    QTimer.singleShot(0, page, settle)
    return True
