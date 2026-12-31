"""Draw or adjust a local page link in displayed page coordinates."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .theme import FocusDialog
from .vectors import identity


class LinkCanvas(QWidget):
    drawn = Signal(list)

    def __init__(self, data):
        super().__init__()
        self.data = data
        self.setMinimumSize(340, 340)
        self.anchor = None
        self.slot = -1
        self.area = None
        self.setCursor(Qt.CursorShape.CrossCursor)

    def frame(self):
        w, h = self.data["size"]
        scale = min((self.width() - 12) / w, (self.height() - 12) / h)
        return QRectF(
            (self.width() - w * scale) / 2, (self.height() - h * scale) / 2, w * scale, h * scale
        ), scale

    def paintEvent(self, event):
        frame, scale = self.frame()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(frame, self.data["image"])
            p.translate(frame.topLeft())
            p.scale(scale, scale)
            for row in self.data["rows"]:
                if row["slot"] != self.slot:
                    p.setPen(QPen(QColor("#657184"), 1.5 / scale))
                    p.drawRect(QRectF(QPointF(*row["rect"][:2]), QPointF(*row["rect"][2:])))
            if self.area:
                color = QColor("#c33737" if not self.isEnabled() else "#0072cf")
                p.setPen(QPen(color, 2 / scale))
                color.setAlpha(55)
                p.setBrush(color)
                p.drawRect(QRectF(QPointF(*self.area[:2]), QPointF(*self.area[2:])))

    def mousePressEvent(self, event):
        frame, scale = self.frame()
        if event.button() == Qt.MouseButton.LeftButton and frame.contains(event.position()):
            self.anchor = (event.position() - frame.topLeft()) / scale

    def mouseMoveEvent(self, event):
        if self.anchor is not None:
            frame, scale = self.frame()
            point = (event.position() - frame.topLeft()) / scale
            box = (
                QRectF(self.anchor, point)
                .normalized()
                .intersected(QRectF(0, 0, *self.data["size"]))
            )
            if box.width() * scale >= 3 and box.height() * scale >= 3:
                self.drawn.emit(list(box.getCoords()))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self.anchor = None


class LinkDialog(FocusDialog):
    def __init__(self, w, data):
        super().__init__(w)
        self.target = identity(w)
        self.data = data
        self.setWindowTitle("Edit page links")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(840, 570)
        layout = QHBoxLayout(self)
        self.canvas = LinkCanvas(data)
        layout.addWidget(self.canvas, 1)
        panel = QWidget()
        panel.setFixedWidth(276)
        layout.addWidget(panel)
        side = QVBoxLayout(panel)
        note = QLabel(
            f"Page {w.index + 1}. Choose a link or draw a new rectangle. New links are invisible in the saved PDF. New destinations fit the whole page."
        )
        note.setWordWrap(True)
        side.addWidget(note)
        self.links = QComboBox()
        self.links.setAccessibleName("Link to edit")
        self.links.addItem("New page link")
        for i, row in enumerate(data["rows"], 1):
            self.links.addItem(f"Link {i} → page {row['target'] + 1}")
        side.addWidget(self.links)
        fields = QFormLayout()
        side.addLayout(fields)
        self.destination = QSpinBox()
        self.destination.setRange(1, w.state["count"])
        fields.addRow("&Go to page", self.destination)
        self.edges = []
        for i, label in enumerate(("&Left", "&Top", "&Right", "&Bottom")):
            field = QDoubleSpinBox()
            field.setDecimals(4)
            field.setRange(0, data["size"][i % 2])
            field.setSuffix(" pt")
            fields.addRow(label, field)
            self.edges.append(field)
            field.valueChanged.connect(self.refresh)
        self.remove = QCheckBox("Remove selected link")
        side.addWidget(self.remove)
        self.status = QLabel()
        self.status.setWordWrap(True)
        side.addWidget(self.status)
        if data["blocked"]:
            hint = QLabel(
                "Other annotations and unsupported links are excluded. Avoid overlapping them."
            )
            hint.setWordWrap(True)
            side.addWidget(hint)
        side.addStretch()
        buttons = QHBoxLayout()
        side.addLayout(buttons)
        self.go = QPushButton("Apply")
        cancel = QPushButton("Cancel")
        buttons.addWidget(self.go)
        buttons.addWidget(cancel)
        self.go.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        self.destination.valueChanged.connect(self.refresh)
        self.links.currentIndexChanged.connect(self.select)
        self.remove.toggled.connect(self.refresh)
        self.canvas.drawn.connect(self.set_area)
        self.select()

    def select(self):
        i = self.links.currentIndex()
        self.row = self.data["rows"][i - 1] if i else None
        self.canvas.slot = self.row["slot"] if i else -1
        self.remove.setChecked(False)
        self.remove.setEnabled(bool(i))
        self.destination.setValue(
            self.row["target"] + 1
            if i
            else min(self.parentWidget().index + 2, self.destination.maximum())
        )
        self.set_area(self.row["rect"] if i else [0] * 4)

    def set_area(self, area):
        for field, x in zip(self.edges, area, strict=True):
            field.blockSignals(True)
            field.setValue(x)
            field.blockSignals(False)
        self.refresh()

    def options(self):
        remove = self.remove.isChecked()
        rect = [f.value() for f in self.edges]
        if self.row and (
            remove or all(abs(a - b) < 0.0001 for a, b in zip(rect, self.row["rect"], strict=True))
        ):
            rect = self.row["rect"]
        return dict(
            slot=self.canvas.slot,
            token=self.data["token"],
            rect=rect,
            target=self.row["target"] if remove else self.destination.value() - 1,
            remove=remove,
        )

    def refresh(self):
        opts = self.options()
        remove = opts["remove"]
        rect = opts["rect"]
        valid = rect[0] < rect[2] and rect[1] < rect[3]
        for widget in [self.canvas, self.destination, *self.edges]:
            widget.setEnabled(not remove)
        self.canvas.area = rect if valid else None
        self.canvas.update()
        changed = not self.row or self.row["rect"] != rect or self.row["target"] != opts["target"]
        moved = not self.row or rect != self.row["rect"]
        overlap = (
            valid
            and moved
            and any(
                rect[0] < right and rect[1] < bottom and rect[2] > left and rect[3] > top
                for left, top, right, bottom in self.data["obstacles"]
                + [r["rect"] for r in self.data["rows"] if r["slot"] != opts["slot"]]
            )
        )
        self.go.setEnabled(valid and not overlap and (changed or remove))
        self.go.setText("Remove" if remove else "Apply")
        self.status.setText(
            "Move the rectangle away from other links and annotations."
            if overlap
            else "The red link will be removed."
            if remove
            else f"Blue area opens page {opts['target'] + 1}."
            if valid
            else "Drag on the page or enter the four edges in points."
        )

    def accept(self):
        w = self.parentWidget()
        if not self.go.isEnabled():
            return
        if (
            identity(w) != self.target
            or not w.ready
            or w.busy
            or w.print_job
            or w.state.get("reason")
            or w.bridge.dead
            or w.bridge.stopping
        ):
            self.reject()
            w.notify("The page changed. Review the links again.")
            return
        options = self.options()
        super().accept()
        w.edit("edit_link", **options)


def start(w):
    if not w.editor or w.busy or not w.ready or w.state.get("reason"):
        return
    target = identity(w)

    def ready(data):
        if target != identity(w):
            w.notify("The page changed. Review links again.")
        elif "error" in data:
            w.notify(data["error"])
        else:
            LinkDialog(w, data).open()
            w.notify("Choose an internal link or draw a new one.")

    w.job("edit_link", ready, "Reading page links", index=w.index)
