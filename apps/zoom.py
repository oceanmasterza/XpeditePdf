"""One-shot viewport fits and percentage presets for the current sheet."""

from math import isfinite

from PySide6.QtCore import Qt, QTimer

MAX_ZOOM = 6.667


def _available(win):
    return (
        win.path
        and (not win.busy or win.searching)
        and not win.bridge.dead
        and not win.bridge.stopping
        and not win.print_job
        and win.navigation.active()
    )


def _selection(win):
    words = win.canvas.selected
    if not words or not win.state.get("can_copy", True):
        return None
    w, h = win.canvas.data["size"]
    x0, y0, x1, y1 = w, h, 0, 0
    for x, y, r, b, *_ in words:
        if not (isfinite(x) and isfinite(y) and isfinite(r) and isfinite(b) and x < r and y < b):
            return None
        x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, r), max(y1, b)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 > x0 and y1 > y0:
        return x0, y0, x1, y1
    return None


def apply(win, choice):
    if not _available(win):
        return
    if not isinstance(choice, int) and not (win.ready and win.canvas.data):
        return
    if choice == "page":
        win.fit()
        return
    view = win.paper.viewport()
    focus = None
    # Leave room for scrollbars that may appear when the new scale is painted.
    if choice == "width":
        scale = max(1, view.width() - 24) / win.canvas.data["size"][0]
    elif choice == "selection":
        box = _selection(win)
        if box is None:
            win.notify("Select words on this page before zooming to them.")
            return
        x, y, r, b = box
        scale = min(max(1, view.width() - 48) / (r - x), max(1, view.height() - 48) / (b - y))
        focus = (x + r) / 2, (y + b) / 2
    else:
        scale = choice / 75
    win.zoom = min(MAX_ZOOM, scale)
    win.render(keep_scroll=True, focus=focus)


def finish_centring(win, focus):
    """Correct for scrollbars appearing after a fit. Do not undo a scroll."""
    paper = win.paper
    canvas = win.canvas
    generation = win.navigation.generation
    horizontal = paper.horizontalScrollBar()
    vertical = paper.verticalScrollBar()

    def position():
        return horizontal.value(), vertical.value(), getattr(paper, "motion", None)

    original = position()
    size = paper.viewport().size()

    def adjust():
        if (
            win.paper is not paper
            or win.canvas is not canvas
            or generation != win.navigation.generation
            or not win.ready
            or position() != original
            or paper.viewport().size() == size
        ):
            return
        view = paper.viewport()
        x = round(focus[0] * win.zoom - view.width() / 2)
        y = round(focus[1] * win.zoom - view.height() / 2)
        if win.flow:
            paper.arrange(paper.geometry_map.top(win.index) + y, x)
        else:
            horizontal.setValue(x)
            vertical.setValue(y)

    QTimer.singleShot(0, canvas, adjust)


def populate(win):
    """Build actions only while the compact zoom button is open."""
    menu = win.percent.menu()
    menu.clear()
    if not _available(win):
        return
    instance = win.model.epoch, win.key, win.canvas

    def item(title, choice):
        action = menu.addAction(title)

        def trigger():
            if (win.model.epoch, win.key, win.canvas) == instance:
                apply(win, choice)

        action.triggered.connect(trigger)
        return action

    ready = win.ready and win.canvas.data is not None
    item("Fit page\tCtrl+0", "page").setEnabled(ready)
    item("Fit width\tCtrl+Shift+2", "width").setEnabled(ready)
    selection = item("Zoom to selection\tCtrl+4", "selection")
    selection.setEnabled(ready and _selection(win) is not None)
    menu.addSeparator()
    for percent in (25, 50, 75, 100, 125, 150, 200, 300, 400, 500):
        action = item(f"{percent}%" + ("\tCtrl+1" if percent == 100 else ""), percent)
        action.setCheckable(True)
        action.setChecked(abs(win.zoom * 75 - percent) < 0.005)
    menu.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
