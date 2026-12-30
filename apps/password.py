"""One explicit password prompt for a read-only original."""

from html import escape
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)
from shiboken6 import isValid

from core.password_open import valid

from .text_choice import label


class PasswordDialog(QDialog):
    def __init__(self, parent, path, retry):
        super().__init__(parent)
        self.setWindowTitle("Open protected PDF")
        self.setFixedWidth(444)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(9)
        layout.addWidget(label("Enter the PDF password", "dialogHeading"))
        absolute = Path(path).absolute()
        full = str(absolute)
        # Qt auto-detects rich text in tooltips. Keep any markup-like names literal.
        tip = full if "<" not in full else f"<qt>{escape(full)}</qt>"
        identity = QVBoxLayout()
        identity.setSpacing(2)
        layout.addLayout(identity)
        for text, accessible in ((absolute.name, absolute.name), (str(absolute.parent), full)):
            line = label("", "subtitle")
            line.setWordWrap(False)
            identity.addWidget(line)
            line.ensurePolished()
            line.setText(line.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 400))
            line.setAccessibleName(accessible)
            line.setToolTip(tip)
        if retry:
            layout.addWidget(label("That password didn’t open this PDF. Try again.", "inkNotice"))

        title = label("Password")
        layout.addWidget(title)
        self.field = QLineEdit()
        self.field.setAccessibleName("Password")
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.setStyleSheet("QLineEdit { lineedit-password-mask-delay: 0; }")
        hints = Qt.InputMethodHint
        self.field.setInputMethodHints(
            hints.ImhHiddenText
            | hints.ImhSensitiveData
            | hints.ImhNoPredictiveText
            | hints.ImhNoAutoUppercase
        )
        title.setBuddy(self.field)
        layout.addWidget(self.field)
        self.note = label("", "subtitle")
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        buttons.addWidget(self.cancel)
        self.open_button = QPushButton("Open")
        self.open_button.setObjectName("primary")
        self.open_button.setDefault(True)
        self.open_button.clicked.connect(self.accept)
        buttons.addWidget(self.open_button)
        layout.addLayout(buttons)
        self.field.textChanged.connect(self._check)
        self._check()
        self.field.setFocus()

    def value(self):
        # PySide can omit unpaired UTF-16 surrogates when converting QString to
        # str. The password mask has one character per original UTF-16 unit.
        text = self.field.text()
        if (
            self.field.echoMode() == QLineEdit.EchoMode.Password
            and valid(text)
            and len(text.encode("utf-16-le")) == 2 * len(self.field.displayText())
        ):
            return text
        return None

    def _check(self):
        # A QLineEdit maxLength would silently submit a prefix on paste.
        ok = self.value() is not None
        self.open_button.setEnabled(ok)
        if ok or not self.field.displayText():
            message = "Read only. Your password won’t be saved."
        else:
            message = "Use valid text up to 127 UTF-8 bytes without line breaks or null characters."
        self.note.setText(message)
        self.field.setAccessibleDescription(message)

    def accept(self):
        if self.value() is not None:
            super().accept()


def ask(parent, path, retry: bool) -> str | None:
    """Return exactly what was entered, then discard the Qt field and undo history."""
    dialog = PasswordDialog(parent, path, retry)
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted and isValid(dialog.field):
            return dialog.value()
        return None
    finally:
        # Closing the owning tab during exec() can already have destroyed the dialog.
        if isValid(dialog.field):
            dialog.field.setText("")
        if isValid(dialog):
            dialog.deleteLater()
