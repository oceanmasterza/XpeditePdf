"""Measure one rendered sheet and optionally mark a reviewed distance."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.measurement import MAX_POINTS, METRES, calibration, drawing_scale, measure

from .theme import FocusDialog


class Sheet(QWidget):
    def __init__(self, dialog, data):
        super().__init__()
        self.dialog = dialog
        self.image = data["image"]
        self.extent = data["size"]
        self.pointer = QPointF(0.5, 0.5)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("Drawing measurement points")
        self.setAccessibleDescription(
            "Move with arrows, Shift for larger steps. Space adds a point. Backspace removes the last point."
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            self.pointer = QPointF(pos.x() / self.width(), pos.y() / self.height())
            self.place()
        else:
            super().mousePressEvent(event)

    def place(self):
        self.dialog.add((self.pointer.x() * self.extent[0], self.pointer.y() * self.extent[1]))
        self.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.dialog.scroll.ensureVisible(
            round(self.pointer.x() * self.width()), round(self.pointer.y() * self.height())
        )
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def keyPressEvent(self, event):
        key = event.key()
        arrows = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }
        if event.modifiers() not in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.ShiftModifier,
        ):
            return super().keyPressEvent(event)
        if key in arrows:
            dx, dy = arrows[key]
            step = 10 if event.modifiers() == Qt.KeyboardModifier.ShiftModifier else 1
            x = min(1, max(0, self.pointer.x() + step * dx / self.width()))
            y = min(1, max(0, self.pointer.y() + step * dy / self.height()))
            self.pointer = QPointF(x, y)
            self.dialog.scroll.ensureVisible(round(x * self.width()), round(y * self.height()))
            self.update()
        elif key == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self.place()
        elif key == Qt.Key.Key_Backspace:
            self.dialog.remove()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(self.rect(), self.image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        sx, sy = self.width() / self.extent[0], self.height() / self.extent[1]
        if artwork := self.dialog.artwork:
            painter.scale(sx, sy)
            pen = QPen(QColor(artwork["colour"]))
            pen.setWidthF(artwork["width"])
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            for stroke in artwork["strokes"]:
                painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in stroke]))
            painter.end()
            return
        for points, colour in ((self.dialog.reference, "#b14a00"), (self.dialog.points, "#006fc4")):
            polygon = QPolygonF([QPointF(x * sx, y * sy) for x, y in points])
            for ink, width in (("#ffffff", 5), (colour, 2)):
                painter.setPen(QPen(QColor(ink), width))
                if len(points) >= 3:
                    painter.drawPolygon(polygon)
                elif len(points) == 2:
                    painter.drawPolyline(polygon)
                for point in polygon:
                    painter.drawEllipse(point, 4, 4)
        if self.hasFocus():
            pos = QPointF(self.pointer.x() * self.width(), self.pointer.y() * self.height())
            for colour, thickness in (("#ffffff", 3), ("#111111", 1)):
                painter.setPen(QPen(QColor(colour), thickness))
                for delta in (QPointF(10, 0), QPointF(0, 10)):
                    painter.drawLine(pos - delta, pos + delta)
        painter.end()


class Measurements(FocusDialog):
    def __init__(self, window):
        super().__init__(window)
        from .mark_page import target

        self.identity = target(window)
        self.artwork = None
        self.pending = False
        self.focus_point = None
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"Measure drawing · Page {window.index + 1}")
        self.resize(850, 620)
        self.points = []
        self.reference = []
        self.scale = None
        self.magnification = 1.0
        layout = QVBoxLayout(self)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.method = QComboBox()
        self.method.setAccessibleName("Calibration method")
        self.method.addItems(["Known length", "Drawing ratio"])
        row.addWidget(self.method)
        self.paper = QDoubleSpinBox()
        self.paper.setAccessibleName("Drawing length")
        self.paper.setDecimals(4)
        self.paper.setRange(0.0001, 10000)
        self.paper.setValue(1)
        self.to = QLabel("to")
        row.addWidget(self.paper)
        row.addWidget(self.to)
        self.length = QDoubleSpinBox()
        self.length.setAccessibleName("Known length")
        self.length.setDecimals(4)
        self.length.setRange(0, 100000000)
        row.addWidget(self.length)
        self.units = QComboBox()
        self.units.setAccessibleName("Reference unit")
        self.units.addItems(list(METRES))
        self.units.setCurrentText("m")
        row.addWidget(self.units)

        def button(title, slot):
            control = QPushButton(title)
            control.setAutoDefault(False)
            control.clicked.connect(slot)
            row.addWidget(control)
            return control

        self.apply = button("Calibrate", self.calibrate)
        self.reset_button = button("Reset scale", self.reset)
        row.addStretch()
        button("Zoom out", lambda: self.zoom(0.8))
        button("Fit", lambda: self.zoom(0))
        button("Zoom in", lambda: self.zoom(1.25))
        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sheet = Sheet(self, window.canvas.data)
        self.scroll.setWidget(self.sheet)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(
            QLabel(
                "On the drawing, use arrows to move, Shift for larger steps, Space to mark and Backspace to undo."
            )
        )
        row = QHBoxLayout()
        layout.addLayout(row)
        self.undo = button("Undo point", self.remove)
        self.clear = button("Clear points", lambda: self.remove(all_points=True))
        row.addStretch()
        row.addWidget(QLabel("Results in"))
        self.output = QComboBox()
        self.output.setAccessibleName("Result unit")
        self.output.addItems(list(METRES))
        row.addWidget(self.output)
        self.result = QLabel()
        self.result.setTextFormat(Qt.TextFormat.PlainText)
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.result)
        warning = QLabel(
            "Estimate only. Use one uniform scale. Check a second known length before relying on results."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.preview = QCheckBox("Preview dimension")
        row.addWidget(self.preview)
        self.flip = QCheckBox("Flip label")
        row.addWidget(self.flip)
        self.go = button("Add dimension", self.submit)
        self.go.setToolTip("Add one static Ink annotation. Choose Save copy to keep it.")
        row.addStretch()
        row.addWidget(close)
        self.preview.toggled.connect(self.refresh)
        self.flip.toggled.connect(self.refresh)
        self.output.currentIndexChanged.connect(self.refresh)
        self.length.valueChanged.connect(self.refresh)
        self.method.currentIndexChanged.connect(self.change_method)
        self.refresh()

    def submit(self):
        from .mark_page import target

        win = self.parentWidget()
        if self.pending or not self.artwork:
            return
        if self.identity is None or target(win, self) != self.identity:
            self.identity = None
            self.result.setText("Page changed. Close and measure the current page again.")
            self.go.setEnabled(False)
            return
        self.pending = True
        self.focus_point = tuple((a + b) / 2 for a, b in zip(*self.points, strict=True))
        self.frozen = (self.reset_button, self.go, self.output, self.preview, self.flip)
        for control in self.frozen:
            control.setEnabled(False)
        self.result.setText("Adding dimension… Press Escape or Close to cancel.")
        win.edit("freehand", draft=self, **self.artwork)

    def reject(self):
        if self.pending:
            self.parentWidget().cancel_job()
            self.result.setText("Cancelling…")
        else:
            super().reject()

    def applied(self):
        self.pending = False
        self.accept()

    def failed(self, message, fatal):
        self.pending = False
        for control in self.frozen:
            control.setEnabled(True)
        self.refresh()
        if fatal:
            self.identity = None
            self.go.setEnabled(False)
        self.result.setText(message)

    def change_method(self):
        self.length.setValue(0)
        self.paper.setValue(1)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.zoom(0)

    def zoom(self, factor):
        w, h = self.sheet.extent
        viewport = self.scroll.viewport()
        fit = min((viewport.width() - 4) / w, (viewport.height() - 4) / h)
        scale = self.magnification * factor if factor else fit
        scale = min(24000 / max(w, h), max(fit, scale))
        self.magnification = scale
        self.sheet.setFixedSize(max(1, round(w * scale)), max(1, round(h * scale)))

    def add(self, point):
        if self.pending or self.preview.isChecked():
            return
        if not self.scale and self.method.currentIndex():
            self.result.setText("Enter the drawing ratio and choose Calibrate first.")
            return
        if len(self.points) >= (MAX_POINTS if self.scale else 2):
            self.hint.setText(
                "Point limit reached. Undo or clear points before continuing."
                if self.scale
                else "Enter the known length and choose Calibrate, or undo an endpoint."
            )
            return
        if point in self.points:
            self.result.setText("Choose a different point. The outline closes automatically.")
            return
        self.points.append(point)
        self.refresh()

    def remove(self, checked=False, *, all_points=False):
        if self.pending or self.preview.isChecked():
            return
        if all_points:
            self.points.clear()
        elif self.points:
            self.points.pop()
        self.refresh()

    def reset(self):
        self.preview.setChecked(False)
        self.flip.setChecked(False)
        self.scale = None
        self.reference = []
        self.points = []
        self.length.setValue(0)
        self.paper.setValue(1)
        self.refresh()

    def calibrate(self):
        ratio = self.method.currentIndex() == 1
        if ratio:
            self.scale = drawing_scale(self.paper.value(), self.length.value())
        else:
            self.scale = calibration(*self.points, self.length.value(), self.units.currentText())
        self.reference, self.points = self.points, []
        self.output.setCurrentText("m" if ratio else self.units.currentText())
        self.refresh()

    def refresh(self):
        if self.pending:
            return
        count = len(self.points)
        ready = self.scale is not None
        self.artwork = None
        self.preview.setEnabled(ready and count == 2)
        reviewing = self.preview.isChecked()
        self.flip.setEnabled(reviewing)
        self.go.setEnabled(False)
        ratio = self.method.currentIndex() == 1
        self.method.setEnabled(not ready and not count)
        self.paper.setVisible(ratio)
        self.paper.setEnabled(not ready)
        self.to.setVisible(ratio)
        self.units.setVisible(not ratio)
        self.length.setAccessibleName("Actual length" if ratio else "Known length")
        self.length.setEnabled(not ready)
        self.units.setEnabled(not ready)
        self.apply.setEnabled(not ready and (ratio or count == 2) and self.length.value() > 0)
        self.output.setEnabled(ready)
        self.clear.setEnabled(bool(count) and not reviewing)
        self.undo.setEnabled(bool(count) and not reviewing)
        self.sheet.update()
        if not ready:
            if ratio:
                self.hint.setText(
                    "Enter drawing length to actual length in the same units. For a 1:50 plan, enter 1 and 50."
                )
                self.result.setText(
                    "Use the original PDF page size. Resized or scanned plans may need a known segment."
                )
                return
            self.hint.setText(
                "Click both ends of a known segment, enter its length and choose Calibrate."
            )
            self.result.setText(f"Reference points   {count} of 2")
            return
        prefix = (
            "Check the ratio against a known dimension."
            if ratio
            else "The orange line sets the scale."
        )
        self.hint.setText(
            prefix
            + " Click twice for distance or trace a boundary for area. The outline closes automatically."
        )
        if count < 2:
            self.result.setText(
                "Choose a starting point." if not count else "Choose the next point."
            )
            return
        unit = self.output.currentText()
        try:
            length, area = measure(self.points, self.scale, unit)
            if reviewing:
                from core.dimension import dimension

                self.hint.setText(
                    "Review the blue label and line. Add dimension creates a static Ink mark. Use Save copy to keep it."
                )
                self.artwork = dimension(
                    self.points, self.scale, unit, self.sheet.extent, self.flip.isChecked()
                )
                self.go.setEnabled(self.identity is not None)
        except ValueError as exc:
            self.result.setText(str(exc))
            return
        self.result.setText(
            f"Distance   {length:.6g} {unit}"
            if area is None
            else f"Perimeter   {length:.6g} {unit}     Area   {area:.6g} {unit}²     {count} points"
        )


def start(window):
    from .mark_page import target

    if target(window) is None:
        window.notify(
            "Wait for an unrestricted page to finish loading, then try Measure drawing again."
        )
        return
    dialog = Measurements(window)
    dialog.open()
    return dialog
