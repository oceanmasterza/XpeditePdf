"""Page numbering and shared controls for fixed headers and footers."""

from html import escape

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from core.number_options import POSITIONS, label, validate

from .extract_choice import button
from .extract_choice import label as caption


class _Placement(QWidget):
    """Diagram only. A physical fit is checked by the worker on every page."""

    def __init__(self):
        super().__init__()
        self.setFixedWidth(78)
        self.setMinimumHeight(70)
        self.position = ""

    def place(self, position):
        self.position = position
        self.setAccessibleDescription(position.replace("-", " ").capitalize())
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            height = min(self.height() - 2, 94)
            width = height * 0.76
            page = QRectF(0, 0, width, height)
            page.moveCenter(QRectF(self.rect()).center())
            painter.setPen(QPen(QColor("#b7c7d1"), 1))
            painter.setBrush(Qt.GlobalColor.white)
            painter.drawRoundedRect(page, 3, 3)
            painter.translate(page.topLeft())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#d7e0e7"))
            for i, length in enumerate((0.55, 0.70, 0.70, 0.62, 0.36)):
                painter.drawRoundedRect(
                    QRectF(width * 0.15, height * (0.29 + i * 0.09), width * length, 3), 1, 1
                )
            for edge, y in (("top", 0.13), ("bottom", 0.87)):
                for align, x in (("left", 0.2), ("center", 0.5), ("right", 0.8)):
                    chosen = self.position == f"{edge}-{align}"
                    painter.setBrush(QColor("#08796f" if chosen else "#d7e0e7"))
                    w, h = (13, 7) if chosen else (5, 3)
                    painter.drawRoundedRect(
                        QRectF(width * x - w / 2, height * y - h / 2, w, h), 2, 2
                    )


def _example(name):
    # A read-only line preserves spaces and lets a keyboard user scroll through
    # even 57 wide glyphs. Never treat a prefix or suffix as rich text.
    field = QLineEdit()
    field.setReadOnly(True)
    field.setAccessibleName(name)
    field.setObjectName("numberSample")
    field.setMinimumWidth(40)
    field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    return field


def _number(control):
    value = control.text().strip()
    if not (1 <= len(value) <= 10 and value.isascii() and value.isdecimal()):
        raise ValueError(f"{control.accessibleName()} must be a whole number.")
    return int(value)


