"""Edit displayed margins against a snapshot of the current, unsaved page."""

import re
from math import ceil

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

_EDGES = ("Left", "Top", "Right", "Bottom")


class CropView(QWidget):
    margins_changed = Signal(list)

    def __init__(self, image, size, dark):
        super().__init__()
        self.setAccessibleName("Page crop preview")
        self.setAccessibleDescription(
            "The dark margins will be hidden. Use the four margin fields."
        )
        self.setMouseTracking(True)
        self.setMinimumSize(220, 230)
        self.image = image
        self.page_size = size
        self.dark = dark
        self.margins = [0, 0, 0, 0]
        self.drag = None

    def sheet(self):
        w, h = self.page_size
        scale = min((self.width() - 40) / w, (self.height() - 40) / h)
        box = QRectF(0, 0, w * scale, h * scale)
        box.moveCenter(QRectF(self.rect()).center())
        return box

    def retained(self):
        sheet = self.sheet()
        x, y = sheet.width() / 1000, sheet.height() / 1000
        lft, top, right, bottom = self.margins
        return sheet.adjusted(x * lft, y * top, -x * right, -y * bottom)

    def paintEvent(self, event):
        sheet = self.sheet()
        keep = self.retained()
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor("#101920" if self.dark else "#dae2e9"))
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(sheet, self.image)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(12, 30, 47, 158))
            p.drawRects(
                [
                    QRectF(sheet.topLeft(), QPointF(sheet.right(), keep.top())),
                    QRectF(QPointF(sheet.left(), keep.bottom()), sheet.bottomRight()),
                    QRectF(QPointF(sheet.left(), keep.top()), keep.bottomLeft()),
                    QRectF(keep.topRight(), QPointF(sheet.right(), keep.bottom())),
                ]
            )
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#ffffff"), 3))
            p.drawRect(keep)
            p.setPen(QPen(QColor("#00877c"), 1.6))
            p.drawRect(keep)
            p.setBrush(QColor("#ffffff"))
            for x in (keep.left(), keep.center().x(), keep.right()):
                for y in (keep.top(), keep.center().y(), keep.bottom()):
                    if x != keep.center().x() or y != keep.center().y():
                        p.drawEllipse(QPointF(x, y), 4.5, 4.5)

    def hit(self, point):
        area = self.retained()
        if not area.adjusted(-10, -10, 10, 10).contains(point):
            return ()
        edges = []
        for axis, a, b, pos in (
            (0, area.left(), area.right(), point.x()),
            (1, area.top(), area.bottom(), point.y()),
        ):
            if min(abs(pos - a), abs(pos - b)) <= 10:
                edges.append(axis if abs(pos - a) < abs(pos - b) else axis + 2)
        return tuple(edges)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and (edges := self.hit(event.position())):
            self.drag = edges, event.position(), self.margins.copy()

    def mouseMoveEvent(self, event):
        if self.drag:
            self.adjust(event.position())
            return
        axes = self.hit(event.position())
        cursors = Qt.CursorShape
        if not axes:
            self.unsetCursor()
        elif len(axes) == 2:
            self.setCursor(
                cursors.SizeFDiagCursor if axes in ((0, 1), (2, 3)) else cursors.SizeBDiagCursor
            )
        else:
            self.setCursor(cursors.SizeHorCursor if axes[0] in (0, 2) else cursors.SizeVerCursor)

    def mouseReleaseEvent(self, event):
        if self.drag and event.button() == Qt.MouseButton.LeftButton:
            self.adjust(event.position())
            self.drag = None

    def adjust(self, point):
        edges, start, initial = self.drag
        sheet = self.sheet()
        delta = point - start
        result = initial.copy()
        for edge in edges:
            size = self.page_size[edge % 2]
            fraction = delta.y() / sheet.height() if edge % 2 else delta.x() / sheet.width()
            change = round(1000 * fraction) * (1 if edge < 2 else -1)
            limit = 1000 - ceil(12000 / size) - initial[(edge + 2) % 4]
            result[edge] = max(0, min(limit, initial[edge] + change))
        if result != self.margins:
            self.margins_changed.emit(result)


