"""Review an angle before straightening one scan. No OCR runtime in the GUI."""

import re
from math import hypot

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.scan_geometry import geometry

from .recognition import heading, hint
from .scan_orientation import current, target
from .theme import button


class Angle(QLineEdit):
    """Keep all entered digits until validated. Never apply a previous valid prefix."""

    def read(self):
        entry = self.text().strip().replace("−", "-").replace(",", ".")
        if not re.fullmatch(r"[+-]?(?:[0-5](?:\.[0-9]{1,2})?|\.[0-9]{1,2})", entry):
            return None
        amount = round(float(entry) * 100)
        return amount if abs(amount) <= 500 else None

    def step(self, delta):
        value = self.read()
        if value is not None:
            self.setText(f"{max(-500, min(500, value + delta)) / 100:.2f}")

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.step(5 if event.key() == Qt.Key.Key_Up else -5)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # Enter in a field should neither approve nor dismiss the preview.
            if self.read() is not None:
                self.focusNextChild()
        else:
            super().keyPressEvent(event)


class Panels(QWidget):
    """Two views of the same grayscale bitmap. Zoom and pan always stay in sync."""

    def __init__(self, data):
        super().__init__()
        self.image, self.paper = data["image"], data["paper"]
        self.angle, self.scale = 0, 1.0
        self.zoom = 1
        self.guides = True
        self.anchor = None
        self.offset = QPointF()
        self.setObjectName("scanPreview")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumSize(260, 86)
        self.setAccessibleName("Current scan on the left and proposed placement on the right")
        self.setAccessibleDescription("Zoom in, then drag or use the arrow keys to pan both views.")
        self.setToolTip(self.accessibleDescription())

    def sizeHint(self):
        return QSize(800, 360)

    def frame(self):
        w, h = self.paper
        factor = self.zoom * min(((self.width() - 8) / 2 - 20) / w, (self.height() - 20) / h)
        return QRectF(-w * factor / 2, -h * factor / 2, w * factor, h * factor)

    def pan(self, delta):
        frame = self.frame()
        x = max(0.0, (frame.width() - (self.width() - 8) / 2 + 20) / 2)
        y = max(0.0, (frame.height() - self.height() + 20) / 2)
        new = self.offset + delta
        self.offset = QPointF(max(-x, min(x, new.x())), max(-y, min(y, new.y())))
        self.update()

    def resizeEvent(self, event):
        self.pan(QPointF())

    def magnify(self, index):
        self.offset *= 2**index / self.zoom
        self.zoom = 2**index
        self.anchor = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if index else Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor if index else Qt.CursorShape.ArrowCursor)
        self.pan(QPointF())

    def keyPressEvent(self, event):
        delta = {
            Qt.Key.Key_Left: (48, 0),
            Qt.Key.Key_Right: (-48, 0),
            Qt.Key.Key_Up: (0, 48),
            Qt.Key.Key_Down: (0, -48),
        }.get(event.key())
        if self.zoom > 1 and delta:
            self.pan(QPointF(*delta))
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if self.zoom > 1 and event.button() == Qt.MouseButton.LeftButton:
            self.anchor = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.anchor is not None:
            self.pan(event.position() - self.anchor)
            self.anchor = event.position()

    def mouseReleaseEvent(self, event):
        if self.anchor is not None:
            self.anchor = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            width = (self.width() - 8) / 2
            frame = self.frame()
            for side in range(2):
                pane = QRectF(side * (width + 8), 0, width, self.height())
                origin = pane.center() + self.offset
                sheet = frame.translated(origin)
                visible = pane.intersected(sheet)
                painter.save()
                painter.setClipRect(visible)
                painter.fillRect(visible, Qt.GlobalColor.white)
                painter.save()
                painter.translate(origin)
                if side:
                    painter.rotate(self.angle / 100)
                    painter.scale(self.scale, self.scale)
                painter.drawImage(frame, self.image)
                painter.restore()
                if self.guides:
                    painter.setPen(QPen(QColor(0, 126, 144, 100), 1))
                    for y in range(self.height() // 2 % 32, self.height(), 32):
                        painter.drawLine(QPointF(pane.left(), y), QPointF(pane.right(), y))
                painter.restore()
                painter.save()
                painter.setClipRect(pane)
                painter.setPen(self.palette().mid().color())
                painter.drawRect(sheet)
                painter.restore()
            if self.hasFocus():
                painter.setPen(QPen(QColor("#18ac9d"), 2))
                painter.drawRect(self.rect().adjusted(1, 1, -1, -1))


class Review(QDialog):
    def __init__(self, window, data, index):
        super().__init__(window)
        self.setWindowTitle(f"Straighten scan · Page {index + 1:,}")
        self.setStyleSheet("""
            QComboBox:focus {border:1px solid #18ac9d;}
            QPushButton#primary:focus {border:2px solid #18ac9d;}
        """)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        available = self.screen().availableGeometry().size()
        narrow = available.width() < 570
        if narrow or available.height() < 480:
            layout.setContentsMargins(9, 7, 9, 7)
            layout.setSpacing(4)
        else:
            layout.setContentsMargins(20, 16, 20, 16)
            layout.setSpacing(10)
        suggestion = data["clockwise"]
        title = "Check the angle manually" if suggestion is None else "The text appears level"
        if suggestion:
            way = "clockwise" if suggestion > 0 else "counterclockwise"
            title = f"Suggested turn of {abs(suggestion) / 100:.2f}° {way}"
        headline = heading(title)
        headline.setWordWrap(True)
        layout.addWidget(headline)
        layout.addWidget(
            hint(
                data["reason"]
                if suggestion is None
                else "Check the text against the guides, especially on ruled forms. Run OCR afterwards."
            )
        )
        tools = QHBoxLayout()
        layout.addLayout(tools)
        self.angle = Angle(f"{(suggestion or 0) / 100:.2f}")
        self.angle.setFixedWidth(76)
        self.angle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.approved = None
        self.angle.setAccessibleName("Angle in degrees, positive clockwise")
        self.angle.setToolTip("Enter −5.00° to 5.00°. Positive angles turn clockwise.")
        label = QLabel("&Angle (°)")
        label.setBuddy(self.angle)
        tools.addWidget(label)
        self.left = button("minus", "", lambda: self.angle.step(-5), "Turn 0.05° counterclockwise")
        self.right = button("plus", "", lambda: self.angle.step(5), "Turn 0.05° clockwise")
        for step in (self.left, self.right):
            step.setAutoDefault(False)
            step.setAutoRepeat(True)
            step.ink = "#e2e8ed" if window.dark else "#23364a"
        tools.addWidget(self.left)
        tools.addWidget(self.angle)
        tools.addWidget(self.right)
        self.reset = QPushButton("Reset")
        self.reset.setAutoDefault(False)
        self.reset.clicked.connect(lambda: self.angle.setText(f"{self.initial / 100:.2f}"))
        self.reset.setToolTip("Restore the suggested angle" if suggestion else "Return to zero")
        tools.addWidget(self.reset)
        tools.addStretch()
        if narrow:
            tools = QHBoxLayout()
            layout.addLayout(tools)
        self.guides = QCheckBox("Guides")
        self.guides.setChecked(True)
        tools.addWidget(self.guides)
        if narrow:
            tools.addStretch()
        self.zoom = QComboBox()
        self.zoom.setAccessibleName("Preview zoom")
        self.zoom.addItems(["Fit page", "2×", "4×", "8×"])
        tools.addWidget(self.zoom)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.addWidget(QLabel("Current scan"), 0, 0)
        grid.addWidget(QLabel("After correction"), 0, 1)
        self.panels = Panels(data)
        grid.addWidget(self.panels, 1, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(1, 1)
        layout.addLayout(grid, 1)
        self.detail = hint("")
        layout.addWidget(self.detail)
        self.buttons = buttons = QDialogButtonBox()
        self.apply = buttons.addButton("Apply angle", QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply.setObjectName("primary")
        self.apply.setAutoDefault(False)
        self.keep = buttons.addButton("Keep original", QDialogButtonBox.ButtonRole.RejectRole)
        self.keep.setAutoDefault(False)
        self.keep.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.initial = suggestion or 0
        self.angle.textChanged.connect(self.refresh)
        self.guides.toggled.connect(self.refresh)
        self.zoom.currentIndexChanged.connect(self.panels.magnify)
        self.refresh()
        self.resize(QSize(900, 640).boundedTo(available * 0.92))

    def showEvent(self, event):
        super().showEvent(event)
        self.buttons.setFocusProxy(None)
        self.keep.setFocus()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            for action in (self.apply, self.reset, self.left, self.right, self.guides):
                if action.hasFocus():
                    action.click()
                    return
        super().keyPressEvent(event)

    def accept(self):
        turn = self.angle.read()
        if turn and turn == self.panels.angle:
            self.approved = turn
            super().accept()

    def refresh(self):
        turn = self.angle.read()
        self.panels.angle = turn or 0
        self.panels.guides = self.guides.isChecked()
        self.left.setEnabled(turn is not None and turn > -500)
        self.right.setEnabled(turn is not None and turn < 500)
        self.reset.setEnabled(turn != self.initial)
        self.apply.setEnabled(bool(turn))
        if turn:
            a, b, *_ = geometry(*self.panels.paper, turn)
            scale = hypot(a, b)
            way = "clockwise" if turn > 0 else "counterclockwise"
            text = f"{abs(turn) / 100:.2f}° {way}  ·  Image at {scale:.1%} to fit the same paper."
        else:
            scale = 1.0
            text = (
                "Enter an angle from −5 to 5 with at most two decimal places."
                if turn is None
                else "Enter an angle up to 5° in either direction. Positive angles turn clockwise."
            )
        self.panels.scale = scale
        self.panels.update()
        self.detail.setText(text + "  Greyscale preview only.")


def start(window):
    expected = target(window)
    if not current(window, expected):
        return
    request = window.straighten_request = object()

    def show(result):
        if window.straighten_request is not request:
            return
        window.straighten_request = None
        if not current(window, expected):
            window.notify("The page changed. Check the scan again.")
            return
        window.notify("Scan checked. The page is unchanged.")
        dialog = Review(window, result, expected[-1])

        def apply():
            if not current(window, expected):
                window.notify("The page changed. Check the scan again.")
                return
            if dialog.approved:
                window.edit("deskew", clockwise=dialog.approved)

        dialog.accepted.connect(apply)
        dialog.open()

    window.job("straighten", show, "Checking scan", index=expected[-1], revision=expected[-2])
