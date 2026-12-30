"""Review the new visible paper dimensions and proportional fit."""

import re
from decimal import Decimal

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from .extract_choice import button, label
from .number_pages import _target
from .theme import FocusDialog


def mm(value):
    return round(Decimal(value) * 72000 / 254)


PAPER = {
    "A3": (mm(297), mm(420)),
    "A4": (mm(210), mm(297)),
    "A5": (mm(148), mm(210)),
    "Letter": (61200, 79200),
    "Legal": (61200, 100800),
}


class Preview(QWidget):
    def __init__(self, data, dark):
        super().__init__()
        self.setAccessibleName("New paper and centred artwork")
        self.setMinimumSize(192, 218)
        self.image = data["image"]
        self.original = data["size"]
        self.paper = None
        self.dark = dark

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#101920" if self.dark else "#dae2e9"))
            if not self.paper:
                return
            w, h = self.paper
            scale = min((self.width() - 30) / w, (self.height() - 30) / h)
            sheet = QRectF(0, 0, w * scale, h * scale)
            sheet.moveCenter(QRectF(self.rect()).center())
            painter.fillRect(sheet, Qt.GlobalColor.white)
            width, height = self.original
            fit = min(sheet.width() / width, sheet.height() / height)
            art = QRectF(0, 0, width * fit, height * fit)
            art.moveCenter(sheet.center())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(art, self.image)
            painter.setPen(QPen(QColor("#00877c"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(art)


class Resize(FocusDialog):
    def __init__(self, owner, data):
        super().__init__(owner)
        self.setWindowTitle("Resize page")
        self.resize(660, 410)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.addWidget(label(f"Resize page {owner.index + 1:,}", "dialogHeading"))
        body = QHBoxLayout()
        body.setSpacing(18)
        outer.addLayout(body, 1)
        self.view = Preview(data, owner.dark)
        body.addWidget(self.view, 5)
        side = QVBoxLayout()
        side.setSpacing(10)
        body.addLayout(side, 6)
        w, h = self.view.original
        side.addWidget(label(f"Current size   {w:,.2f} \u00d7 {h:,.2f} pt"))
        grid = QGridLayout()
        self.preset = QComboBox()
        self.preset.addItems(["Custom", *PAPER])
        self.units = QComboBox()
        self.units.addItems(["Millimetres", "Points", "Inches"])
        self.horizontal = QLineEdit()
        self.vertical = QLineEdit()
        for i, (title, widget) in enumerate(
            (
                ("Paper", self.preset),
                ("Units", self.units),
                ("Width", self.horizontal),
                ("Height", self.vertical),
            )
        ):
            widget.setAccessibleName(title)
            grid.addWidget(label(title), i, 0)
            grid.addWidget(widget, i, 1)
        side.addLayout(grid)
        swap = button("Swap width and height", "tool")
        swap.setAutoDefault(False)
        swap.clicked.connect(self.swap)
        side.addWidget(swap)
        self.status = label("")
        self.status.setWordWrap(True)
        side.addWidget(self.status)
        note = label(
            "The dashed frame shows the original page fitted to the new sheet. Hidden content remains in the file.",
            "subtitle",
        )
        note.setWordWrap(True)
        side.addWidget(note)
        side.addStretch()
        controls = QHBoxLayout()
        controls.addStretch()
        cancel = button("Cancel", "tool")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        controls.addWidget(cancel)
        self.go = button("Resize page", "primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        controls.addWidget(self.go)
        side.addLayout(controls)
        self.preset.currentIndexChanged.connect(self.choose)
        self.units.currentIndexChanged.connect(self.convert)
        for field in (self.horizontal, self.vertical):
            field.textChanged.connect(self.changed)
        self.updating = False
        self.fill((round(w * 100), round(h * 100)))
        self.preset.setFocus()

    def fill(self, size):
        self.updating = True
        try:
            for field, n in zip((self.horizontal, self.vertical), size, strict=True):
                value = (n * 254 / 72000, n / 100, n / 7200)[self.units.currentIndex()]
                field.setText(f"{value:.5f}".rstrip("0").rstrip("."))
        finally:
            self.updating = False
        self.refresh()

    def choose(self):
        size = PAPER.get(self.preset.currentText())
        if size:
            self.fill(size)

    def convert(self):
        if self.view.paper:
            self.fill(self.view.paper)
        else:
            self.horizontal.clear()
            self.vertical.clear()

    def swap(self):
        if self.view.paper:
            self.fill(self.view.paper[::-1])

    def changed(self):
        if not self.updating:
            self.preset.setCurrentIndex(0)
            self.refresh()

    def refresh(self):
        def parse(field):
            text = field.text().strip().replace(",", ".")
            if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,5})?", text):
                return 0
            value = Decimal(text)
            return (mm(value), round(value * 100), round(value * 7200))[self.units.currentIndex()]

        width, height = parse(self.horizontal), parse(self.vertical)
        w, h = self.view.original
        valid = 1200 <= width <= 1440000 and 1200 <= height <= 1440000
        self.view.paper = (width, height) if valid else None
        self.view.update()
        if not valid:
            message = "Choose dimensions between 12 and 14,400 points."
        elif abs(width - w * 100) < 0.51 and abs(height - h * 100) < 0.51:
            message = "Choose a different sheet size."
            valid = False
        else:
            message = f"{width / 100:,.2f} \u00d7 {height / 100:,.2f} pt   \u00b7   {min(width / w, height / h):.2f}% scale"
        self.status.setText(message)
        self.status.setAccessibleName(message)
        self.view.setAccessibleDescription(message)
        self.go.setEnabled(valid)

    def accept(self):
        self.refresh()
        if self.go.isEnabled():
            super().accept()


def start(window):
    target = _target(window)
    if target is None or window.state.get("numbered"):
        return
    data = window.canvas.data
    if not data or data.get("index") != window.index or not data.get("image"):
        window.notify("Wait for this page to finish loading.")
        return
    dialog = Resize(window, data)
    try:
        if (
            dialog.exec() != QDialog.DialogCode.Accepted
            or not isValid(dialog)
            or not dialog.go.isEnabled()
        ):
            return
        width, height = dialog.view.paper
    finally:
        if isValid(dialog):
            dialog.deleteLater()
    if _target(window) == target:
        window.edit("resize_page", width=width, height=height)