class Margin(QLineEdit):
    """Keep incomplete and out-of-range input visible, including pastes."""

    def tenths(self):
        value = self.text().strip()
        if not re.fullmatch(r"(?:[0-9]{1,2}(?:[.,][0-9])?|[.,][0-9])", value):
            return None
        whole, _, digit = value.replace(",", ".").partition(".")
        return int(whole or 0) * 10 + int(digit or 0)

    def set_tenths(self, value):
        self.setText(f"{value // 10}.{value % 10}" if value % 10 else str(value // 10))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            value = self.tenths()
            if value is not None:
                step = 10 if event.modifiers() == Qt.KeyboardModifier.ShiftModifier else 1
                if event.key() == Qt.Key.Key_Down:
                    step = -step
                self.set_tenths(min(999, max(0, value + step)))
                self.selectAll()
            return
        super().keyPressEvent(event)


class CropDialog(QDialog):
    def __init__(self, owner, index, data):
        super().__init__(owner)
        self.setWindowTitle("Crop page")
        work = owner.screen().availableGeometry()
        self.resize(min(740, work.width() - 32), min(485, work.height() - 60))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(6)
        heading = QLabel(f"Crop page {index + 1:,}")
        heading.setObjectName("dialogHeading")
        layout.addWidget(heading)
        body = QHBoxLayout()
        body.setSpacing(20)
        layout.addLayout(body, 1)
        self.view = CropView(data["image"], data["size"], owner.dark)
        body.addWidget(self.view, 1)
        side = QVBoxLayout()
        side.setSpacing(6)
        body.addLayout(side)
        self.advice = "Drag an edge or enter the percentage to hide from each side."
        self.words = data.get("words", [])
        self.tip = tip = QLabel(self.advice)
        tip.setFixedWidth(250)
        tip.setWordWrap(True)
        side.addWidget(tip)
        grid = QGridLayout()
        grid.setVerticalSpacing(4)
        side.addLayout(grid)
        self.fields = []
        for i, label in enumerate(_EDGES):
            field = Margin("0")
            field.setAccessibleDescription("Percentage, up to one decimal place")
            field.setToolTip("Enter 0 to 99.9. Use ↑ or ↓ for tenths and Shift for whole percent.")
            field.setAccessibleName(label + " margin")
            # Allow the full warning and all four controls to fit at
            # compact Windows work-area heights with native font metrics.
            field.setStyleSheet("QLineEdit {padding:3px 5px;}")
            field.setFixedWidth(118)
            field.textChanged.connect(self.sync)
            self.fields.append(field)
            name = QLabel(label)
            name.setBuddy(field)
            grid.addWidget(name, i, 0)
            grid.addWidget(field, i, 1)
            grid.addWidget(QLabel("%"), i, 2)
        self.preset = QPushButton("Trim 5% on each side")
        self.preset.setAutoDefault(False)
        self.preset.clicked.connect(lambda: self.fill([50] * 4))
        side.addWidget(self.preset)
        self.dimensions = QLabel()
        side.addWidget(self.dimensions)
        side.addStretch()
        warning = QLabel("Anyone can restore the hidden margins. Cropping does not redact the PDF.")
        warning.setFixedWidth(250)
        warning.setWordWrap(True)
        warning.setObjectName("inkNotice")
        side.addWidget(warning)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.reset = QPushButton("Reset margins")
        self.reset.setAutoDefault(False)
        self.reset.clicked.connect(lambda: self.fill([0] * 4))
        buttons.addWidget(self.reset)
        buttons.addStretch()
        self.cancel = QPushButton("Cancel")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        buttons.addWidget(self.cancel)
        self.apply = QPushButton("Apply crop")
        self.apply.setObjectName("primary")
        self.apply.setDefault(True)
        self.apply.clicked.connect(self.accept)
        buttons.addWidget(self.apply)
        self.view.margins_changed.connect(self.fill)
        self.sync()
        self.fields[0].setFocus()
        self.fields[0].selectAll()

    def fill(self, margins):
        for field, amount in zip(self.fields, margins, strict=True):
            with QSignalBlocker(field):
                field.set_tenths(amount)
        self.sync()

    def sync(self):
        margins = [field.tenths() for field in self.fields]
        if None in margins:
            label = _EDGES[margins.index(None)]
            self.dimensions.setText(f"{label} margin needs 0 to 99.9%.")
            self.tip.setText("Use at most one decimal place. Correct the field to resume dragging.")
            self.view.drag = None
            self.view.setEnabled(False)
            self.apply.setEnabled(False)
            return
        w, h = self.view.page_size
        width = w * (1000 - margins[0] - margins[2]) / 1000
        height = h * (1000 - margins[1] - margins[3]) / 1000
        valid = min(width, height) >= 12
        self.dimensions.setText(
            f"Page size   {width:,.1f} × {height:,.1f} pt"
            if valid
            else "Keep at least 12 pt on each axis."
        )
        if not valid:
            self.view.drag = None
        self.view.setEnabled(valid)
        message = self.advice
        if valid and any(margins):
            x, y = w * margins[0] / 1000, h * margins[1] / 1000
            r, b = x + width, y + height
            # No Qt rectangle allocations in the per-word drag loop.
            for word in self.words:
                if (
                    word[0] < r
                    and x < word[2]
                    and word[1] < b
                    and y < word[3]
                    and not (x <= word[0] and word[2] <= r and y <= word[1] and word[3] <= b)
                ):
                    message = "An edge crosses text. Check the numbers before applying."
                    break
        self.tip.setText(message)
        self.view.margins = margins if valid else [0] * 4
        self.view.update()
        self.apply.setEnabled(valid and any(margins))


def start(owner):
    if (
        not owner.editor
        or not owner.ready
        or owner.busy
        or owner.print_job
        or owner.state.get("reason")
        or not owner.navigation.active()
        or owner.bridge.dead
    ):
        return
    data = owner.canvas.data
    index = owner.index
    if not data or data.get("index") != index:
        return
    if data.get("reviewable") or data.get("shared_layer"):
        owner.show_error(
            "Crop before running OCR on this page. To keep the recognised words, "
            "save a copy and open it before cropping."
        )
        return
    epoch, revision = owner.model.epoch, owner.state["revision"]
    dialog = CropDialog(owner, index, data)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

    def accepted():
        if (
            dialog.apply.isEnabled()
            and owner.editor
            and owner.ready
            and not owner.busy
            and not owner.state.get("reason")
            and index == owner.index
            and epoch == owner.model.epoch
            and revision == owner.state.get("revision")
            and owner.navigation.active()
            and not owner.bridge.dead
            and not owner.print_job
        ):
            owner.edit("crop_page", margins=dialog.view.margins.copy())

    dialog.accepted.connect(accepted)
    dialog.open()
