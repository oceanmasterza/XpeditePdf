"""Paint one direct image placement with optional alpha and blending."""

from PySide6.QtWidgets import QComboBox, QSpinBox

from core.blend_modes import MODES

from .paint_preview import PaintPreview


class ImagePaintDialog(PaintPreview):
    kind = "image_paint"
    title = "Image opacity and blending"

    def __init__(self, w, row):
        self.row = row
        super().__init__(w)

    def note(self, w):
        return f"Selected image on page {w.index + 1}. Other uses of the image stay unchanged. Transparency may reveal text and artwork underneath."

    def summary(self, w, options):
        return f"Preview of page {w.index + 1}. Check the image and the content behind it before applying."

    def controls(self, fields, w):
        self.opacity = QSpinBox()
        self.opacity.setRange(0, 100)
        self.opacity.setSpecialValueText("Keep existing")
        self.opacity.setSuffix("%")
        fields.addRow("&Opacity", self.opacity)
        self.blend = QComboBox()
        self.blend.addItem("Keep existing", None)
        for mode in MODES:
            self.blend.addItem(mode, mode)
        fields.addRow("&Blend mode", self.blend)

    def connect_fields(self):
        self.opacity.valueChanged.connect(self.reset)
        self.blend.currentIndexChanged.connect(self.reset)

    def options(self):
        opts = dict(xref=self.row.xref, occurrence=self.row.occurrence)
        if self.opacity.value():
            opts["opacity"] = self.opacity.value()
        if self.blend.currentData():
            opts["blend"] = self.blend.currentData()
        return opts

    def reset(self):
        self.go.setEnabled(False)
        self.approved = None
        self.preview.setEnabled(
            not self.pending and bool(self.opacity.value() or self.blend.currentData())
        )
        self.image.setText("Preview pending" if self.pending else "Select Preview")
        self.status.setText("Choose opacity or a blend mode, then preview.")
