"""Choose one inclusive interval for page reversal, extraction or document export."""

import re

from PySide6.QtCore import QEvent, QRectF, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from .theme import icon


def label(text, key=""):
    value = QLabel(text)
    value.setTextFormat(Qt.TextFormat.PlainText)
    value.setObjectName(key)
    return value


class Preset(QPushButton):
    def event(self, event):
        # Qt's normal mnemonic starts a delayed click. An immediate Enter
        # can otherwise accept the old interval, even the entire document.
        if event.type() == QEvent.Type.Shortcut and not event.isAmbiguous():
            self.click()
            return True
        return super().event(event)


def button(title, role):
    control = Preset(title) if role == "languageChoice" else QPushButton(title)
    control.setObjectName(role)
    control.setAccessibleName(title.replace("&", ""))
    control.setCursor(Qt.CursorShape.PointingHandCursor)
    return control


class PagePreview(QWidget):
    """A page strip for short documents, a proportional strip for long ones."""

    def __init__(self, count, dark):
        super().__init__()
        self.total = count
        self.chosen = None
        self.edge = QColor("#607687" if dark else "#b5c5d0")
        self.face = QColor("#263847" if dark else "#f4f7fa")
        self.ink = QColor("#ccd9e4" if dark else "#486477")
        self.active = QColor("#08796f")
        self.track = QColor("#38b9a7") if dark else self.active
        self.setFixedHeight(44)
        self.setAccessibleName("Selected page positions")

    def set_pages(self, pages):
        self.chosen = pages
        self.setAccessibleDescription(
            f"Pages {pages[0]} through {pages[1]} of {self.total}."
            if pages
            else "Enter a valid page range."
        )
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            first, last = self.chosen or (0, 0)
            width = self.width()
            if self.total <= min(12, width // 34):
                gap = min(12, (width - 28 * self.total) / max(1, self.total - 1))
                extent = 28 * self.total + gap * (self.total - 1)
                for number in range(1, self.total + 1):
                    selected = first <= number <= last
                    x = (width - extent) / 2 + (number - 1) * (28 + gap)
                    rect = QRectF(x, 4, 28, 36)
                    painter.setPen(QPen(self.active if selected else self.edge, 1))
                    painter.setBrush(self.active if selected else self.face)
                    painter.drawRoundedRect(rect, 3, 3)
                    painter.setPen(Qt.GlobalColor.white if selected else self.ink)
                    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(number))
                return

            # O(1) painting even when a single selected page spans less than one pixel.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.face)
            painter.drawRoundedRect(QRectF(0, 6, width, 8), 4, 4)
            if self.chosen:
                start = min(width - 4, width * (first - 1) / self.total)
                stop = min(width, max(start + 4, width * last / self.total))
                painter.setBrush(self.track)
                painter.drawRoundedRect(QRectF(start, 6, stop - start, 8), 3, 3)
            painter.setPen(self.ink)
            area = QRectF(0, 18, width, 24)
            center = Qt.AlignmentFlag.AlignVCenter
            painter.drawText(area, center | Qt.AlignmentFlag.AlignLeft, "1")
            painter.drawText(area, center | Qt.AlignmentFlag.AlignRight, f"{self.total:,}")


