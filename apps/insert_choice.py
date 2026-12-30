"""Review an incoming interval and its position before changing the working PDF."""

from pathlib import Path

from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QVBoxLayout
from shiboken6 import isValid

from .extract_choice import button, label
from .number_pages import _target
from .theme import FocusDialog


class InsertChoice(FocusDialog):
    def __init__(self, window, path, count):
        super().__init__(window)
        self.setWindowTitle("Insert pages from PDF")
        self.resize(510, 330)
        self.count = count
        self.base = window.state["count"]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(9)
        layout.addWidget(label("Insert pages from PDF", "dialogHeading"))
        source = QLineEdit(str(path))
        source.setReadOnly(True)
        source.setAccessibleName("Source PDF")
        source.setCursorPosition(len(str(path)))
        layout.addWidget(source)

        def field(row, name, value):
            control = QLineEdit(str(value))
            control.setAccessibleName(name)
            control.textChanged.connect(self.refresh)
            row.addWidget(control)
            return control

        incoming = QHBoxLayout()
        incoming.addWidget(label("From page"))
        self.first = field(incoming, "First source page", 1)
        incoming.addWidget(label("through"))
        self.last = field(incoming, "Last source page", count)
        incoming.addWidget(label(f"of {count:,}"))
        layout.addLayout(incoming)
        destination = QHBoxLayout()
        self.side = QComboBox()
        self.side.addItems(["After page", "Before page", "At the beginning", "At the end"])
        self.side.setAccessibleName("Insert position")
        destination.addWidget(self.side)
        self.position = field(destination, "Destination page", window.index + 1)
        destination.addWidget(label(f"of {self.base:,}"))
        layout.addLayout(destination)
        self.status = label("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        warning = label(
            "Hidden data may remain in copied pages. Keep both original PDFs unchanged for undo and recovery."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        controls = QHBoxLayout()
        controls.addStretch()
        cancel = button("Cancel", "tool")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        controls.addWidget(cancel)
        self.go = button("Insert pages", "primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        controls.addWidget(self.go)
        layout.addLayout(controls)
        self.side.currentIndexChanged.connect(self.refresh)
        self.first.setFocus()
        self.first.selectAll()
        self.refresh()

    def refresh(self):
        def number(control):
            value = control.text().strip()
            return int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 else 0

        self.selection = None
        first, last = number(self.first), number(self.last)
        mode = self.side.currentIndex()
        self.position.setEnabled(mode < 2)
        page = number(self.position)
        if not 1 <= first <= last <= self.count:
            message = f"Choose source pages in order from 1 to {self.count:,}."
        elif mode < 2 and not 1 <= page <= self.base:
            message = f"Choose a destination page from 1 to {self.base:,}."
        else:
            at = (page, page - 1, 0, self.base)[mode]
            size = last - first + 1
            span = f"Page {at + 1:,}" if size == 1 else f"Pages {at + 1:,}\u2013{at + size:,}"
            message = f"{span} in the updated PDF   \u00b7   {self.base + size:,} pages total"
            self.selection = dict(first=first - 1, last=last, at=at, base_count=self.base)
        self.status.setText(message)
        self.status.setAccessibleName(message)
        self.go.setEnabled(self.selection is not None)

    def accept(self):
        self.refresh()
        if self.selection:
            super().accept()


def start(window):
    target = _target(window)
    if target is None or window.state.get("numbered"):
        return
    path, _ = QFileDialog.getOpenFileName(
        window, "Insert pages from PDF", str(window.path.parent), "PDF files (*.pdf)"
    )
    if not path or _target(window) != target:
        return

    def inspected(info):
        if _target(window) != target:
            return
        count = info.get("source_count") if isinstance(info, dict) else None
        stamp = info.get("stamp") if isinstance(info, dict) else None
        if (
            type(count) is not int
            or count < 1
            or type(stamp) not in (tuple, list)
            or len(stamp) != 4
            or any(type(n) is not int for n in stamp)
        ):
            window.notify("Unable to verify the PDF. Choose it again.")
            return
        dialog = InsertChoice(window, Path(path), count)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or not isValid(dialog):
                return
            selection = dialog.selection
        finally:
            if isValid(dialog):
                dialog.deleteLater()
        if selection and _target(window) == target:
            window.edit("insert_pdf", path=path, source_count=count, stamp=stamp, **selection)

    window.job(
        "insert_info",
        inspected,
        "Reading PDF to insert",
        path=path,
        revision=window.state["revision"],
    )
