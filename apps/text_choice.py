"""Preview a real replacement in the PDF worker before applying the edit."""

import re
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


@dataclass(frozen=True)
class Target:
    path: object
    index: int
    revision: int
    epoch: int
    words: tuple

    @classmethod
    def capture(cls, window):
        if (
            not window.ready
            or window.busy
            or window.bridge.dead
            or window.state.get("reason")
            or not window.canvas.selected
        ):
            return None
        return cls(
            window.path,
            window.index,
            window.state["revision"],
            window.model.epoch,
            tuple(tuple(word[:5]) for word in window.canvas.selected),
        )

    def rects(self):
        return [list(word[:4]) for word in self.words]


def label(text, name=""):
    item = QLabel()
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setText(text)
    item.setObjectName(name)
    item.setWordWrap(True)
    return item


def points(size):
    if type(size) not in (float, int) or not isfinite(size) or size <= 0:
        raise ValueError("Invalid font size")
    return f"{size:.2f}".rstrip("0").rstrip(".") + " pt"


def spacing_text(value):
    if type(value) not in (float, int) or not isfinite(value):
        raise ValueError("Invalid character spacing")
    return format(Decimal(str(value)).normalize(), "f") if value else "0"


class Crop(QLabel):
    """Fit the worker raster in the available space without changing its aspect."""

    def __init__(self):
        super().__init__()
        self.image = None
        self.setAccessibleName("Preview of the edited PDF area")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "background:white; color:#566c80; border:1px solid #acbbc7; border-radius:5px;"
        )
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(96)
        self.setTextFormat(Qt.TextFormat.PlainText)

    def reset(self, text):
        self.image = None
        self.setAccessibleDescription(text)
        self.setText(text)

    def display(self, image):
        self.image = image
        size = self.contentsRect().adjusted(8, 8, -8, -8).size()
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap.fromImage(image).scaled(
            size * ratio,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pixmap.setDevicePixelRatio(ratio)
        self.setPixmap(pixmap)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.image is not None:
            self.display(self.image)


class TextChoice(QDialog):
    def __init__(self, window, target, info):
        self.original = info["text"]
        self.font_name = info["replacement_font"]
        self.source_points = info["size"]
        self.source_size = points(self.source_points)
        self.source_spacing = info.get("spacing", 0)
        # The worker compares source changes with a 1e-6 pt tolerance.
        # Keep its full value for unchanged text and hide scale round-off.
        self.original_spacing = spacing_text(round(self.source_spacing, 6))
        self.limit = info["size"] * 0.06
        warning = info["warning"]
        if not all(
            isinstance(v, str) and v.strip() for v in (self.original, info["font"], self.font_name)
        ):
            raise ValueError("Missing text or font")
        note = info.get("note") or ""
        if not isinstance(warning, str) or not isinstance(note, str):
            raise ValueError("Invalid font status")
        if not warning and self.font_name != info["font"]:
            warning = "The proposed font differs from the original."
        self.reflow = info.get("reflow", False)
        self.lines = info.get("lines")
        if (
            type(self.reflow) is not bool
            or self.reflow
            and (type(self.lines) is not int or self.lines < 2 or warning or self.source_spacing)
        ):
            raise ValueError("Invalid paragraph selection")
        color = info["color"]
        if len(color) != 3 or not all(0 <= channel <= 1 for channel in color):
            raise ValueError("Invalid text colour")
        ink = QColor.fromRgbF(*color).name().upper()
        super().__init__(window)
        self.target = target
        self.required = bool(warning)
        self.pending = False
        self.request_id = 0
        self.approved = None
        self.closed = False
        self.setWindowTitle("Replace text")
        if self.reflow:
            area = window.screen().availableGeometry()
            self.resize(min(620, area.width() - 36), min(540, area.height() - 58))
        else:
            self.resize(560, 490 if self.required else 410)
        self.setMinimumWidth(410)
        layout = QVBoxLayout(self)
        if self.reflow:
            layout.setContentsMargins(20, 14, 20, 14)
            layout.setSpacing(7)
        else:
            layout.setContentsMargins(22, 18, 22, 18)
            layout.setSpacing(11)
        action = "Replace paragraph" if self.reflow else "Replace text"
        layout.addWidget(label(f"{action} on page {target.index + 1:,}", "dialogHeading"))
        if not self.reflow:
            selected = self.fontMetrics().elidedText(
                self.original, Qt.TextElideMode.ElideMiddle, 460
            )
            layout.addWidget(label(f"Selected   “{selected}”"))
        style = QHBoxLayout()
        self.source = label(f"{info['font']}   ·   {self.source_size}", "subtitle")
        style.addWidget(self.source, 1)
        swatch = QWidget()
        swatch.setFixedSize(15, 15)
        swatch.setStyleSheet(f"background:{ink};border:1px solid #8295a6;border-radius:3px;")
        style.addWidget(swatch)
        self.ink = label(f"Ink {ink}", "subtitle")
        style.addWidget(self.ink)
        layout.addLayout(style)

        if self.reflow:
            self.paragraph_field(layout, note, window.dark)
        else:
            self.single_field(layout, note)
        self.field.selectAll()
        self.note = label(note, "subtitle")
        layout.addWidget(self.note)
        self.note.setVisible(bool(self.note.text()))
        self.consent = QCheckBox("Use the substitute font for this change", self)
        self.consent.setVisible(self.required)
        if self.required:
            self.warning = label(f"{warning}\nProposed font   {self.font_name}")
            self.consent.setAccessibleDescription(self.warning.text())
            background, foreground = (
                ("#423415", "#ffdf97") if window.dark else ("#fff4d7", "#664700")
            )
            self.warning.setStyleSheet(
                f"padding:8px; border-radius:4px; background:{background}; color:{foreground};"
            )
            self.consent.setStyleSheet(
                "QCheckBox {border:1px solid transparent; padding:3px; spacing:7px;}"
                "QCheckBox:focus {border:1px solid #18ac9d;border-radius:4px;}"
                "QCheckBox::indicator:unchecked {border:1px solid #8195a8; border-radius:2px;}"
            )
            layout.addWidget(self.warning)
        layout.addWidget(self.consent)
        row = QHBoxLayout()
        self.fit = label("", "subtitle")
        row.addWidget(self.fit, 1)
        self.preview = QPushButton("Preview")
        self.preview.setDefault(True)
        self.preview.setObjectName("languageChoice")
        self.preview.clicked.connect(self.request)
        row.addWidget(self.preview)
        layout.addLayout(row)
        self.crop = Crop()
        if self.reflow:
            self.crop.setMinimumHeight(76)
        layout.addWidget(self.crop, 3 if self.reflow else 1)
        buttons = QHBoxLayout()
        self.status = label("", "subtitle")
        buttons.addWidget(self.status, 1)
        self.go = QPushButton("Apply")
        self.go.setObjectName("primary")
        self.go.clicked.connect(self.accept)
        buttons.addWidget(self.go)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        buttons.addWidget(self.cancel)
        layout.addLayout(buttons)
        for widget in (self, self.field, self.consent, self.preview, self.go, self.cancel):
            widget.installEventFilter(self)
        self.field.textChanged.connect(self.reset)
        if not self.reflow:
            self.spacing.installEventFilter(self)
            self.reset_spacing.installEventFilter(self)
            self.spacing.textChanged.connect(self.reset)
        self.consent.toggled.connect(self.reset)
        window.bridge.failed.connect(self.failed)
        window.bridge.fatal.connect(self.reject)
        self.reset()
        self.field.setFocus()

    def paragraph_field(self, layout, note, dark):
        guidance = (
            f"Whole words wrap within the widest of the {self.lines} selected lines. "
            "The font size stays fixed. No extra lines can be added."
        )
        layout.addWidget(label(guidance))
        row = QHBoxLayout()
        title = label("Replacement paragraph")
        title.setWordWrap(False)
        row.addWidget(title, 1)
        shortcut = label("Enter to preview", "subtitle")
        shortcut.setWordWrap(False)
        row.addWidget(shortcut)
        layout.addLayout(row)
        self.field = QPlainTextEdit(self.original)
        self.field.setAccessibleName("Replacement paragraph")
        self.field.setAccessibleDescription(
            f"{guidance} Use single spaces. Press Enter to preview. {note}".strip()
        )
        self.field.setTabChangesFocus(True)
        self.field.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.field.setMinimumHeight(3 * self.fontMetrics().lineSpacing() + 20)
        edge = "#647a8a" if dark else "#a7b6c1"
        self.field.setStyleSheet(
            f"QPlainTextEdit {{border:1px solid {edge}; border-radius:5px; padding:5px;}}"
            "QPlainTextEdit:focus {border-color:#18ac9d;}"
        )
        layout.addWidget(self.field, 2)

    def single_field(self, layout, note):
        self.field = QLineEdit(self.original)
        self.field.setAccessibleName("Replacement text")
        self.field.setAccessibleDescription(note or "Enter new text on one line.")
        self.field.setClearButtonEnabled(True)
        self.spacing = QLineEdit(self.original_spacing)
        self.spacing.setAccessibleName("Character spacing in points")
        self.spacing.setFixedWidth(96)
        self.spacing.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.spacing.setPlaceholderText(f"±{self.limit:g}")
        hint = f"Original {self.original_spacing} pt. Maximum ±{self.limit:g} pt before fitting."
        self.spacing.setAccessibleDescription(hint)
        self.spacing.setToolTip(hint)
        self.reset_spacing = QPushButton("Reset")
        self.reset_spacing.setAccessibleName("Reset character spacing")
        self.reset_spacing.setToolTip(f"Restore {self.original_spacing} pt character spacing")
        self.reset_spacing.clicked.connect(self.restore_spacing)
        fields = QGridLayout()
        fields.setColumnStretch(0, 1)
        fields.setVerticalSpacing(5)
        fields.addWidget(label("Replacement text"), 0, 0)
        fields.addWidget(self.field, 1, 0)
        fields.addWidget(label("Character spacing (pt)"), 0, 1, 1, 2)
        fields.addWidget(self.spacing, 1, 1)
        fields.addWidget(self.reset_spacing, 1, 2)
        layout.addLayout(fields)

    def eventFilter(self, widget, event):
        # Holding Enter on Preview must never also press Cancel or Apply when
        # the asynchronous response moves focus to a different button.
        if event.type() == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            if event.isAutoRepeat():
                return True
            if self.reflow and widget is self.field:
                self.request()
                return True
        return super().eventFilter(widget, event)

    def restore_spacing(self):
        self.spacing.setText(self.original_spacing)
        self.spacing.setFocus()
        self.spacing.selectAll()

    def spacing_value(self):
        if self.reflow:
            return self.source_spacing
        # Keep the exact typed input visible. A spin box can drop a digit
        # outside the range and leave an unintended but valid number.
        text = self.spacing.text().strip().replace(",", ".")
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", text):
            return None
        value = float(text)
        return self.source_spacing if value == float(self.original_spacing) else value

    def options(self):
        result = dict(
            value=self.value(), allow_substitute=self.required and self.consent.isChecked()
        )
        spacing = self.spacing_value()
        if spacing != self.source_spacing:
            result["spacing"] = spacing
        return result

    def value(self):
        # toPlainText silently changes pasted non-breaking spaces into ordinary spaces.
        return self.field.document().toRawText() if self.reflow else self.field.text()

    def reset(self):
        self.approved = None
        self.go.setEnabled(False)
        self.go.setAccessibleDescription("")
        if self.reflow:
            self.fit.setText(f"PDF preview   ·   Up to {self.lines} lines")
        else:
            self.fit.setText(
                "Selection and surrounding text"
                if self.required
                else f"Proposed font   {self.font_name}"
            )
        self.crop.reset("Rendering the page…" if self.pending else "Preview the edited page here.")
        value = self.value()
        spacing = self.spacing_value()
        if not self.reflow:
            self.reset_spacing.setEnabled(not self.pending and spacing != self.source_spacing)
        if self.pending:
            message = "Preparing preview…"
        elif self.reflow and value == self.original:
            message = "Change the paragraph to preview it."
        elif self.reflow and (not value.strip() or not value.isprintable() or "  " in value):
            message = "Use one paragraph with single spaces between words."
        elif spacing is None or abs(spacing) > self.limit + 1e-9:
            message = f"Enter spacing from −{self.limit:g} to {self.limit:g} pt."
        elif value == self.original and spacing == self.source_spacing:
            message = "Change the text or character spacing."
        elif not value.strip() or not value.isprintable():
            message = "Enter new text on one line."
        elif value.strip() != value:
            message = "Remove spaces at the beginning or end."
        elif self.required and not self.consent.isChecked():
            message = "Confirm the font change to continue."
        else:
            message = ""
        self.preview.setEnabled(not message)
        self.status.setText(message or "Preview before applying.")

    def current(self):
        if self.closed:
            return False
        window = self.parentWidget()
        if self.target == Target.capture(window):
            return True
        self.reject()
        window.notify("The selection changed. Select the text again.")
        return False

    def request(self):
        if self.pending or not self.preview.isEnabled() or not self.current():
            return
        self.pending = True
        options = self.options()
        self.request_id += 1
        request_id = self.request_id
        self.field.setEnabled(False)
        if not self.reflow:
            self.spacing.setEnabled(False)
        self.consent.setEnabled(False)
        self.reset()
        self.parentWidget().job(
            "text_preview",
            lambda data: self.received(request_id, options, data),
            "Rendering text preview",
            index=self.target.index,
            rects=self.target.rects(),
            **options,
        )

    def finish_request(self):
        self.pending = False
        self.field.setEnabled(True)
        if not self.reflow:
            self.spacing.setEnabled(True)
        self.consent.setEnabled(True)
        self.parentWidget().notify("Review the replacement before applying it.")
        self.reset()

    def failed(self, message):
        if not self.closed and self.pending:
            self.finish_request()
            self.status.setText(message[:240] or "Preview failed. Try another value.")
            self.field.setFocus()

    def received(self, request_id, options, data):
        if self.closed or not self.pending or request_id != self.request_id:
            return
        if not isinstance(data, dict):
            self.failed("Invalid preview response.")
            return
        if "error" in data:
            self.failed(str(data["error"]))
            return
        self.finish_request()
        if not self.current() or options != self.options() or not self.preview.isEnabled():
            return
        try:
            actual = points(data["size"])
            spacing = spacing_text(data["spacing"])
            if data["spacing"] != options.get("spacing", self.source_spacing):
                raise ValueError("Unexpected preview spacing")
            if self.reflow:
                used = data["lines"]
                if (
                    type(used) is not int
                    or not 1 <= used <= self.lines
                    or data["size"] != self.source_points
                ):
                    raise ValueError("Unexpected paragraph fit")
            if "spacing" not in options:
                spacing = self.original_spacing
            image = data["image"]
            if data["font"] != self.font_name or not isinstance(image, QImage) or image.isNull():
                raise ValueError("Unexpected preview")
        except (KeyError, TypeError, ValueError, OverflowError):
            self.status.setText("The preview could not be verified. Reopen Replace text.")
            return
        self.crop.display(image)
        detail = f"Page detail   ·   {self.font_name}   ·   {actual}"
        description = f"{options['value']} in {self.font_name} at {actual}"
        if self.reflow:
            count = f"{used} of {self.lines} lines"
            detail += f"   ·   {count}"
            description += f", {count}"
            self.status.setText("Review the line breaks before applying.")
        else:
            if data["spacing"] or "spacing" in options:
                detail += f"   ·   {spacing} pt spacing"
            description += f", character spacing {spacing} pt"
            self.status.setText(
                "Size adjusted to fit." if actual != self.source_size else "Original size retained."
            )
        self.fit.setText(detail)
        self.crop.setAccessibleDescription(description)
        self.approved = options
        self.go.setAccessibleDescription(self.crop.accessibleDescription())
        self.preview.setEnabled(False)
        self.go.setEnabled(True)
        self.go.setFocus()

    def accept(self):
        if self.closed or self.pending or not self.approved or not self.current():
            return
        if self.approved != self.options() or (self.required and not self.consent.isChecked()):
            return
        window = self.parentWidget()
        options = self.approved
        super().accept()
        window.edit("replace", rects=self.target.rects(), **options)

    def done(self, result):
        self.closed = True
        window = self.parentWidget()
        if result == QDialog.DialogCode.Rejected and not window.bridge.dead:
            if self.pending:
                window.cancel_job()
            window.notify("Text replacement cancelled.")
        super().done(result)


def start(window):
    target = Target.capture(window)
    if not target:
        return

    def ready(info):
        if target != Target.capture(window):
            window.notify("The selection changed. Select the text again.")
            return
        try:
            dialog = TextChoice(window, target, info)
        except (KeyError, TypeError, ValueError, OverflowError):
            window.notify("Could not verify the selected font and colour.")
            return
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()
        window.notify("Review the replacement before applying it.")

    window.job(
        "text_info", ready, "Reading selected text", index=target.index, rects=target.rects()
    )
