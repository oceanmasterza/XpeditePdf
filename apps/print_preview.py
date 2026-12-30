"""Device-independent single-sheet review followed by explicit Windows output."""

from PySide6.QtCore import QMarginsF, QRect, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QPageLayout, QPageSize, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import printing
from .theme import button

POINTS = QPageLayout.Unit.Point


def _label(text, muted=False):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if muted:
        label.setObjectName("subtitle")
    label.setWordWrap(True)
    return label


def _spin(label, low, high, value):
    field = QSpinBox()
    field.setAccessibleName(label)
    field.setRange(low, high)
    field.setValue(value)
    field.setKeyboardTracking(False)
    field.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    # Reserve six digits even when Windows uses a wider fallback font.
    field.setMinimumWidth(max(68, field.fontMetrics().horizontalAdvance("100000") + 12))
    return field


class Sheet(QWidget):
    def __init__(self, dark):
        super().__init__()
        self.dark = dark
        self.setAccessibleName("Print preview sheet")
        self.setMinimumSize(255, 300)
        self.data = None
        self.paper = None
        self.mode = "fit"
        self.panel = None

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor("#121920" if self.dark else "#dde3e9"))
            if self.paper is None or not self.data:
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Preparing preview…")
                return
            paper = self.paper.fullRect(POINTS)
            size = paper.size().toSize()
            size.scale(self.width() - 40, self.height() - 40, Qt.AspectRatioMode.KeepAspectRatio)
            rect = QRect(0, 0, size.width(), size.height())
            rect.moveCenter(self.rect().center())
            painter.fillRect(rect.translated(2, 3), QColor(0, 0, 0, 28))
            painter.fillRect(rect, Qt.GlobalColor.white)
            painter.setViewport(rect)
            painter.setWindow(rect)
            for slot, data in enumerate(self.data.get("tiles", (self.data,))):
                printing.draw_page(
                    painter,
                    data,
                    self.paper,
                    self.mode,
                    full_sheet=True,
                    per_sheet=self.data.get("per_sheet", 1),
                    slot=data.get("slot", slot),
                    panel=self.panel,
                )
        finally:
            painter.end()


