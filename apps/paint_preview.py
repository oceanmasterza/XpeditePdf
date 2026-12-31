"""Require an up-to-date worker preview before accepting a paint change."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)
from shiboken6 import isValid

from .theme import FocusDialog
from .vectors import identity


class PaintPreview(FocusDialog):
    def __init__(self, w):
        super().__init__(w)
        self.setWindowTitle(self.title)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.target = identity(w)
        self.pending = False
        self.approved = None
        layout = QVBoxLayout(self)
        note = QLabel(self.note(w))
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        layout.addLayout(row)
        fields = QFormLayout()
        row.addLayout(fields)
        self.controls(fields, w)
        self.image = QLabel()
        self.image.setFixedSize(350, 360)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.image)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.preview = QPushButton("Preview")
        self.go = QPushButton("Apply")
        cancel = QPushButton("Cancel")
        for button, slot in (
            (self.preview, self.render),
            (self.go, self.accept),
            (cancel, self.reject),
        ):
            buttons.addWidget(button)
            button.clicked.connect(slot)
        self.connect_fields()
        self.reset()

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
        if self.pending or not self.current():
            return
        w = self.parentWidget()
        options = self.options()
        self.pending = True
        self.preview.setEnabled(False)
        self.reset()

        def ready(data):
            if not isValid(self) or not self.pending:
                return
            self.pending = False
            self.preview.setEnabled(True)
            self.reset()
            if not self.current() or self.options() != options:
                self.status.setText("The document or selection changed. Preview again.")
            elif not data.get("image"):
                self.status.setText(data.get("error", "Preview unavailable."))
            else:
                self.image.setPixmap(
                    QPixmap.fromImage(data["image"]).scaled(
                        self.image.size(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                self.approved = options
                self.go.setEnabled(True)
                self.status.setText(self.summary(w, options))

        w.job(self.kind, ready, "Previewing " + self.title.lower(), index=w.index, change=options)

    def accept(self):
        if self.approved and self.current() and self.options() == self.approved:
            w = self.parentWidget()
            options = self.approved
            super().accept()
            w.edit(self.kind, **options)

    def reject(self):
        if self.pending:
            self.pending = False
            self.parentWidget().cancel_job()
        super().reject()
