"""Select original thumbnails and review a single move or copy before applying it."""

from bisect import bisect_left, bisect_right

from PySide6.QtCore import QIdentityProxyModel, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListView,
    QVBoxLayout,
)
from shiboken6 import isValid

from .extract_choice import button, label
from .number_pages import _target
from .theme import FocusDialog


class Thumbnails(QIdentityProxyModel):
    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return f"Page {index.row() + 1:,}"
        if role == Qt.ItemDataRole.SizeHintRole:
            return QSize(185, 98)
        return super().data(index, role)


class Pages(QListView):
    """Keep dragging inside the review dialog. Do not put PDF data on the clipboard."""

    dropped = Signal(int)

    def __init__(self, source):
        super().__init__()
        self.setAccessibleName("Pages in original order")
        self.thumbs = Thumbnails(self)
        self.thumbs.setSourceModel(source)
        self.setModel(self.thumbs)
        self.setUniformItemSizes(True)
        self.setIconSize(QSize(74, 84))
        self.setMinimumWidth(220)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.origin = None
        self.gap = None
        self.scroll = QTimer(self, interval=45)
        self.scroll.timeout.connect(self.advance)

    def mousePressEvent(self, event):
        self.reset_drag()
        link = self.indexAt(event.position().toPoint())
        if (
            event.button() == Qt.MouseButton.LeftButton
            and link.isValid()
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            self.origin = event.position().toPoint()
            if self.selectionModel().isSelected(link):
                self.setFocus()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.origin is None:
            return super().mouseMoveEvent(event)
        point = event.position().toPoint()
        if (
            self.gap is None
            and (point - self.origin).manhattanLength() < QApplication.startDragDistance()
        ):
            return
        self.point = point
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        if not self.scroll.isActive():
            self.scroll.start()
        self.indicate()

    def advance(self):
        bar = self.verticalScrollBar()
        if self.point.y() < 24:
            bar.setValue(bar.value() - 22)
        elif self.point.y() > self.viewport().height() - 24:
            bar.setValue(bar.value() + 22)
        self.indicate()

    def indicate(self):
        point = QPoint(self.point)
        point.setX(self.viewport().width() // 2)
        point.setY(min(max(0, point.y()), self.viewport().height() - 1))
        index = self.indexAt(point)
        self.gap = (
            index.row() + int(point.y() > self.visualRect(index).center().y())
            if index.isValid()
            else self.model().rowCount()
        )
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.gap is None:
            return
        end = self.gap == self.model().rowCount()
        item = self.visualRect(self.model().index(self.gap - int(end), 0))
        y = item.bottom() if end else item.top()
        with QPainter(self.viewport()) as painter:
            painter.setPen(QPen(QColor("#08a99b"), 4))
            painter.drawLine(3, y, self.viewport().width() - 3, y)

    def reset_drag(self):
        self.scroll.stop()
        self.origin = None
        self.gap = None
        self.viewport().unsetCursor()
        self.viewport().update()

    def mouseReleaseEvent(self, event):
        if self.origin is None:
            return super().mouseReleaseEvent(event)
        gap = self.gap
        start = self.indexAt(self.origin)
        self.reset_drag()
        if gap is not None:
            if self.viewport().rect().contains(event.position().toPoint()):
                self.dropped.emit(gap)
        elif start.isValid():
            self.setCurrentIndex(start)
        self.setState(QAbstractItemView.State.NoState)

    def keyPressEvent(self, event):
        if self.origin is not None and event.key() == Qt.Key.Key_Escape:
            self.reset_drag()
            return
        super().keyPressEvent(event)


def preview(selected, copy, base_count, at):
    """Show the new neighbours without allocating a row for every document page."""
    size = len(selected)
    total = base_count + (size if copy else 0)
    start = max(0, at - 2)
    stop = min(total, at + size + 2)
    if total <= 9:
        start, stop = 0, total

    def page(position):
        if at <= position < at + size:
            return selected[position - at] + 1
        rank = position if position < at else position - size
        # Each omitted original before this rank advances the source by one.
        skipped = 0 if copy else bisect_right(range(size), rank, key=lambda i: selected[i] - i)
        return rank + skipped + 1

    slots = list(range(start, min(stop, at + 3)))
    if stop > at + 3:
        slots.extend(range(at + 3 if total <= 9 else max(at + 3, at + size - 2), stop))
    text = ["\u2026"] if start else []
    previous = start - 1
    for position in slots:
        if position > previous + 1:
            text.append("\u2026")
        text.append(str(page(position)))
        previous = position
    if stop < total:
        text.append("\u2026")
    return " \u2192 ".join(text)


class Organise(FocusDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Organise pages")
        self.resize(640, 495)
        self.count = window.state["count"]
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.addWidget(label("Organise pages", "dialogHeading"))
        row = QHBoxLayout()
        row.setSpacing(20)
        outer.addLayout(row, 1)
        self.pages = Pages(window.model)
        row.addWidget(self.pages, 4)
        settings = QVBoxLayout()
        settings.setSpacing(10)
        row.addLayout(settings, 5)
        help_text = label(
            "Ctrl+click to select separate pages. Shift+click selects a range. Drag the selection to a gap or choose a destination below.",
            "subtitle",
        )
        help_text.setWordWrap(True)
        settings.addWidget(help_text)
        self.summary = label("")
        self.summary.setWordWrap(True)
        settings.addWidget(self.summary)
        self.mode = QComboBox()
        self.mode.setAccessibleName("Page action")
        self.mode.addItems(["Move pages", "Copy pages"])
        settings.addWidget(self.mode)
        target = QHBoxLayout()
        self.side = QComboBox()
        self.side.setAccessibleName("Position in original order")
        self.side.addItems(["Before page", "After page", "At beginning", "At end"])
        target.addWidget(self.side)
        self.position = QLineEdit(str(window.index + 1))
        self.position.setAccessibleName("Original page number")
        target.addWidget(self.position)
        settings.addLayout(target)
        self.status = label("")
        self.status.setWordWrap(True)
        settings.addWidget(self.status)
        self.preview = label("")
        self.preview.setWordWrap(True)
        settings.addWidget(self.preview)
        settings.addStretch()
        controls = QHBoxLayout()
        self.cancel = button("Cancel", "tool")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        controls.addStretch()
        controls.addWidget(self.cancel)
        self.go = button("Move pages", "primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        controls.addWidget(self.go)
        settings.addLayout(controls)
        self.pages.setCurrentIndex(self.pages.model().index(window.index, 0))
        self.pages.setFocus()
        self.pages.selectionModel().selectionChanged.connect(self.selection_changed)
        self.pages.dropped.connect(self.drop)
        self.position.textChanged.connect(self.refresh)
        self.mode.currentIndexChanged.connect(self.refresh)
        self.side.currentIndexChanged.connect(self.refresh)
        self.selection_changed()

    def drop(self, gap):
        self.side.setCurrentIndex(3 if gap == self.count else 0)
        self.position.setText(str(min(gap + 1, self.count)))
        self.refresh()

    def selection_changed(self):
        self.indices = sorted(idx.row() for idx in self.pages.selectedIndexes())
        values = ", ".join(str(n + 1) for n in self.indices[:7])
        if len(self.indices) > 7:
            values += "\u2026"
        self.summary.setText(
            f"{len(self.indices):,} selected   \u00b7   {values}" if values else "No pages selected"
        )
        self.refresh()

    def refresh(self):
        self.options = None
        copy = self.mode.currentIndex() == 1
        self.go.setText(self.mode.currentText())
        self.go.setAccessibleName(self.mode.currentText())
        side = self.side.currentIndex()
        self.position.setVisible(side < 2)
        text = self.position.text().strip()
        n = int(text) if text.isascii() and text.isdecimal() and len(text) <= 10 else 0
        indices = self.indices
        if not indices:
            message = "Select one or more pages."
        elif side < 2 and not 1 <= n <= self.count:
            message = f"Enter a page from 1 to {self.count:,}."
        else:
            gap = (n - 1, n, 0, self.count)[side]
            at = gap if copy else gap - bisect_left(indices, gap)
            size = len(indices)
            if not copy and at == indices[0] and indices[-1] - indices[0] + 1 == size:
                message = "Choose a different position to move these pages."
            else:
                span = f"page {at + 1:,}" if size == 1 else f"pages {at + 1:,}\u2013{at + size:,}"
                message = f"Selection becomes {span} of {self.count + (size if copy else 0):,}. Original selection order is preserved."
                self.options = dict(selected=indices, copy=copy, base_count=self.count, at=at)
        self.preview.setText(
            "New order (original page numbers)\n" + preview(**self.options) if self.options else ""
        )
        self.status.setText(message)
        self.status.setAccessibleName(message)
        self.go.setEnabled(self.options is not None)

    def accept(self):
        self.refresh()
        if self.options:
            super().accept()


def start(window):
    target = _target(window)
    if target is None or window.state.get("numbered"):
        return
    dialog = Organise(window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not isValid(dialog):
            return
        options = dialog.options
    finally:
        if isValid(dialog):
            dialog.deleteLater()
    if options and _target(window) == target:
        window.edit("reorder", **options)
