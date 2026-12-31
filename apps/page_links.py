"""On-demand navigation within one PDF. No executable actions cross the pipe."""

from math import isfinite

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QListWidget, QVBoxLayout

from .theme import FocusDialog


def _items(data, size, count):
    items = data["items"]
    if (
        type(data["partial"]) is not bool
        or type(data.get("truncated", False)) is not bool
        or not isinstance(items, list)
        or len(items) > 512
    ):
        raise ValueError
    width, height = size
    for left, top, right, bottom, target in items:
        if (
            not all(type(n) in (int, float) and isfinite(n) for n in (left, top, right, bottom))
            or not (0 <= left < right <= width and 0 <= top < bottom <= height)
            or type(target) is not int
            or not 0 <= target < count
        ):
            raise ValueError
    return sorted(items, key=lambda row: (row[1], row[0]))


def _label(item, size, words):
    left, top, right, bottom, target = item
    parts = []
    for x0, y0, x1, y1, text, *_ in words:
        if left <= (x0 + x1) / 2 < right and top <= (y0 + y1) / 2 < bottom:
            parts.append(text[:80])
            if len(parts) >= 12:
                break
    # Keep the destination outside the document-supplied label.
    text = " ".join(" ".join(parts).split())
    text = "".join(c for c in text if c.isprintable())
    if not text:
        text = f"{left / size[0]:.0%} across, {top / size[1]:.0%} down"
    if len(text) > 80:
        text = text[:79] + "…"
    return f"Page {target + 1:,}     \u2068{text}\u2069"


class Links(FocusDialog):
    def __init__(self, window, items, partial, follow):
        super().__init__(window)
        self.setWindowTitle(f"Links on page {window.index + 1:,}")
        self.resize(510, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        title = QLabel("Go to a page in this PDF")
        title.setObjectName("dialogHeading")
        layout.addWidget(title)
        rows = self.rows = QListWidget()
        rows.setAccessibleName("Internal links in page order")
        page = window.canvas.data
        words = page["words"] if window.state.get("can_copy") else ()
        # Bound intersections on unusually dense pages. Coordinates remain usable.
        if len(items) * len(words) > 100_000:
            words = ()
        for item in items:
            rows.addItem(_label(item, page["size"], words))
        rows.setCurrentRow(0)
        layout.addWidget(rows, 1)
        hint = "Ctrl+click a link on the page to follow it. Alt+Left goes back."
        if partial:
            hint = "Some links are unavailable. " + hint
        note = QLabel(hint)
        note.setWordWrap(True)
        layout.addWidget(note)
        button = QDialogButtonBox.StandardButton
        controls = QDialogButtonBox(button.Ok | button.Cancel)
        controls.button(button.Ok).setText("Go to page")
        controls.button(button.Ok).setDefault(True)
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)
        rows.itemActivated.connect(lambda _: self.accept())

        def selected():
            # Windows accessibility selection can move without moving the cursor.
            selection = rows.selectedItems()
            if len(selection) == 1 and 0 <= (row := rows.row(selection[0])) < len(items):
                follow(items[row][4])

        self.accepted.connect(selected)
        rows.setFocus()


def request(window, point, release=None):
    def identity():
        return window.open_generation, window.path, window.state["revision"], window.index

    initial = identity()

    def current():
        return (
            window.ready
            and not window.busy
            and not window.print_job
            and window.navigation.active()
            and identity() == initial
        )

    def follow(target):
        if not current():
            return
        if target == window.index:
            window.notify("This link points to the current page.")
            return

        def arrived():
            window.notify(f"Page {target + 1:,}. Alt+Left goes back.")

        window.goto(target, after_draw=arrived)

    def received(data):
        if not current():
            return
        try:
            if (
                any(type(data[k]) is not int for k in ("index", "revision", "count"))
                or data["index"] != window.index
                or data["revision"] != window.state["revision"]
                or data["count"] != window.state["count"]
            ):
                raise ValueError
            items = _items(data, window.canvas.data["size"], data["count"])
        except (KeyError, TypeError, ValueError, OverflowError):
            window.notify("The links on this page could not be read safely.")
            return
        if point is not None:
            # Even a short click can cross the boundary of a small word link.
            for x, y in (point, release or point):
                items = [r for r in items if r[0] <= x < r[2] and r[1] <= y < r[3]]
            if len(items) == 1 and not data.get("truncated"):
                follow(items[0][4])
                return
        if not items:
            where = "here" if point is not None else "on this page"
            extra = " Some links could not be checked." if data.get("truncated") else ""
            window.notify(f"No supported internal links found {where}.{extra}")
            return
        dialog = Links(window, items, data["partial"] or data.get("truncated"), follow)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()
        window.notify("Only links within this PDF are available.")

    window.job("page_links", received, "Reading page links", index=window.index)
