"""Trim one selected, fully visible image placement in displayed page coordinates."""

import re
from math import isfinite

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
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


def percent(n):
    return f"{n // 10}.{n % 10}"


def snapshot(data, bounds):
    """Sample only the displayed box. The worker already applied page rotation."""
    image = data["image"]
    width, height = data["size"]
    if (
        not isinstance(image, QImage)
        or image.isNull()
        or not all(map(isfinite, (width, height, *bounds.getRect())))
        or width <= 0
        or height <= 0
        or not bounds.isValid()
        or data.get("rotation", 0) not in (0, 90, 180, 270)
    ):
        raise ValueError("A page preview is unavailable.")
    if not QRectF(0, 0, width, height).contains(bounds):
        raise ValueError("Choose an image that fits entirely on the page.")
    sx, sy = image.width() / width, image.height() / height
    source = QRectF(bounds.x() * sx, bounds.y() * sy, bounds.width() * sx, bounds.height() * sy)
    if not min(source.width(), source.height()) >= 1:
        raise ValueError("Zoom in to preview this image.")
    # Bound snapshot memory even when a scan fills a high-resolution page.
    scale = min(1, 1024 / max(source.width(), source.height()))
    output = QImage(
        max(1, round(source.width() * scale)),
        max(1, round(source.height() * scale)),
        QImage.Format.Format_RGB32,
    )
    if output.isNull():
        raise ValueError("Could not prepare the crop preview.")
    output.fill(Qt.GlobalColor.white)
    with QPainter(output) as painter:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(QRectF(output.rect()), image, source)
    return output


class TrimField(QLineEdit):
    """Never silently clamp or round a manually entered value."""

    def amount(self):
        match = re.fullmatch(r"([0-9]{1,2})(?:[.,]([0-9]))?", self.text().strip())
        if not match:
            raise ValueError("Enter 0 to 99.9% with at most one decimal place.")
        return int(match[1]) * 10 + int(match[2] or 0)

    def keyPressEvent(self, event):
        change = {
            Qt.Key.Key_Up: 1,
            Qt.Key.Key_Down: -1,
            Qt.Key.Key_PageUp: 10,
            Qt.Key.Key_PageDown: -10,
        }.get(event.key())
        if change is None:
            return super().keyPressEvent(event)
        try:
            n = self.amount() + change
        except ValueError:
            return
        if 0 <= n <= 999:
            self.setText(percent(n))
            self.selectAll()


