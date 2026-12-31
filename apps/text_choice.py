"""Preview a real replacement in the PDF worker before applying the edit."""

import re
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTextEdit,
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
        self.source_pairs = info.get("kerning", [])
        if not isinstance(self.source_pairs, list) or (self.reflow and self.source_pairs):
            raise ValueError("Invalid source kerning")
        self.pairs = {}
        for index, amount in self.source_pairs:
            if type(index) is not int or not 0 < index < len(self.original) or index in self.pairs:
                raise ValueError("Invalid kerning position")
            self.pairs[index] = spacing_text(amount)
        self.pair_index = None
        self.leading = None
        self.source_leading = info.get("leading")
        if self.source_leading is not None and (
            not self.reflow
            or type(self.source_leading) not in (int, float)
            or not 1.05 * self.source_points <= self.source_leading <= 2.25 * self.source_points
        ):
            raise ValueError("Invalid line height")
        self.source_alignment = info.get("alignment", "left")
        if self.source_alignment not in ("left", "center", "right"):
            raise ValueError("Invalid paragraph alignment")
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
        # Multiple link destinations can otherwise push Preview off the screen.
        if (
            self.reflow
            and note
            and (
                len(note) > 200
                or self.fontMetrics().horizontalAdvance(note) > 2 * (self.width() - 40)
            )
        ):
            self.note = QTextEdit()
            self.note.setPlainText(note)
            self.note.setReadOnly(True)
            self.note.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByKeyboard
                | Qt.TextInteractionFlag.TextSelectableByMouse
            )
            self.note.setAccessibleName("Paragraph editing instructions")
            self.note.setTabChangesFocus(True)
            self.note.setFixedHeight(3 * self.note.fontMetrics().lineSpacing() + 16)
        else:
            self.note = label(note, "subtitle")
        layout.addWidget(self.note)
        self.note.setVisible(bool(note))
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
            self.pair_gap.installEventFilter(self)
            self.clear_pairs.installEventFilter(self)
            self.field.textChanged.connect(self.clear_kerning)
            self.field.cursorPositionChanged.connect(self.select_pair)
            self.field.selectionChanged.connect(self.select_pair)
            self.pair_gap.textChanged.connect(self.adjust_pair)
            self.select_pair()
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
        self.alignment = QComboBox()
        self.alignment.setAccessibleName("Paragraph alignment")
        self.alignment.setToolTip(
            "Align within the widest selected line. Unchanged text keeps its line breaks."
        )
        for name in ("Left", "Center", "Right"):
            self.alignment.addItem(name, name.lower())
        self.alignment.setCurrentIndex(self.alignment.findData(self.source_alignment))
        self.alignment.currentIndexChanged.connect(self.reset)
        row.addWidget(self.alignment)
        if self.source_leading is not None:
            self.original_leading = spacing_text(round(self.source_leading, 6))
            self.leading = QLineEdit(self.original_leading)
            self.leading.setFixedWidth(80)
            self.leading.setAccessibleName("Line height in points")
            hint = f"Baseline distance in points. Original {self.original_leading}. Press Enter to preview."
            self.leading.setToolTip(hint)
            self.leading.setAccessibleDescription(hint)
            self.leading.textChanged.connect(self.reset)
            self.leading.installEventFilter(self)
            row.addWidget(label("Line height (pt)"))
            row.addWidget(self.leading)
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
        self.pair_name = label("")
        self.pair_name.setTextFormat(Qt.TextFormat.PlainText)
        self.pair_gap = QLineEdit()
        self.pair_gap.setFixedWidth(96)
        self.pair_gap.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.pair_gap.setToolTip(
            "Adjust one gap in points. Negative values bring letters closer. Editing the wording clears all pairs."
        )
        self.clear_pairs = QPushButton("Clear")
        self.clear_pairs.setAccessibleName("Clear all kerning adjustments")
        self.clear_pairs.clicked.connect(self.clear_kerning)
        fields.addWidget(self.pair_name, 2, 0)
        fields.addWidget(self.pair_gap, 2, 1)
        fields.addWidget(self.clear_pairs, 2, 2)
        layout.addLayout(fields)

    def select_pair(self):
        value = self.field.text()
        index = self.field.cursorPosition()
        if self.field.hasSelectedText():
            index = self.field.selectionStart() + 1 if len(self.field.selectedText()) == 2 else 0
        # Qt indexes UTF-16 units. A non-BMP string cannot be encoded in a
        # supported single-byte PDF font, so never guess its pair position.
        if (
            not 0 < index < len(value)
            or any(c.isspace() for c in value[index - 1 : index + 1])
            or not value.isascii()
            and any(ord(c) > 65535 for c in value)
        ):
            index = None
        self.pair_index = index
        self.pair_gap.blockSignals(True)
        self.pair_gap.setText(self.pairs.get(index, "0") if index else "")
        self.pair_gap.blockSignals(False)
        self.pair_gap.setEnabled(bool(index) and not self.pending)
        self.pair_label()

    def pair_label(self):
        index = self.pair_index
        if index:
            pair = self.field.text()[index - 1 : index + 1]
            self.pair_gap.setAccessibleName(
                f"Kerning in points between {pair[0]} and {pair[1]} at {index}"
            )
            self.pair_name.setText(
                f"Kerning (pt)   {pair[0]} | {pair[1]}    ·    {len(self.pairs)} set"
            )
        else:
            self.pair_gap.setAccessibleName("Kerning in points")
            self.pair_name.setText(
                f"Place cursor between letters to kern   ·   {len(self.pairs)} set"
            )

    def clear_kerning(self):
        self.pairs.clear()
        self.select_pair()
        self.reset()

    def adjust_pair(self, raw):
        if self.pair_index is None:
            return
        self.pairs[self.pair_index] = raw
        if self.pair_amount(raw) == 0:
            del self.pairs[self.pair_index]
        self.reset()
        self.pair_label()

    @staticmethod
    def pair_amount(raw):
        raw = raw.strip().replace(",", ".")
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", raw):
            return None
        return float(raw)

    def kerning(self):
        return [[i, self.pair_amount(raw)] for i, raw in sorted(self.pairs.items())]

    def eventFilter(self, widget, event):
        # Holding Enter on Preview must never also press Cancel or Apply when
        # the asynchronous response moves focus to a different button.
        if event.type() == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            if event.isAutoRepeat():
                return True
            if self.reflow and widget in (self.field, self.leading):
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

    def leading_value(self):
        if self.leading is None:
            return None
        raw = self.leading.text().strip().replace(",", ".")
        if not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", raw):
            return None
        value = float(raw)
        if value == float(self.original_leading):
            return self.source_leading
        return value

    def options(self):
        result = dict(
            value=self.value(), allow_substitute=self.required and self.consent.isChecked()
        )
        spacing = self.spacing_value()
        if spacing != self.source_spacing:
            result["spacing"] = spacing
        if self.reflow and (self.source_alignment != "left" or self.alignment.currentIndex()):
            result["alignment"] = self.alignment.currentData()
        if self.pairs:
            result["kerning"] = self.kerning()
        leading = self.leading_value()
        if leading != self.source_leading:
            result["leading"] = leading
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
            self.clear_pairs.setEnabled(not self.pending and bool(self.pairs))
            self.pair_gap.setEnabled(not self.pending and self.pair_index is not None)
        leading = self.leading_value()
        styled = self.reflow and (
            self.alignment.currentData() != self.source_alignment or leading != self.source_leading
        )
        low, high = 1.05 * self.source_points, 2.25 * self.source_points
        if self.pending:
            message = "Preparing preview…"
        elif self.leading is not None and (leading is None or not low <= leading <= high):
            message = f"Enter a line height from {low:g} to {high:g} pt."
        elif self.reflow and value == self.original and not styled:
            message = "Change the wording, alignment or line height to preview it."
        elif self.reflow and (not value.strip() or not value.isprintable() or "  " in value):
            message = "Use one paragraph with single spaces between words."
        elif spacing is None or abs(spacing) > self.limit + 1e-9:
            message = f"Enter spacing from −{self.limit:g} to {self.limit:g} pt."
        elif any(
            delta is None or abs(delta) > self.limit or abs(delta + spacing) > self.limit
            for _, delta in self.kerning()
        ):
            message = f"Keep kerning and combined spacing within ±{self.limit:g} pt."
        elif (
            value == self.original
            and spacing == self.source_spacing
            and not styled
            and self.kerning() == self.source_pairs
        ):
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
        if self.reflow:
            self.alignment.setEnabled(not self.pending)
            if self.leading is not None:
                self.leading.setEnabled(not self.pending)
        else:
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
        if self.reflow:
            self.alignment.setEnabled(not self.pending)
            if self.leading is not None:
                self.leading.setEnabled(not self.pending)
        else:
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
            if data.get("kerning") != options.get("kerning"):
                raise ValueError("Unexpected pair kerning")
            if data["spacing"] != options.get("spacing", self.source_spacing):
                raise ValueError("Unexpected preview spacing")
            if self.reflow:
                if data.get("alignment") != options.get("alignment"):
                    raise ValueError("Unexpected paragraph alignment")
                if data.get("leading") != options.get("leading"):
                    raise ValueError("Unexpected line height")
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
            if "alignment" in options:
                count += f"   ·   {self.alignment.currentText()} aligned"
            if "leading" in options:
                count += f"   ·   {options['leading']:g} pt line height"
            detail += f"   ·   {count}"
            description += f", {count}"
            self.status.setText(
                "Review the baselines and surrounding artwork."
                if "leading" in options
                else "Review the line breaks before applying."
            )
        else:
            if data["spacing"] or "spacing" in options:
                detail += f"   ·   {spacing} pt spacing"
            description += f", character spacing {spacing} pt"
            if self.pairs:
                detail += f"   ·   {len(self.pairs)} kerned"
                description += ", kerning " + ", ".join(
                    f"after character {i} {v:g} pt" for i, v in self.kerning()
                )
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
