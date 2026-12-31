"""Review document-wide layer defaults on the active page."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from .theme import FocusDialog
from .vectors import identity


class VisibilityDialog(FocusDialog):
    def __init__(self, window, data):
        super().__init__(window)
        self.setWindowTitle("Layer visibility")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.target = identity(window)
        self.token = data["token"]
        self.pending = False
        self.approved = None
        self.original = data["image"]
        layout = QVBoxLayout(self)
        note = QLabel(
            f"Preview page {window.index + 1}. Changes affect all pages. Hidden content stays in the PDF and may still print or be extracted."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        layout.addLayout(row)
        # Qt's accessible Toggle action on a checkable list item changes
        # selection without touching CheckStateRole. Use actual checkboxes.
        self.layers = QScrollArea()
        self.layers.setAccessibleName("Visible layers")
        self.layers.setWidgetResizable(True)
        self.layers.setMinimumWidth(240)
        self.layers.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        panel = QWidget()
        choices = QVBoxLayout(panel)
        self.checks = []
        for r in data["rows"]:
            check = QCheckBox(r["name"].replace("&", "&&"))
            check.setAccessibleName(r["name"])
            check.setToolTip(r["name"])
            check.setChecked(r["visible"])
            choices.addWidget(check)
            self.checks.append(check)
        choices.addStretch()
        self.layers.setWidget(panel)
        row.addWidget(self.layers)
        self.initial = self.values()
        self.image = QLabel()
        self.image.setFixedSize(390, 400)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.image)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.preview = QPushButton("Preview")
        self.go = QPushButton("Apply to document")
        cancel = QPushButton("Cancel")
        for button, slot in (
            (self.preview, self.render),
            (self.go, self.accept),
            (cancel, self.reject),
        ):
            buttons.addWidget(button)
            button.clicked.connect(slot)
        for check in self.checks:
            check.toggled.connect(self.reset)
        self.checks[0].setFocus()
        self.reset()

    def values(self):
        return [check.isChecked() for check in self.checks]

    def display(self, image):
        self.image.setPixmap(
            QPixmap.fromImage(image).scaled(
                self.image.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def reset(self):
        self.approved = None
        self.display(self.original)
        self.go.setEnabled(False)
        self.preview.setEnabled(not self.pending and self.values() != self.initial)
        self.status.setText("Original page. Check layers to show them, then preview.")

    def current(self):
        w = self.parentWidget()
        return (
            identity(w) == self.target
            and w.ready
            and not w.busy
            and not w.state.get("reason")
            and not w.bridge.dead
            and not w.bridge.stopping
            and not w.print_job
        )

    def render(self):
        if self.pending or not self.current() or self.values() == self.initial:
            return
        w = self.parentWidget()
        options = dict(token=self.token, visible=self.values())
        self.pending = True
        self.reset()
        self.layers.setEnabled(False)
        self.status.setText("Preparing preview…")

        def ready(data):
            if not isValid(self) or not self.pending:
                return
            self.pending = False
            self.layers.setEnabled(True)
            self.reset()
            if not self.current() or self.values() != options["visible"]:
                self.status.setText("The document or selection changed. Review again.")
            elif data.get("token") != self.token or not data.get("image"):
                self.status.setText(data.get("error", "Preview unavailable."))
            else:
                self.display(data["image"])
                self.approved = options
                self.preview.setEnabled(False)
                self.go.setEnabled(True)
                self.status.setText(
                    "Preview of the new default view. Print settings are unchanged."
                )

        w.job("visibility", ready, "Reviewing layers", index=w.index, change=options)

    def accept(self):
        if self.approved and self.current() and self.values() == self.approved["visible"]:
            w = self.parentWidget()
            options = self.approved
            super().accept()
            w.edit("visibility", **options)

    def reject(self):
        if self.pending:
            self.pending = False
            self.parentWidget().cancel_job()
        super().reject()


def start(window):
    if not window.editor or window.busy or not window.ready or window.state.get("reason"):
        return
    target = identity(window)

    def ready(data):
        if target != identity(window):
            window.notify("The document changed. Review layers again.")
        elif "error" in data:
            window.notify(data["error"])
        else:
            VisibilityDialog(window, data).open()
            window.notify("Review default layer visibility.")

    window.job("visibility", ready, "Reading PDF layers", index=window.index)