class _RangeDialog(QDialog):
    """Shared range, layout and validation for running text operations."""

    def __init__(self, window, count, index):
        super().__init__(window)
        self.count, self.index = count, index
        self.selection = None
        self.setWindowTitle(self.title)
        panel, ink, alert = (
            ("#263847", "#91e4d7", "#ffb4a3") if window.dark else ("#eef5f6", "#00675f", "#a33426")
        )
        warning, text = ("#382f20", "#f3dfbb") if window.dark else ("#fff6e4", "#644811")
        self.setStyleSheet(
            f"#numberPreview {{background:{panel};border-radius:8px;}}"
            "#numberPreview QWidget {background:transparent;}"
            f"QLineEdit#numberSample {{color:{ink};font:600 12pt 'Segoe UI';"
            "border:1px solid transparent;padding:1px;}"
            "QLineEdit#numberSample:focus,QComboBox:focus {border:1px solid #18ac9d;}"
            f"#numberStatus[invalid=true] {{color:{alert};}}"
            f"#fixedNumbers {{color:{text};background:{warning};"
            "border-left:3px solid #d98b16;padding:6px 9px;}"
        )
        self.outer = QVBoxLayout(self)
        self.header = QWidget()
        title = QHBoxLayout(self.header)
        title.setContentsMargins(0, 0, 0, 0)
        title.addWidget(caption(self.windowTitle(), "dialogHeading"), 1)
        title.addWidget(caption(f"Page {index + 1:,} of {count:,}", "subtitle"))
        self.outer.addWidget(self.header)

        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        content = QWidget()
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(1, 1, 1, 1)
        self.scroll.setWidget(content)
        self.outer.addWidget(self.scroll, 1)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(12)
        self.body.addLayout(self.grid)
        interval = f"Enter a page from 1 to {count:,}. Both endpoints are included."
        fields = self._controls(interval)
        self.fields = []
        for name, control, help_text in fields:
            item = QWidget(content)
            layout = QVBoxLayout(item)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(3)
            title = caption(name)
            title.setBuddy(control)
            control.setAccessibleName(name.replace("&", ""))
            control.setAccessibleDescription(help_text)
            control.setToolTip(help_text)
            if isinstance(control, QLineEdit):
                if control in self.numeric_fields:
                    control.setInputMethodHints(Qt.InputMethodHint.ImhDigitsOnly)
                control.textChanged.connect(self.refresh)
            elif isinstance(control, QComboBox):
                control.currentIndexChanged.connect(self.refresh)
            layout.addWidget(title)
            layout.addWidget(control)
            control.ensurePolished()
            control.setMinimumHeight(control.sizeHint().height())
            self.fields.append(item)

        self._preview()
        self.warning = caption(
            self.instructions,
            "fixedNumbers",
        )
        self.warning.setWordWrap(True)
        self.outer.addWidget(self.warning)

        footer = QHBoxLayout()
        self.status = caption("", "numberStatus")
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.cancel = button("Cancel", "tool")
        self.go = button(self.action, "primary")
        self.cancel.clicked.connect(self.reject)
        self.go.clicked.connect(self.accept)
        self.go.setDefault(True)
        footer.addWidget(self.status, 1)
        footer.addWidget(self.cancel)
        footer.addWidget(self.go)
        self.outer.addLayout(footer)
        self._layout_mode = None
        area = window.screen().availableGeometry()
        self.resize(min(672, area.width() - 32), min(self.preferred_height, area.height() - 56))
        self._layout()
        self.refresh()
        self.initial_field.setFocus()
        if isinstance(self.initial_field, QLineEdit):
            self.initial_field.selectAll()

    def _layout(self):
        narrow, short = self.width() < 512, self.height() < 368
        if (narrow, short) == self._layout_mode:
            return
        self._layout_mode = narrow, short
        self.header.setVisible(not short)
        pad, gap = (10, 5) if short or narrow else (18, 10)
        self.outer.setContentsMargins(pad, pad - 3, pad, pad - 3)
        self.outer.setSpacing(gap)
        self.body.setSpacing(gap)
        self.grid.setVerticalSpacing(gap)
        for i, widget in enumerate(self.fields):
            row, column, span = self._cell(i, narrow)
            self.grid.removeWidget(widget)
            self.grid.addWidget(widget, row, column, 1, span)
        for i in range(12):
            self.grid.setColumnStretch(i, 1)
        self._layout_preview(narrow, gap)

    def resizeEvent(self, event):
        self._layout()
        super().resizeEvent(event)

    def _show_status(self):
        self.status.setText(self.message)

    def settings(self):
        options = dict(
            first=_number(self.first) - 1,
            last=_number(self.last),
            **self._content(),
        )
        validate(dict(kind="number_pages", page=self.index, **options), self.count)
        return options

    def refresh(self):
        try:
            options = self.settings()
        except ValueError as problem:
            options = None
            message = str(problem)
        else:
            count = options["last"] - options["first"]
            message = f"{count:,} {'page' if count == 1 else 'pages'} selected"
        self._update_preview(options)
        self.message = message
        self._show_status()
        self.status.setProperty("invalid", options is None)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.go.setEnabled(options is not None)
        self.go.setAccessibleDescription(
            message + ". Undo as one change. Use Save copy to keep it."
            if options is not None
            else message
        )

    def accept(self):
        self.selection = None
        try:
            self.selection = self.settings()
        except ValueError:
            self.refresh()
            return
        super().accept()


class _FixedLabels(_RangeDialog):
    """First and last examples for fixed top or bottom labels."""

    def _preview(self):
        self.position.blockSignals(True)
        for value in POSITIONS:
            self.position.addItem(value.replace("-", " ").capitalize(), value)
        self.position.setCurrentIndex(self.position.findData(self.initial_position))
        self.position.blockSignals(False)
        preview = QFrame()
        preview.setObjectName("numberPreview")
        self.body.addWidget(preview)
        self.body.addStretch()
        self.samples = QGridLayout(preview)
        self.samples.setHorizontalSpacing(12)
        self.samples.setVerticalSpacing(2)
        self.diagram = _Placement()
        self.diagram.setAccessibleName(self.diagram_name)
        self.first_title, self.last_title = caption(""), caption("")
        self.first_label, self.last_label = _example("First label"), _example("Last label")
        self.metrics = caption("", "subtitle")
        self.metrics.setWordWrap(True)
        for field in (self.first_label, self.last_label):
            field.setAccessibleDescription("Exact label. Use Home and End to review long labels.")
        self.first_label.installEventFilter(self)
        self.last_label.installEventFilter(self)

    def _layout_preview(self, narrow, gap):
        self.samples.setContentsMargins(10, gap, 12, gap)
        while self.samples.count():
            self.samples.takeAt(0)
        self.samples.setColumnStretch(1, 1)
        self.samples.setColumnStretch(2, 0 if narrow else 1)
        self.samples.addWidget(self.diagram, 0, 0, 5 if narrow else 3, 1)
        self.samples.addWidget(self.first_title, 0, 1)
        self.samples.addWidget(self.first_label, 1, 1)
        self.samples.addWidget(self.last_title, 2 if narrow else 0, 1 if narrow else 2)
        self.samples.addWidget(self.last_label, 3 if narrow else 1, 1 if narrow else 2)
        self.samples.addWidget(self.metrics, 4 if narrow else 2, 1, 1, 1 if narrow else 2)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self._show_status()
        return super().eventFilter(watched, event)

    def _show_status(self):
        message = self.message
        if any(
            field.text() and field.fontMetrics().horizontalAdvance(field.text()) > field.width() - 8
            for field in (self.first_label, self.last_label)
        ):
            message += ". Tab to a label and use Home or End."
        self.status.setText(message)

    def _update_preview(self, options):
        position = self.position.currentData() or ""
        self.diagram.place(position)
        self.metrics.setText(
            f"Black 11 pt Helvetica   ·   24 pt sides   ·   Baseline 32 pt from {position.split('-')[0]}"
        )
        for key, title, field in (
            ("first", self.first_title, self.first_label),
            ("last", self.last_title, self.last_label),
        ):
            text = ""
            heading = key.capitalize()
            if options is not None:
                index = options[key] - (key == "last")
                heading += f"   ·   Page {index + 1:,}"
                text = label(
                    dict(kind="number_pages", page=self.index, **options), index, self.count
                )
            title.setText(heading)
            field.setText(text)
            field.setCursorPosition(self._cursor(text, options) if options else 0)
            field.setToolTip("<pre>" + escape(text) + "</pre>" if text else "")