class Preview(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.host = window
        self.token = printing.identity(window)
        self.pending = False
        self.closed = False
        self.selected = None
        self.approved = None
        self.setWindowTitle("Print preview")
        self.resize(860, 610)
        self.setMinimumWidth(620)
        if screen := window.screen():
            self.resize(
                self.size().boundedTo(screen.availableGeometry().adjusted(0, 0, -20, -60).size())
            )
        self.setStyleSheet("""
            QSpinBox::up-button, QSpinBox::down-button {width:0; border:none;}
            QComboBox:focus {border:1px solid #18ac9d;}
            QPushButton#primary:focus {border:2px solid #18ac9d;}
        """)
        self.sheet = Sheet(window.dark)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.request)
        index, count = window.index + 1, window.state["count"]
        self.inspect = _spin("Preview document page", index, index, index)
        self.first = _spin("First page", 1, count, index)
        self.last = _spin("Last page", 1, count, index)
        self.previous = button("chevron-left", "", self.inspect.stepDown, "Previous sheet")
        self.forward = button("chevron-right", "", self.inspect.stepUp, "Next sheet")
        for b in (self.previous, self.forward):
            b.ink = "#e2e8ed" if window.dark else "#23364a"
        self.sizes = QComboBox()
        self.sizes.setAccessibleName("Paper size")
        for name, paper in (
            ("A4", QPageSize.PageSizeId.A4),
            ("Letter", QPageSize.PageSizeId.Letter),
            ("A3", QPageSize.PageSizeId.A3),
            ("Legal", QPageSize.PageSizeId.Legal),
        ):
            self.sizes.addItem(name, paper)
        self.direction = QComboBox()
        self.direction.setAccessibleName("Orientation")
        self.direction.addItems(["Portrait", "Landscape"])
        self.group = QComboBox()
        self.group.setAccessibleName("Pages per side")
        self.group.setToolTip(
            "Use one page per side in the printer driver to avoid applying this layout twice."
        )
        for n in (1, 2, 4):
            self.group.addItem(f"{n} {'page' if n == 1 else 'pages'} per side", n)
        self.group.addItem("Booklet (left binding)", 2)
        self.group.addItem("Poster (2 by 2)", 1)
        self.scale = QComboBox()
        self.scale.setAccessibleName("Page scaling")
        self.scale.addItems(["Fit to printable area", "Shrink oversized pages only"])
        self.summary = _label("", True)
        self.media = _label("", True)
        self.paper_name = _label("")
        self.layer_warning = _label(
            "This PDF has layers. Print rules can hide or reveal content. Check each sheet."
        )
        self.layer_warning.setAccessibleName("Layer warning")
        self.layer_warning.hide()
        self.message = _label("")
        self.message.setAccessibleName("Print status")
        self.device = _label("")
        self.all = QPushButton(f"All {count:,} pages")
        self.all.clicked.connect(self.select_all)
        self.action = QPushButton("Printer settings…")
        self.action.setObjectName("primary")
        self.action.clicked.connect(self.proceed)
        self.reset = QPushButton("Change settings")
        self.reset.clicked.connect(self.clear_device)
        self.reset.hide()
        close = QPushButton("Close")
        close.setAccessibleName("Close print preview")
        close.clicked.connect(self.reject)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)

        layout = QHBoxLayout(self)
        layout.setSpacing(22)
        layout.setContentsMargins(18, 18, 20, 16)
        pages = QVBoxLayout()
        pages.addWidget(self.sheet, 1)
        controls = QHBoxLayout()
        self.counter = _label("Page")
        for w in (self.previous, self.counter, self.inspect, self.forward):
            controls.addWidget(w)
        controls.addStretch()
        controls.addWidget(self.summary)
        pages.addLayout(controls)
        layout.addLayout(pages, 1)
        pane = QWidget()
        pane.setFixedWidth(268)
        column = QVBoxLayout(pane)
        column.setContentsMargins(0, 2, 0, 0)
        column.setSpacing(8)
        heading = _label("Print preview")
        heading.setObjectName("dialogHeading")
        column.addWidget(heading)
        name = _label(
            self.fontMetrics().elidedText(window.path.name, Qt.TextElideMode.ElideMiddle, 256), True
        )
        name.setToolTip(window.path.name)
        column.addWidget(name)
        column.addSpacing(6)
        interval = QHBoxLayout()
        interval.addWidget(_label("Pages"))
        interval.addStretch()
        interval.addWidget(self.all)
        column.addLayout(interval)
        span = QHBoxLayout()
        span.addWidget(self.first, 1)
        span.addWidget(_label("to", True))
        span.addWidget(self.last, 1)
        column.addLayout(span)
        column.addWidget(_label("Paper and orientation"))
        options = QHBoxLayout()
        options.addWidget(self.sizes, 2)
        options.addWidget(self.direction, 3)
        column.addLayout(options)
        column.addWidget(self.paper_name)
        column.addWidget(self.media)
        column.addWidget(self.group)
        column.addWidget(self.scale)
        column.addWidget(self.device)
        column.addStretch()
        column.addWidget(self.layer_warning)
        column.addWidget(self.message)
        column.addWidget(self.reset)
        bottom = QHBoxLayout()
        bottom.addWidget(close)
        bottom.addWidget(self.action, 1)
        column.addLayout(bottom)
        layout.addWidget(pane)

        self.first.valueChanged.connect(lambda: self.range_changed(True))
        self.last.valueChanged.connect(lambda: self.range_changed(False))
        self.group.currentIndexChanged.connect(self.layout_changed)
        self.inspect.valueChanged.connect(self.changed)
        for combo in (self.sizes, self.direction, self.scale):
            combo.currentIndexChanged.connect(self.changed)
        window.bridge.failed.connect(self.failed)
        window.bridge.fatal.connect(self.failed)
        self.clear_device()
        self.first.setFocus()

    def mode(self):
        return "shrink" if self.scale.currentIndex() else "fit"

    def clear_device(self):
        self.selected = None
        self.reset.hide()
        self.paper_name.hide()
        self.sizes.show()
        self.direction.show()
        self.device.hide()
        for w in (self.first, self.last, self.all, self.sizes, self.direction):
            w.setEnabled(True)
        self.direction.setEnabled(not self.booklet())
        self.action.setText("Printer settings…")
        self.device.setText("")
        self.message.setText(
            "Preview only. Choose a printer to review its final settings before sending."
        )
        self.range_changed(True)

    def poster(self):
        return self.group.currentIndex() == 4

    def booklet(self):
        return self.group.currentIndex() == 3

    def layout_changed(self):
        if self.selected:
            self.clear_device()
        self.scale.setEnabled(not self.poster())
        if self.poster():
            with QSignalBlocker(self.scale):
                self.scale.setCurrentIndex(0)
        self.direction.setEnabled(not self.booklet())
        if self.booklet():
            with QSignalBlocker(self.direction):
                self.direction.setCurrentIndex(1)
            if self.first.value() == self.last.value() and self.token[-1] > 1:
                self.message.setText(
                    "Choose two or more pages. Booklets need landscape and short-edge duplex."
                )
        else:
            self.message.setText(
                "Preview only. Choose a printer to review its final settings before sending."
            )
        self.range_changed(True)

    def select_all(self):
        self.first.setValue(1)
        self.last.setValue(self.token[-1])

    def range_changed(self, from_first):
        self.last.setEnabled(not self.poster() and not self.selected)
        self.all.setEnabled(not self.poster() and not self.selected)
        if self.poster():
            with QSignalBlocker(self.last):
                self.last.setValue(self.first.value())
            self.counter.setText("Panel")
            self.inspect.setAccessibleName("Preview poster panel")
            self.inspect.setRange(1, 4)
            if not self.selected:
                self.message.setText(
                    "Four single-sided sheets with 6.35 mm overlap. Trim the outer paper margins before joining."
                )
            self.changed()
            return
        if self.first.value() > self.last.value():
            (self.last if from_first else self.first).setValue(
                self.first.value() if from_first else self.last.value()
            )
        n = self.group.currentData()
        self.counter.setText("Page" if n == 1 else "Side")
        self.inspect.setAccessibleName(
            "Preview document page" if n == 1 else "Preview printed side"
        )
        if self.booklet():
            count = self.last.value() - self.first.value() + 1
            self.inspect.setRange(1, 1 if count == 1 else 2 * ((count + 3) // 4))
            if not self.selected:
                self.message.setText(
                    "Choose two or more pages."
                    if count < 2
                    else "Booklet requires landscape, short-edge duplex and one copy. Blank slots pad the final pages."
                )
        elif n == 1:
            self.inspect.setRange(self.first.value(), self.last.value())
        else:
            self.inspect.setRange(1, 1 + (self.last.value() - self.first.value()) // n)
        self.changed()

    def plan(self):
        n = self.group.currentData()
        if self.poster():
            return 1, (self.first.value() - 1,)
        if n == 1:
            return n, (self.inspect.value() - 1,)
        indices = (
            self.selected[1] if self.selected else range(self.first.value() - 1, self.last.value())
        )
        if self.booklet():
            return n, printing.booklet_side(indices, self.inspect.value() - 1)
        start = (self.inspect.value() - 1) * n
        return n, tuple(indices[start : start + n])

    def changed(self):
        if self.closed:
            return
        if self.selected is None:
            paper = QPageLayout(
                QPageSize(self.sizes.currentData()),
                QPageLayout.Orientation.Landscape
                if self.direction.currentIndex()
                else QPageLayout.Orientation.Portrait,
                QMarginsF(18, 18, 18, 18),
                POINTS,
            )
        else:
            paper = self.selected[0].pageLayout()
        if not paper.isValid() or not paper.paintRect(POINTS).isValid():
            self.action.setEnabled(False)
            self.message.setText("Choose a printer with a valid printable area.")
            return
        try:
            printing.cell(paper.paintRect(POINTS), self.group.currentData(), 0)
        except ValueError as exc:
            self.timer.stop()
            self.sheet.data = None
            self.sheet.update()
            self.action.setEnabled(False)
            self.message.setText(str(exc))
            return
        self.sheet.paper = paper
        if self.selected:
            direction = (
                "Landscape"
                if paper.orientation() == QPageLayout.Orientation.Landscape
                else "Portrait"
            )
            self.paper_name.setText(f"{paper.pageSize().name()} · {direction}")
        self.sheet.mode = self.mode()
        self.sheet.panel = self.inspect.value() - 1 if self.poster() else None
        size = paper.fullRect(QPageLayout.Unit.Millimeter)
        extra = "Printer margins" if self.selected else "Estimated 6.35 mm margins"
        self.media.setText(f"{size.width():.0f} × {size.height():.0f} mm · {extra}")
        self.previous.setEnabled(self.inspect.value() > self.inspect.minimum())
        self.forward.setEnabled(self.inspect.value() < self.inspect.maximum())
        data = self.sheet.data
        n, indices = self.plan()
        if not indices:
            self.timer.stop()
            self.action.setEnabled(False)
            return
        ready = bool(data and data.get("plan") == (n, indices))
        self.action.setEnabled(
            ready
            and not self.pending
            and (not self.booklet() or self.last.value() > self.first.value())
        )
        if ready:
            self.timer.stop()
            if self.poster():
                position = ("Top left", "Top right", "Bottom left", "Bottom right")[
                    self.inspect.value() - 1
                ]
                self.summary.setText(position)
                self.sheet.setAccessibleName(f"Poster page {indices[0] + 1}, {position}")
            elif n == 1:
                self.sheet.setAccessibleName(f"Print preview of page {data['index'] + 1:,}")
                box = printing.placement(data["size"], paper.paintRect(POINTS), self.mode())
                self.summary.setText(f"{100 * box.width() / data['size'][0]:.1f}% scale")
            else:
                pages = ", ".join(f"{i + 1:,}" if i is not None else "Blank" for i in indices)
                self.sheet.setAccessibleName(f"Print preview of pages {pages}")
                self.summary.setText(f"Pages {pages}")
        else:
            self.summary.clear()
            self.sheet.setAccessibleName("Preparing print preview")
            self.sheet.data = None
            if not self.pending:
                self.timer.start(30)
        self.sheet.update()

    def request(self):
        win = self.host
        if self.closed or self.pending:
            return
        if not printing.current(win, self.token) or win.busy:
            self.reject()
            return
        self.pending = True
        self.action.setEnabled(False)
        plan = self.plan()
        n, slots = plan
        indices = tuple(i for i in slots if i is not None)
        tiles = []

        def request_tile():
            win.job(
                "print_page",
                display,
                "Preparing preview",
                index=indices[len(tiles)],
                zoom=4 if n == 1 else 2,
                preview=True,
            )

        def display(data):
            if self.closed:
                if not win.busy and win.note.toolTip() == "Cancelling…":
                    win.notify("Preview closed.")
                return
            self.pending = False
            if not printing.current(win, self.token) or data["index"] != indices[len(tiles)]:
                self.reject()
                return
            if plan != self.plan():
                self.changed()
                return
            tiles.append(dict(data, slot=slots.index(data["index"])))
            if len(tiles) < len(indices):
                self.pending = True
                request_tile()
                return
            self.layer_warning.setVisible(any(t.get("layers") for t in tiles))
            self.sheet.data = dict(tiles[0], plan=plan, per_sheet=n, tiles=tiles)
            self.changed()

        request_tile()

    def failed(self, _):
        if not self.closed:
            self.reject()

    def proceed(self):
        if self.pending or not self.sheet.data or self.closed or not self.action.isEnabled():
            return
        win = self.host
        if not printing.current(win, self.token) or win.busy:
            self.reject()
            return
        if self.selected:
            if not printing._native(self.selected[0]):
                self.clear_device()
                return
            self.approved = (*self.selected, self.mode())
            if self.group.currentData() != 1:
                self.approved += (self.group.currentData(),)
            if self.poster():
                self.approved += (1, False, True)
            if self.booklet():
                self.approved += (True,)
            self.accept()
            return
        old_message = win.note.toolTip()
        target = printing.choose(
            win,
            parent=self,
            layout=self.sheet.paper,
            bounds=(self.first.value(), self.last.value()),
        )
        if self.closed or win.busy or not printing.current(win, self.token):
            self.reject()
            return
        if not target:
            if win.note.toolTip() != old_message:
                self.message.setText(win.note.toolTip())
            return
        printer, indices = target
        if self.poster() and (problem := printing.poster_problem(printer, indices)):
            self.message.setText(problem)
            return
        if self.booklet() and (problem := printing.booklet_problem(printer, indices)):
            self.message.setText(problem)
            return
        self.selected = target
        low, high = sorted((indices[0] + 1, indices[-1] + 1))
        with QSignalBlocker(self.first), QSignalBlocker(self.last):
            self.first.setValue(low)
            self.last.setValue(high)
        self.range_changed(True)
        self.inspect.setValue(
            indices[0] + 1 if self.group.currentData() == 1 and not self.poster() else 1
        )
        for w in (self.first, self.last, self.all, self.sizes, self.direction):
            w.setEnabled(False)
        self.direction.hide()
        self.sizes.hide()
        self.paper_name.show()
        self.device.show()
        self.device.setText(
            self.fontMetrics().elidedText(printer.printerName(), Qt.TextElideMode.ElideMiddle, 255)
        )
        self.device.setToolTip(printer.printerName())
        copies = printer.copyCount()
        pages = (
            f"Page {low:,}" if low == high else f"Pages {indices[0] + 1:,} to {indices[-1] + 1:,}"
        )
        self.message.setText(
            f"{pages} · {copies} {'copy' if copies == 1 else 'copies'}. Output is rasterised. "
            "Cancellation may leave pages in the print queue."
        )
        if self.poster():
            self.message.setText(
                f"Page {low:,} on four single-sided sheets. Raster output with 6.35 mm overlap. Check each panel."
            )
        self.reset.show()
        self.action.setText("Send to printer")
        self.changed()

    def done(self, result):
        self.closed = True
        self.timer.stop()
        if self.pending and self.host.busy:
            self.host.cancel_job()
        elif not self.host.busy and self.host.note.toolTip() == "Preparing preview…":
            self.host.notify("Preview closed.")
        self.sheet.data = None
        super().done(result)


def show(window):
    if window.busy or window.print_job or not window.state.get("can_print"):
        return
    if any(d.isVisible() for d in window.findChildren(Preview)):
        return
    dialog = Preview(window)

    def finish(result):
        dialog.deleteLater()
        if (
            result == QDialog.DialogCode.Accepted
            and dialog.approved
            and printing.current(window, dialog.token)
        ):
            printing.PrintJob(window, *dialog.approved).start()

    dialog.finished.connect(finish)
    dialog.open()