class CropPreview(QWidget):
    changed = Signal(list)

    def __init__(self, image, bounds, dark):
        super().__init__()
        self.image = image
        self.aspect = bounds.width() / bounds.height()
        self.background = QColor("#121920" if dark else "#dde3e9")
        self.trim = None
        self.drag = None
        self.setMinimumSize(190, 104)
        self.setMouseTracking(True)
        self.setAccessibleName("Crop preview")
        self.setAccessibleDescription(
            "Use the four trim fields to adjust the same edges by keyboard."
        )

    def box(self):
        height = min(self.height() - 24, (self.width() - 24) / self.aspect)
        width = height * self.aspect
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def kept(self):
        a = self.box()
        left, top, right, bottom = self.trim
        return a.adjusted(
            left * a.width() / 1000,
            top * a.height() / 1000,
            -right * a.width() / 1000,
            -bottom * a.height() / 1000,
        )

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), self.background)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            box = self.box()
            p.drawImage(box, self.image)
            shade = QPainterPath()
            shade.addRect(box)
            if self.trim is not None:
                shade.addRect(self.kept())
            p.fillPath(shade, QColor(13, 25, 39, 155))
            if self.trim is None:
                return
            area = self.kept()
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(Qt.GlobalColor.white, 3))
            p.drawRect(area)
            ink = QColor("#08796f")
            p.setPen(QPen(ink, 1.5))
            p.drawRect(area)
            p.setBrush(Qt.GlobalColor.white)
            for x in (area.left(), area.center().x(), area.right()):
                for y in (area.top(), area.center().y(), area.bottom()):
                    if x != area.center().x() or y != area.center().y():
                        p.drawRoundedRect(QRectF(x - 4, y - 4, 8, 8), 1.5, 1.5)

    def edges(self, pos):
        if self.trim is None:
            return ()
        kept = self.kept()
        if not kept.adjusted(-9, -9, 9, 9).contains(pos):
            return ()
        pairs = (
            (pos.x() - kept.left(), pos.x() - kept.right()),
            (pos.y() - kept.top(), pos.y() - kept.bottom()),
        )
        return tuple(
            i + (0 if abs(a) <= abs(b) else 2)
            for i, (a, b) in enumerate(pairs)
            if min(abs(a), abs(b)) <= 9
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and (sides := self.edges(event.position())):
            self.drag = sides, QPointF(event.position()), self.trim.copy()

    def mouseMoveEvent(self, event):
        if self.drag:
            sides, origin, original = self.drag
            diff = event.position() - origin
            result = original.copy()
            for side in sides:
                delta = (
                    diff.x() / self.box().width()
                    if side % 2 == 0
                    else diff.y() / self.box().height()
                )
                value = original[side] + round(delta * (1000 if side < 2 else -1000))
                result[side] = min(999 - original[side ^ 2], max(0, value))
            self.changed.emit(result)
        else:
            sides = self.edges(event.position())
            cursor = Qt.CursorShape
            if len(sides) == 2:
                self.setCursor(
                    cursor.SizeFDiagCursor if sides in ((0, 1), (2, 3)) else cursor.SizeBDiagCursor
                )
            elif sides:
                self.setCursor(cursor.SizeHorCursor if sides[0] % 2 == 0 else cursor.SizeVerCursor)
            else:
                self.unsetCursor()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag = None


def _target(window):
    data = window.canvas.data or {}
    return (
        window.path,
        window.index,
        window.state.get("revision"),
        getattr(getattr(window, "model", None), "epoch", None),
        data.get("index"),
        data.get("rotation", 0),
        tuple(data.get("size", ())),
    )


class CropChoice(QDialog):
    def __init__(self, window, row):
        if (
            row.blocked
            or type(row.occurrence) is not int
            or row.occurrence < 0
            or type(row.xref) is not int
            or row.xref <= 0
        ):
            raise ValueError("Choose a single editable image placement.")
        data = window.canvas.data
        if not data or data["index"] != window.index:
            raise ValueError("The page changed. Choose Crop image again.")
        image = snapshot(data, row.bounds)
        super().__init__(window)
        self.target = _target(window)
        self.row = row
        self.setWindowTitle("Crop image")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        header = QHBoxLayout()
        heading = QLabel("Crop image")
        heading.setObjectName("dialogHeading")
        header.addWidget(heading, 1)
        page = QLabel(f"Page {window.index + 1:,}   ·   {row.pixels} px")
        page.setObjectName("subtitle")
        header.addWidget(page)
        layout.addLayout(header)
        hint = QLabel("Drag an edge or enter percentages. The remaining pixels stay in place.")
        hint.setWordWrap(True)
        hint.setObjectName("subtitle")
        layout.addWidget(hint)
        self.preview = CropPreview(image, row.bounds, window.dark)
        self.preview.changed.connect(self.set_trim)
        layout.addWidget(self.preview, 1)
        self.fields = []
        grid = QGridLayout()
        grid.setVerticalSpacing(4)
        grid.setHorizontalSpacing(10)
        for col, name in enumerate(("Left", "Top", "Right", "Bottom")):
            caption = QLabel(f"&{name} (%)")
            field = TrimField("0.0")
            caption.setBuddy(field)
            field.setAccessibleName(name + " trim (%)")
            field.setAccessibleDescription(
                "Use Up and Down for 0.1% steps. Page Up and Page Down change by 1%."
            )
            field.setMinimumWidth(58)
            field.setInputMethodHints(Qt.InputMethodHint.ImhFormattedNumbersOnly)
            field.textChanged.connect(self.refresh)
            self.fields.append(field)
            grid.addWidget(caption, 0, col)
            grid.addWidget(field, 1, col)
        layout.addLayout(grid)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(self.fontMetrics().lineSpacing() + 2)
        layout.addWidget(self.status)
        self.warning = QLabel(
            "Clipped pixels remain recoverable. A crop can reveal content underneath and cannot redact it."
        )
        self.warning.setWordWrap(True)
        panel, ink = ("#382f20", "#ffda96") if window.dark else ("#fff6e4", "#794b03")
        self.warning.setStyleSheet(
            f"background:{panel};color:{ink};border-radius:6px;padding:8px 10px;"
        )
        layout.addWidget(self.warning)
        actions = QHBoxLayout()
        self.reset = QPushButton("R&eset")
        self.reset.setAutoDefault(False)
        self.reset.setObjectName("languageChoice")
        self.reset.clicked.connect(lambda: self.set_trim([0, 0, 0, 0]))
        actions.addWidget(self.reset)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = buttons.addButton("Crop image", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setObjectName("primary")
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        actions.addWidget(buttons, 1)
        layout.addLayout(actions)
        self.go.setDefault(True)
        self.refresh()
        work = window.screen().availableGeometry()
        self.resize(min(530, max(340, work.width() - 36)), min(506, max(390, work.height() - 68)))
        self.fields[0].setFocus()
        self.fields[0].selectAll()

    def set_trim(self, amounts):
        for field, n in zip(self.fields, amounts):
            with QSignalBlocker(field):
                field.setText(percent(n))
        self.refresh()

    def amounts(self):
        amounts = [f.amount() for f in self.fields]
        lft, top, right, bottom = amounts
        if lft + right >= 1000 or top + bottom >= 1000:
            raise ValueError("Opposite edges must total less than 100%.")
        return amounts

    def refresh(self):
        try:
            trim = self.amounts()
        except ValueError as exc:
            trim = None
            self.status.setText(str(exc))
            self.status.setStyleSheet(
                "color:"
                + ("#ffaf9c" if self.parentWidget().dark else "#a33426")
                + ";font-weight:600;"
            )
        else:
            x, y = 1000 - trim[0] - trim[2], 1000 - trim[1] - trim[3]
            self.status.setStyleSheet("font-weight:600;")
            self.status.setText(f"Keep {percent(x)}% of width and {percent(y)}% of height.")
        self.preview.trim = trim
        self.preview.update()
        self.go.setEnabled(bool(trim and any(trim)))
        self.reset.setEnabled(bool(trim is None or any(trim)))

    def accept(self):
        if not self.isVisible() or not self.go.isEnabled():
            return
        try:
            trim = self.amounts()
        except ValueError:
            return
        win = self.parentWidget()
        if (
            not win.ready
            or win.busy
            or win.state.get("reason")
            or self.target != _target(win)
            or getattr(getattr(win, "bridge", None), "dead", False)
        ):
            self.reject()
            win.notify("The page changed. Choose Crop image again.")
            return
        if any(trim) and trim == self.preview.trim:
            row = self.row
            super().accept()
            win.edit("crop_image", xref=row.xref, occurrence=row.occurrence, trim=trim)


def show(window, row):
    try:
        dialog = CropChoice(window, row)
    except ValueError as exc:
        window.notify(str(exc))
        return None
    except (KeyError, TypeError, OverflowError):
        window.notify("Could not verify the selected image.")
        return None
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.open()
    return dialog
