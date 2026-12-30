"""Bind a drawing or note to the same visible sheet across a worker round trip."""

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid


def _size(value):
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(type(n) in (float, int) and 1e-6 <= n <= 2_000_000 for n in value)
    )


def target(win, dialog=None):
    if (
        not isValid(win)
        or not win.isVisible()
        or not win.path
        or not win.ready
        or win.busy
        or win.print_job
        or win.bridge.dead
        or win.bridge.stopping
        or win.state.get("reason")
        or win.state.get("can_copy") is not True
        or not win.navigation.active()
        or (win.workspace and win in win.workspace._dialogs)
        or QApplication.activeModalWidget() is not dialog
        or QApplication.activePopupWidget()
    ):
        return None
    canvas = win.canvas
    data = canvas.data if isValid(canvas) else None
    if (
        not data
        or type(data.get("index")) is not int
        or data["index"] != win.index
        or not _size(data.get("size"))
        or not isinstance(data.get("image"), QImage)
        or data["image"].isNull()
        or not win.key
        or win.key[:2] != (win.state["revision"], win.index)
    ):
        return None
    return (
        win.bridge,
        win.path,
        win.open_generation,
        win.model.epoch,
        win.key,
        win.editor,
        canvas,
        data["image"].cacheKey(),
        tuple(data["size"]),
        data.get("rotation"),
    )


def start(win, dialog, *, drawing=False):
    action, field, title = (
        ("ink_info", "unit", "drawing") if drawing else ("note_info", "edge", "note")
    )
    identity = target(win)
    if identity is None:
        return
    index, revision = win.index, win.state["revision"]

    def received(data):
        if not isValid(win):
            return
        if target(win) != identity or QApplication.activeWindow() not in (None, win.window()):
            if not win.busy and (win.bridge, win.path) == identity[:2]:
                win.notify("The page changed. Try again on the current page.")
            return
        if win.cancelling:
            win.notify(f"{title.title()} cancelled.")
            return
        if (
            type(data) is not dict
            or data.keys() != {"index", "revision", "size", field}
            or type(data["index"]) is not int
            or data["index"] != index
            or type(data["revision"]) is not int
            or data["revision"] != revision
            or not _size(data["size"])
            or data["size"] != win.canvas.data["size"]
            or type(data[field]) not in (int, float)
            or not 0 < data[field] <= (75000 if drawing else min(data["size"]) / 2)
        ):
            win.notify(f"Cannot verify the {title} position. Try again on this page.")
            return
        win.notify("Use Save copy to keep changes to this page.")
        dialog(win, identity, data[field]).open()

    win.job(action, received, f"Preparing {title}", index=index, revision=revision)
