"""Preview the current page before applying a background to a range."""

from PySide6.QtWidgets import QCheckBox, QLineEdit, QSpinBox

from .paint_preview import PaintPreview


class BackgroundDialog(PaintPreview):
    kind = "background"
    title = "Page background"

    def note(self, w):
        return f"Preview page {w.index + 1}. Color goes behind existing content. Opaque scans may cover it. Applying replaces a previous XpeditePdf background at the start of each page."

    def summary(self, w, options):
        return f"Preview of page {w.index + 1}. Apply affects pages {options['first'] + 1}–{options['last']}."

    def controls(self, fields, w):
        self.color = QLineEdit("#FFF0C2")
        fields.addRow("&Color (#RRGGBB)", self.color)
        self.opacity = QSpinBox()
        self.opacity.setRange(1, 100)
        self.opacity.setValue(60)
        self.opacity.setSuffix("%")
        fields.addRow("&Opacity", self.opacity)
        self.first, self.last = QSpinBox(), QSpinBox()
        self.first.setRange(1, w.index + 1)
        self.last.setRange(w.index + 1, w.state["count"])
        self.first.setValue(w.index + 1)
        fields.addRow("&First page", self.first)
        fields.addRow("&Last page", self.last)
        self.remove = QCheckBox("Remove background")
        fields.addRow(self.remove)

    def connect_fields(self):
        self.color.textChanged.connect(self.reset)
        for field in (self.first, self.last, self.opacity):
            field.valueChanged.connect(self.reset)
        self.remove.toggled.connect(self.reset)

    def options(self):
        remove = self.remove.isChecked()
        return dict(
            first=self.first.value() - 1,
            last=self.last.value(),
            color="#FFFFFF" if remove else self.color.text().strip(),
            opacity=self.opacity.value(),
            remove=remove,
        )

    def reset(self):
        self.approved = None
        self.go.setEnabled(False)
        self.color.setEnabled(not self.remove.isChecked())
        self.opacity.setEnabled(not self.remove.isChecked())
        self.image.setText("Preview pending" if self.pending else "Select Preview")
        self.status.setText("Review the current page before applying to the selected range.")


def start(window):
    if window.editor and not window.busy and window.ready and not window.state.get("reason"):
        BackgroundDialog(window).open()
