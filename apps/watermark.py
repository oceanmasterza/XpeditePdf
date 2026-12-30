"""Page-range dialogs for watermarks and targeted removal of XpeditePdf running text."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QComboBox, QLineEdit, QWidget

from .number_pages import _choose, _number, _RangeDialog


class _Sample(QWidget):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("Watermark preview")
        self.setMinimumHeight(112)
        self.options = None

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            painter.setPen(QColor("#b8c8d1"))
            painter.setBrush(Qt.GlobalColor.white)
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(QColor("#e3e9ed"))
            for y in range(14, self.height() - 8, 11):
                painter.drawLine(18, y, self.width() - (56 if y % 3 else 22), y)
            if not self.options:
                return
            painter.translate(rect.center())
            painter.rotate(-self.options["angle"])
            painter.setFont(QFont("Arial", 32))
            text = self.options["watermark"]
            bounds = painter.fontMetrics().boundingRect(text)
            rotated = painter.transform().mapRect(QRectF(bounds))
            zoom = min(
                1.5,
                (rect.width() - 28) / max(1, rotated.width()),
                (rect.height() - 14) / max(1, rotated.height()),
            )
            painter.scale(zoom, zoom)
            painter.setPen(QColor("#595959"))
            painter.setOpacity(self.options["opacity"] / 100)
            painter.drawText(-bounds.center(), text)


class _Range(_RangeDialog):
    def _interval(self, hint):
        self.first, self.last = QLineEdit("1"), QLineEdit(str(self.count))
        self.numeric_fields = self.first, self.last
        return (("&First page", self.first, hint), ("&Last page", self.last, hint))

    def _layout_preview(self, narrow, gap):
        pass


class Watermark(_Range):
    title = "Watermark"
    preferred_height = 476
    action = "Add watermark"
    instructions = (
        "The preview shows the angle and opacity. Text scales to fit each page. "
        "This adds selectable gray text over page content. It does not hide confidential information."
    )

    def _controls(self, interval):
        self.watermark = QLineEdit("DRAFT")
        self.initial_field = self.watermark
        self.opacity = QLineEdit("20")
        self.angle = QComboBox()
        for angle in (0, 30, 45):
            self.angle.addItem(f"{angle}\N{DEGREE SIGN}", angle)
        self.angle.setCurrentIndex(1)
        fields = self._interval(interval)
        self.numeric_fields += (self.opacity,)
        return (
            ("Watermark &text", self.watermark, "Use 1 to 40 printable ASCII characters."),
            ("&Opacity (%)", self.opacity, "Enter a whole number from 5 to 60."),
            ("&Angle", self.angle, "Degrees rising to the right."),
            *fields,
        )

    def _cell(self, i, narrow):
        if i == 0:
            return 0, 0, 12
        if narrow:
            return 1 + (i - 1) // 2, 6 * ((i - 1) % 2), 6
        return 1, 3 * (i - 1), 3

    def _content(self):
        return dict(
            watermark=self.watermark.text(),
            opacity=_number(self.opacity),
            angle=self.angle.currentData(),
        )

    def _preview(self):
        self.sample = _Sample()
        self.body.addWidget(self.sample, 1)

    def _update_preview(self, options):
        self.sample.options = options
        self.sample.setAccessibleDescription(
            "Check the settings."
            if not options
            else f"{options['watermark']}, {options['opacity']}% opacity, {options['angle']} degrees."
        )
        self.sample.update()


class RemoveRunningText(_Range):
    title = "Remove running text"
    preferred_height = 308
    action = "Remove"
    instructions = (
        "Only matching XpeditePdf labels with removal markers are removed. Pages without a match are skipped. "
        "Ordinary page numbers stay in place. This is not redaction."
    )

    def _controls(self, interval):
        self.category = QComboBox()
        self.initial_field = self.category
        for category in ("Watermark", "Header", "Footer"):
            self.category.addItem(category, category.lower())
        return (
            ("&Remove from pages", self.category, "Choose the type of XpeditePdf text to remove."),
            *self._interval(interval),
        )

    def _content(self):
        return dict(remove=self.category.currentData())

    def _cell(self, i, narrow):
        if narrow:
            return (0, 0, 12) if i == 0 else (1, (i - 1) * 6, 6)
        return 0, i * 4, 4

    def _preview(self):
        self.body.addStretch()

    def _update_preview(self, options):
        self.go.setText("Remove " + self.category.currentData())
        self.go.setAccessibleName(self.go.text())


def add(window):
    _choose(window, Watermark)


def remove(window):
    _choose(window, RemoveRunningText)
