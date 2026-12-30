"""Add a PDF mark and an optional plain-text comment to the current selection."""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QInputMethodEvent, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from core.markup import check_comment

from .mark_draft import DraftDialog
from .text_choice import Target, label


def sample(mark, dark):
    """The written colour and style remain visible without the sample."""
    pix = QPixmap(72, 60)
    pix.setDevicePixelRatio(3)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    font = p.font()
    font.setPixelSize(15)
    font.setBold(True)
    p.setFont(font)
    if mark == "highlight":
        p.fillRect(2, 2, 20, 16, QColor("#f8ca52"))
    p.setPen(QColor("#e2e8ed" if dark and mark != "highlight" else "#23364a"))
    p.drawText(0, 0, 24, 18, Qt.AlignmentFlag.AlignCenter, "A")
    if mark == "underline":
        p.fillRect(2, 17, 20, 2, QColor("#3785e3"))
    elif mark == "strikeout":
        p.fillRect(2, 9, 20, 2, QColor("#ec5353"))
    p.end()
    return QIcon(pix)


class Comment(QPlainTextEdit):
    rejected = Signal(str)

    @staticmethod
    def _break_error(text):
        # QTextDocument turns bare CR, paragraph separators and its two
        # internal frame delimiters into indistinguishable block breaks.
        text = text.replace("\r\n", "\n")
        if any(char in text for char in "\r\u2029\ufdd0\ufdd1"):
            try:
                check_comment(text)
            except ValueError as error:
                return str(error)
        return ""

    def insertFromMimeData(self, source):
        text = source.text()
        if error := self._break_error(text):
            self.rejected.emit(error)
        else:
            self.insertPlainText(text)

    def inputMethodEvent(self, event):
        if not self.isReadOnly() and (error := self._break_error(event.commitString())):
            # Clear the temporary composition without committing its replacement.
            super().inputMethodEvent(QInputMethodEvent())
            self.rejected.emit(error)
            event.accept()
            return
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if (
            not self.isReadOnly()
            and event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and (error := self._break_error(event.text()))
        ):
            self.rejected.emit(error)
            event.accept()
            return
        super().keyPressEvent(event)

    def value(self):
        # Unlike toPlainText(), this preserves NBSP and Unicode line separators.
        return self.document().toRawText().replace("\u2029", "\n")


class MarkDialog(DraftDialog):
    def __init__(self, window, target):
        super().__init__(window)
        self.target = target
        self.closed = False
        self.setWindowTitle("Mark text")
        area = window.screen().availableGeometry()
        # Leave room for a two-line excerpt and validation feedback together.
        self.setMinimumSize(420, 350)
        self.resize(min(490, area.width() - 36), self.minimumHeight())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(9)
        layout.addWidget(label(f"Mark text on page {target.index + 1:,}", "dialogHeading"))
        # Only a short, plain excerpt is needed, even for Select all.
        text = " ".join(w[4][:160] for w in target.words[:24])
        if len(target.words) > 24 or any(len(w[4]) > 160 for w in target.words[:24]):
            text += "…"
        text = " ".join(text.split())
        excerpt = self.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideRight, self.width() - 68
        )
        self.excerpt = label(f"“{excerpt}”", "subtitle")
        layout.addWidget(self.excerpt)

        row = QHBoxLayout()
        title = label("Text mark")
        self.mark = QComboBox()
        self.mark.setAccessibleName(title.text())
        title.setBuddy(self.mark)
        self.mark.setIconSize(QSize(24, 20))
        self.mark.setStyleSheet("QComboBox:focus {border-color:#18ac9d;}")
        for key, caption in (
            ("underline", "Underline   ·   Blue"),
            ("highlight", "Highlight   ·   Gold"),
            ("strikeout", "Strikethrough   ·   Red"),
        ):
            self.mark.addItem(sample(key, window.dark), caption, key)
        row.addWidget(title)
        row.addSpacing(6)
        row.addWidget(self.mark, 1)
        layout.addLayout(row)

        title = label("Comment (optional)")
        layout.addWidget(title)
        self.comment = Comment()
        title.setBuddy(self.comment)
        self.comment.setAccessibleName("Comment")
        self.comment.setPlaceholderText("Add a note for other readers…")
        self.comment.setTabChangesFocus(True)
        self.comment.setMinimumHeight(3 * self.fontMetrics().lineSpacing() + 22)
        edge = "#647a8a" if window.dark else "#a7b6c1"
        self.comment.setStyleSheet(
            f"QPlainTextEdit {{border:1px solid {edge}; border-radius:5px; padding:5px;}}"
            "QPlainTextEdit:focus {border-color:#18ac9d;}"
        )
        layout.addWidget(self.comment, 1)
        self.error = label("")
        self.error.setStyleSheet("color:" + ("#ffb0a5" if window.dark else "#a4231c"))
        layout.addWidget(self.error)

        row = QHBoxLayout()
        row.addWidget(label("Use Save copy to keep your changes.", "subtitle"), 1)
        self.go = QPushButton("Apply")
        self.go.setObjectName("primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        row.addWidget(self.go)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        row.addWidget(self.cancel)
        layout.addLayout(row)
        self.comment.textChanged.connect(self.validate)
        self.comment.rejected.connect(self.show_error)
        window.bridge.fatal.connect(self.expire)
        self.validate()
        self.mark.setFocus()

    def show_error(self, message):
        self.error.setText(message)
        self.error.setVisible(bool(message))
        self.comment.setAccessibleDescription(
            message or "Optional plain text. Enter starts a new line. Tab moves to Apply."
        )
        self.go.setEnabled(not message)

    def validate(self):
        try:
            check_comment(self.comment.value())
        except ValueError as error:
            self.show_error(str(error))
        else:
            self.show_error("")

    def accept(self):
        if self.closed or not self.go.isEnabled():
            return
        self.validate()
        if not self.go.isEnabled():
            return
        window = self.parentWidget()
        if self.target != Target.capture(window):
            self.expire()
            window.notify("The selection changed. Select the text again.")
            return
        mark = self.mark.currentData()
        value = self.comment.value()
        self.submit(
            "markup", self.error, (self.mark,), rects=self.target.rects(), mark=mark, comment=value
        )

    def expire(self):
        if not self.comment.value():
            self.reject()
            return
        self.mark.setEnabled(False)
        self.comment.setReadOnly(True)
        self.show_error("The page is no longer available. Copy your draft before closing.")


def start(window):
    target = Target.capture(window)
    if target is None:
        return
    dialog = MarkDialog(window, target)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.open()