class ExtractChoice(QDialog):
    def __init__(self, window, *, fmt="pdf"):
        super().__init__(window)
        slides = fmt in ("pptx", "odp")
        reflow = fmt in ("epub", "html")
        word = slides or reflow or fmt in ("docx", "odt")
        markdown = fmt == "md"
        self.reversing = fmt == "reverse"
        titles = {"reverse": "Reverse pages", "docx": "Export to Word", "md": "Export to Markdown"}
        titles["odt"] = "Export to OpenDocument Text"
        titles["pptx"] = "Export to PowerPoint"
        titles["odp"] = "Export to ODP"
        titles["epub"] = "Export to EPUB"
        titles["html"] = "Export to HTML"
        self.setWindowTitle(titles.get(fmt, "Extract pages"))
        self.total = window.state["count"]
        self.current_number = window.index + 1
        self.selection = None
        dark = window.dark
        available = window.screen().availableGeometry()
        compact = (word or markdown or self.reversing) and (
            available.height() < 480 or available.width() < 400
        )
        panel, emphasis, text, error = (
            ("#382f20", "#ffda96", "#f3dfbb", "#ffaf9c")
            if dark
            else ("#fff6e4", "#794b03", "#644811", "#a33426")
        )
        self.setStyleSheet(
            f"#notice {{background:{panel};border-radius:7px;}}"
            f"#notice QLabel {{background:transparent;color:{text};}}"
            f"#notice #warning {{color:{emphasis};font-weight:600;}}"
            "#selectionCount {font-weight:600;}"
            f"#rangeError {{color:{error};font-weight:600;}}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        if compact:
            layout.setContentsMargins(14, 10, 14, 10)
            layout.setSpacing(7)
        top = QHBoxLayout()
        glyph = label("")
        symbol = "files" if self.reversing else "file-output"
        glyph.setPixmap(icon(symbol, "#63d0be" if dark else "#08796f", 22).pixmap(22, 22))
        top.addWidget(glyph)
        top.addWidget(label(self.windowTitle(), "dialogHeading"), 1)
        short_header = slides or markdown or reflow or fmt == "odt"
        if not (short_header and (compact or available.width() < 480)):
            top.addWidget(label(f"Page {self.current_number:,} of {self.total:,}", "subtitle"))
        layout.addLayout(top)
        if word or markdown:
            intro = label(
                "Export UTF-8 Markdown (.md). XpeditePdf detects headings, lists, emphasis, tables and code. "
                "Images are omitted."
                if markdown
                else "Create an editable Word document (.docx).\n"
                "Choose a range with text and no invisible OCR layer.",
                "subtitle",
            )
            if fmt == "odt":
                intro.setText(
                    "Create an editable text document (.odt). Choose pages with visible text and no invisible OCR layer."
                )
            if fmt == "epub":
                intro.setText(
                    "Create one chapter per page. XpeditePdf detects headings, emphasis and tables."
                )
            if fmt == "html":
                intro.setText(
                    "Create one HTML file with a section per page, emphasis, tables and embedded previews."
                )
            if slides:
                intro.setText(
                    "Create one slide per page. Simple text, rectangles and lines are editable. Complex pages become pictures."
                )
            intro.setWordWrap(True)
            layout.addWidget(intro)

        fields = QGridLayout()
        fields.setVerticalSpacing(4)
        fields.setHorizontalSpacing(12)
        self.first = QLineEdit("1")
        self.last = QLineEdit(str(self.total))
        for col, (name, edit) in enumerate(
            (("&First page", self.first), ("&Last page", self.last))
        ):
            caption = label(name)
            caption.setBuddy(edit)
            edit.setAccessibleName(name.replace("&", ""))
            edit.setAccessibleDescription(
                f"Enter a page from 1 to {self.total}. Both endpoints are included."
            )
            edit.setInputMethodHints(Qt.InputMethodHint.ImhDigitsOnly)
            edit.textChanged.connect(self.refresh)
            fields.addWidget(caption, 0, col)
            fields.addWidget(edit, 1, col)
            fields.setColumnStretch(col, 1)
        layout.addLayout(fields)

        presets = QHBoxLayout()
        self.current = button("From &here" if self.reversing else "&Current page", "languageChoice")
        self.all_pages = button("&All pages", "languageChoice")
        if self.reversing:
            self.current.setEnabled(self.current_number < self.total)
            self.current.clicked.connect(lambda: self.set_pages(self.current_number, self.total))
        else:
            self.current.clicked.connect(
                lambda: self.set_pages(self.current_number, self.current_number)
            )
        self.all_pages.clicked.connect(lambda: self.set_pages(1, self.total))
        presets.addWidget(self.current)
        presets.addWidget(self.all_pages)
        self.status = label("", "selectionCount")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        presets.addWidget(self.status, 1)
        layout.addLayout(presets)

        self.diagram = PagePreview(self.total, dark)
        layout.addWidget(self.diagram)
        notice = QFrame()
        notice.setObjectName("notice")
        warning = QVBoxLayout(notice)
        warning.setContentsMargins(12, 9, 12, 10)
        warning.setSpacing(3)
        self.warning = label(
            "Review before sharing." if word or markdown else "Extraction cannot redact content.",
            "warning",
        )
        self.detail = label(
            "Hidden or covered text may appear. Reflow may change fonts, layout or reading "
            "order. Picture previews may repeat text. Standalone vector art is omitted."
            if word
            else "Hidden content and metadata from excluded pages can remain in the new PDF."
        )
        if slides:
            self.detail.setText(
                "Covered text can become readable. Check fonts and positions. Mixed page sizes fit a common slide."
            )
        if reflow:
            self.detail.setText(
                "Hidden or covered text may appear. Check reading order. "
                "Cropped previews may repeat text. Standalone vector art is omitted."
            )
        if markdown:
            self.detail.setText(
                "Hidden or covered text may appear. Check reading order and formatting. "
                "Only visible full HTTP(S) URLs become links."
            )
        if self.reversing:
            self.warning.setText("New page order")
            self.detail.setText(
                "Only the selected pages change position. Use Undo to restore the order "
                "or Save copy to keep it in a new PDF."
            )
        self.detail.setWordWrap(True)
        warning.addWidget(self.warning)
        warning.addWidget(self.detail)
        layout.addWidget(notice)

        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel = button("Cancel", "tool")
        self.cancel.clicked.connect(self.reject)
        self.go = button("Reverse pages" if self.reversing else "Choose file…", "primary")
        self.go.setAccessibleDescription(
            "Reverse the selected pages in this tab. The original PDF stays unchanged."
            if self.reversing
            else "Choose a new Markdown (.md) filename. Existing files are never replaced."
            if markdown
            else f"Choose a new {fmt.upper()} filename. Existing files are never replaced."
        )
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        actions.addWidget(self.cancel)
        actions.addWidget(self.go)
        layout.addLayout(actions)
        self.refresh()
        glyph.setVisible(available.width() >= 384)
        self.diagram.setVisible(available.height() >= 448 and not compact)
        width = min(484, max(320, available.width() - (24 if compact else 40)))
        self.resize(width, self.sizeHint().height())
        self.first.setFocus()
        self.first.selectAll()

    def fit_height(self):
        # QDialog uses the preferred width when it first sizes wrapped labels.
        # Recompute at the actual width so an error line never hides the notice.
        if not self.isVisible():
            return
        layout = self.layout()
        layout.invalidate()
        layout.activate()
        height = layout.totalHeightForWidth(self.width())
        if height > 0 and height != self.minimumHeight():
            self.setMinimumHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_height()

    def showEvent(self, event):
        super().showEvent(event)
        self.fit_height()

    def set_pages(self, first, last):
        with QSignalBlocker(self.first), QSignalBlocker(self.last):
            self.first.setText(str(first))
            self.last.setText(str(last))
        self.refresh()
        self.first.setFocus()
        self.first.selectAll()

    def interval(self):
        numbers = []
        for edit in (self.first, self.last):
            value = edit.text().strip()
            if not re.fullmatch(r"[0-9]{1,10}", value) or not 1 <= int(value) <= self.total:
                raise ValueError(f"Enter a page from 1 to {self.total:,}.")
            numbers.append(int(value))
        first, last = numbers
        if first > last:
            raise ValueError("First page exceeds last page.")
        if self.reversing and first == last:
            raise ValueError("Select at least two pages.")
        return first, last

    def refresh(self):
        try:
            first, last = self.interval()
        except ValueError as error:
            self.diagram.set_pages(None)
            if self.reversing:
                self.warning.setText("Check the page range.")
            self.go.setEnabled(False)
            self.status.setObjectName("rangeError")
            self.status.setText(str(error))
        else:
            self.diagram.set_pages((first, last))
            if self.reversing:
                self.warning.setText(
                    f"Page {last:,} moves to {first:,} and page {first:,} to {last:,}."
                )
            self.go.setEnabled(True)
            count = last - first + 1
            self.status.setObjectName("selectionCount")
            self.status.setText(f"{count:,} {'page' if count == 1 else 'pages'} selected")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.fit_height()

    def accept(self):
        try:
            first, last = self.interval()
        except ValueError:
            return
        self.selection = dict(first=first - 1, last=last)
        super().accept()


def revision(window):
    return window.path, window.model.epoch, window.state.get("revision"), window.index


def current(window, initial):
    """Each modal step, including the native picker, can process other events."""
    if not isValid(window):
        return False
    if window.busy or window.bridge.dead or initial != revision(window):
        window.notify("The document changed. Choose the pages again.")
        return False
    return True


def choose(window, *, fmt="pdf"):
    """Return a half-open range suitable for the export worker."""
    initial = revision(window)
    dialog = ExtractChoice(window, fmt=fmt)
    try:
        if (
            dialog.exec() == QDialog.DialogCode.Accepted
            and isValid(dialog)
            and current(window, initial)
        ):
            return dialog.selection
    finally:
        if isValid(dialog):
            dialog.deleteLater()