class NumberPages(_FixedLabels):
    title = "Page numbers"
    action = "Add numbers"
    diagram_name = "Number position diagram"
    initial_position = "bottom-center"
    preferred_height = 382
    instructions = "Use a clear white margin. Numbers stay fixed. Finish content edits and page ordering first."

    def _controls(self, interval):
        self.first, self.last = QLineEdit("1"), QLineEdit(str(self.count))
        self.start, self.digits = QLineEdit("1"), QLineEdit("1")
        self.prefix, self.suffix = QLineEdit(), QLineEdit()
        self.position = QComboBox()
        self.numeric_fields = self.first, self.last, self.start, self.digits
        self.initial_field = self.first
        for field in (self.prefix, self.suffix):
            field.setPlaceholderText("Optional")
        optional = "Optional. Up to 24 printable ASCII characters, including spaces."
        return (
            ("&First page", self.first, interval),
            ("&Last page", self.last, interval),
            (
                "&Start at",
                self.start,
                "Number to print on the first selected page. Zero is allowed.",
            ),
            ("Minimum &digits", self.digits, "Use 1 to 9. Shorter numbers gain leading zeros."),
            ("&Prefix", self.prefix, optional),
            ("S&uffix", self.suffix, optional),
            ("P&osition", self.position, "Use the displayed top or bottom of each page."),
        )

    def _cell(self, i, narrow):
        if narrow:
            row, column, span = i // 2, (i % 2) * 6, 12 if i == 6 else 6
        elif i < 4:
            row, column, span = 0, i * 3, 3
        else:
            row, column, span = 1, (i - 4) * 4, 4
        return row, column, span

    def _content(self):
        return dict(
            start=_number(self.start),
            digits=_number(self.digits),
            prefix=self.prefix.text(),
            suffix=self.suffix.text(),
            position=self.position.currentData(),
        )

    def _cursor(self, text, options):
        # Keep the sequence visible even behind a long repeated prefix.
        return len(text) - len(options["suffix"])


def _target(window):
    if (
        not isValid(window)
        or not window.isVisible()
        or not window.path
        or not window.editor
        or not window.ready
        or window.busy
        or window.print_job
        or window.bridge.dead
        or window.bridge.stopping
        or window.state.get("reason")
        or not window.state.get("can_copy")
        or not window.navigation.active()
        or (window.workspace and window.workspace.current() is not window)
        or QApplication.activeModalWidget()
        or QApplication.activePopupWidget()
    ):
        return None
    return (
        window.bridge,
        window.path,
        window.open_generation,
        window.model.epoch,
        window.state["revision"],
        window.state["count"],
        window.index,
    )


def start(window):
    _choose(window, NumberPages)


def _choose(window, dialog_type):
    identity = _target(window)
    if identity is None:
        return
    dialog = dialog_type(window, window.state["count"], window.index)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not isValid(dialog):
            return
        if _target(window) != identity or window.bridge is not identity[0]:
            if isValid(window):
                window.notify("The document changed. Choose the pages again.")
            return
        if dialog.selection is not None:
            window.edit("number_pages", **dialog.selection)
    finally:
        if isValid(dialog):
            dialog.deleteLater()
