"""One RGB strip, two clipped views and one shared camera in source pixels."""

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QRegion
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .theme import icon

_MAX = 8.0
_PAD = 8
_HELP = "Wheel or + and − to zoom. Drag or use arrows to move. 0 fits both pages. 1 shows actual pixels."


class _Button(QPushButton):
    def keyPressEvent(self, event):
        # Enter on a zoom control must not trigger the dialog's default jump.
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)


class PairView(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        self.canvas = _Canvas(self)
        layout.addWidget(self.canvas, 1)
        self.setFocusProxy(self.canvas)
        tools = QHBoxLayout()
        tools.setSpacing(3)
        layout.addLayout(tools)

        def control(title, name, tip, glyph=None):
            button = _Button(title)
            button.setAccessibleName(name)
            button.setToolTip(tip)
            button.setObjectName("languageChoice")
            button.setStyleSheet("QPushButton {padding:3px 6px;}")
            button.setAutoDefault(False)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            tools.addWidget(button)
            if glyph:
                button.ensurePolished()
                button.setIcon(icon(glyph, button.palette().buttonText().color().name(), 16))
            return button

        self.fit = control("Fit", "Fit both pages", "Fit both pages   0")
        self.minus = control("", "Zoom out", "Zoom out   −", "minus")
        self.percent = QLabel()
        self.percent.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.percent.setToolTip("Scale of the comparison pixels")
        self.percent.ensurePolished()
        self.percent.setFixedWidth(self.percent.fontMetrics().horizontalAdvance("800%") + 8)
        tools.addWidget(self.percent)
        self.plus = control("", "Zoom in", "Zoom in   +", "plus")
        self.actual = control("1:1", "Actual pixels", "One screen pixel per preview pixel   1")
        self.hint = QLabel()
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setObjectName("subtitle")
        self.hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        tools.addWidget(self.hint, 1)
        self.outlines = control("Outline", "Outline changes", "Show or hide outlines on both pages")
        self.outlines.setCheckable(True)
        self.outlines.setChecked(True)
        self.outlines.toggled.connect(self.canvas.update)
        self.next = control("", "Next change", "Next change   N", "chevron-right")
        for button in (self.outlines, self.next):
            # Reserve the compact controls even on rows without changes. The longer
            # labels would otherwise prevent Windows resizing below their width.
            button.ensurePolished()
            button.setMinimumWidth(button.minimumSizeHint().width())
            policy = button.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            button.setSizePolicy(policy)
        self.next.clicked.connect(self.canvas.next_change)
        self.fit.clicked.connect(lambda: self.canvas.zoom(None))
        self.actual.clicked.connect(self.canvas.actual)
        self.minus.clicked.connect(lambda: self.canvas.step(-1))
        self.plus.clicked.connect(lambda: self.canvas.step(1))
        self.clear("")

    def clear(self, message):
        self.canvas.load(QImage(), (), (), message)

    def show_pair(self, image, data):
        """Keep the validated strip implicitly shared. Never paint onto it."""
        sizes = (tuple(data["left"]), tuple(data["right"]))
        self.canvas.load(QImage(image), sizes, tuple(map(tuple, data["boxes"])), "")


class _Canvas(QWidget):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.setMinimumSize(180, 60)
        self.setObjectName("scanPreview")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAccessibleName("Paired page previews")
        self.setToolTip(_HELP)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def load(self, image, sizes, boxes, message):
        self.image, self.sizes, self.boxes, self.message = image, sizes, boxes, message
        self.level = self.drag = None
        self.region = -1
        self.pan = QPointF()
        for button in (self.view.outlines, self.view.next):
            button.setEnabled(bool(boxes))
            button.setVisible(bool(boxes))
        self.sync()

    def panels(self):
        width = self.width() // 2 - 3
        return (
            QRectF(0, 0, width, self.height()),
            QRectF(self.width() - width, 0, width, self.height()),
        )

    def sync(self):
        bar = self.view
        valid = not self.image.isNull()
        hint = ""
        if valid:
            panel = self.panels()[0]
            self.cell = QPointF(self.image.width() // 2, self.image.height())
            w, h = panel.width() - 2 * _PAD, panel.height() - 2 * _PAD
            self.fit = min(
                1.0, self.devicePixelRatioF() * min(w / self.cell.x(), h / self.cell.y())
            )
            self.ratio = max(self.fit, self.level or self.fit)
            self.scale = self.ratio / self.devicePixelRatioF()
            self.limit = (
                QPointF(
                    max(0, self.cell.x() * self.scale - w), max(0, self.cell.y() * self.scale - h)
                )
                / 2
            )
            self.move_by(QPointF())
            descriptions = []
            for name, (width, height) in zip(("Working PDF", "File on disk"), self.sizes):
                dimensions = f"{width} by {height} pixels" if width else "no page"
                descriptions.append(f"{name}, {dimensions}.")
            hint = "Wheel to zoom   ·   Drag to pan"
            if count := len(self.boxes):
                index = (self.region + 1) % count
                tip = f"Next change   N   ·   Show region {index + 1} of {count} on this page"
                bar.next.setAccessibleDescription(tip)
                bar.next.setToolTip(tip)
                if self.region >= 0:
                    hint = f"Change {self.region + 1} of {count}"
                    descriptions.append(hint + ".")
                descriptions.append("Press N to inspect the next change.")
            self.setAccessibleDescription(" ".join(descriptions) + " " + _HELP)
        else:
            self.setAccessibleDescription(self.message)
        bar.outlines.setText("Outline changes" if self.width() >= 480 else "Outline")
        bar.next.setText("Next change" if self.width() >= 480 else "")
        bar.hint.setText(hint if self.width() >= 640 else "")
        bar.percent.setText(f"{self.ratio:.0%}" if valid else "—")
        bar.minus.setEnabled(valid and self.ratio > self.fit)
        bar.plus.setEnabled(valid and self.ratio < _MAX)
        bar.fit.setEnabled(valid)
        bar.actual.setEnabled(valid)
        self.cursor_shape()
        self.update()

    def cursor_shape(self):
        if self.image.isNull() or self.limit.isNull():
            self.unsetCursor()
        else:
            self.setCursor(
                Qt.CursorShape.ClosedHandCursor
                if self.drag is not None
                else Qt.CursorShape.OpenHandCursor
            )

    def resizeEvent(self, event):
        self.sync()

    def event(self, event):
        if event.type() == QEvent.Type.DevicePixelRatioChange:
            self.sync()
        return super().event(event)

    def move_by(self, delta):
        desired = self.pan + delta
        x, y = self.limit.toTuple()
        self.pan = QPointF(max(-x, min(x, desired.x())), max(-y, min(y, desired.y())))
        self.update()

    def zoom(self, level, cursor=None):
        if self.image.isNull():
            return
        self.drag = None
        self.level = level
        if level is None:
            self.pan = QPointF()
            self.region = -1
        else:
            # Hold the source point below the cursor, or the common centre.
            anchor = QPointF()
            if cursor is not None:
                for panel in self.panels():
                    if panel.contains(cursor):
                        anchor = cursor - panel.center()
            self.pan = anchor + (self.pan - anchor) * (level / self.ratio)
        self.sync()

    def actual(self):
        if self.boxes and self.region == -1 and self.level is None:
            self.next_change()
        else:
            self.zoom(1)

    def next_change(self):
        if not self.boxes:
            return
        self.region = (self.region + 1) % len(self.boxes)
        x0, y0, x1, y1 = self.boxes[self.region]
        self.drag = None
        self.level = max(1, self.ratio)
        self.pan = (self.cell - QPointF(x0 + x1, y0 + y1)) * (
            self.level / (2 * self.devicePixelRatioF())
        )
        self.sync()

    def step(self, direction, cursor=None):
        if not self.image.isNull():
            level = min(_MAX, self.ratio * (1.5 if direction > 0 else 1 / 1.5))
            self.zoom(level if level > self.fit else None, cursor)

    def wheelEvent(self, event):
        if event.angleDelta().y():
            self.step(event.angleDelta().y(), event.position())
        elif not self.image.isNull():
            self.move_by(QPointF(event.pixelDelta()))
        event.accept()

    def mousePressEvent(self, event):
        if not self.image.isNull() and event.button() == Qt.MouseButton.LeftButton:
            self.drag = event.position()
            self.cursor_shape()

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            self.move_by(event.position() - self.drag)
            self.drag = event.position()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag = None
            self.cursor_shape()

    def keyPressEvent(self, event):
        key = event.key()
        moves = {
            Qt.Key.Key_Left: (40, 0),
            Qt.Key.Key_Right: (-40, 0),
            Qt.Key.Key_Up: (0, 40),
            Qt.Key.Key_Down: (0, -40),
        }
        if key in moves and not self.image.isNull():
            self.move_by(QPointF(*moves[key]))
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
            self.step(-1 if key == Qt.Key.Key_Minus else 1)
        elif key == Qt.Key.Key_0:
            self.zoom(None)
        elif key == Qt.Key.Key_1:
            self.actual()
        elif key == Qt.Key.Key_N:
            self.next_change()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            ink = self.palette().windowText().color()
            painter.setPen(ink)
            if self.image.isNull():
                painter.drawText(
                    self.rect(),
                    Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                    self.message,
                )
            else:
                for side, panel in enumerate(self.panels()):
                    painter.save()
                    painter.setClipRect(panel)
                    self.paint_page(painter, side, panel)
                    painter.restore()
                ink.setAlpha(80)
                painter.fillRect(self.width() // 2, 0, 1, self.height(), ink)
            if self.hasFocus():
                painter.setPen(QPen(QColor("#18ac9d"), 2))
                painter.drawRect(self.rect().adjusted(1, 1, -1, -1))

    def paint_page(self, painter, side, panel):
        w, h = self.sizes[side]
        if not w:
            painter.drawText(panel, Qt.AlignmentFlag.AlignCenter, "No page")
            return
        origin = panel.center() + self.pan - self.cell * (self.scale / 2)
        dpr = self.devicePixelRatioF()
        # Stabilise exact half-pixel ties at fractional Windows display scales.
        x, y = (round(round(n * dpr, 6)) / dpr for n in origin.toTuple())
        target = QRectF(x, y, w * self.scale, h * self.scale)
        source = QRectF(self.cell.x() * side, 0, w, h)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.ratio < 1)
        painter.drawImage(target, self.image, source)
        if not self.boxes or not self.view.outlines.isChecked():
            return
        # Clip both strokes away from *all* changed regions. Otherwise an
        # outline on a nearby change can hide the very pixel being compared.
        area = QRegion(panel.toAlignedRect())
        outlines = []
        for x0, y0, x1, y1 in self.boxes:
            rect = QRectF(
                x + x0 * self.scale,
                y + y0 * self.scale,
                (x1 - x0) * self.scale,
                (y1 - y0) * self.scale,
            )
            if rect.adjusted(-5, -5, 5, 5).intersects(panel):
                area -= QRegion(rect.toAlignedRect())
                outlines.append(rect.adjusted(-3, -3, 3, 3))
        if outlines and not area.isEmpty():
            painter.setClipRegion(area, Qt.ClipOperation.IntersectClip)
            painter.setPen(QPen(Qt.GlobalColor.white, 4))
            painter.drawRects(outlines)
            painter.setPen(QPen(QColor("#c43719"), 2))
            painter.drawRects(outlines)
