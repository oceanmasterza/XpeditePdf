"""Place one handwritten appearance using the ordinary reviewed Ink workflow."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from core.freehand import COLOURS
from core.markup import check_comment

from . import mark_page
from .ink_canvas import InkCanvas
from .mark_draft import DraftDialog
from .review_marks import MarkPreview
from .text_choice import label

NOTICE = "Visual signature only. Editable PDF ink provides no certificate or identity verification."


class Placement(MarkPreview):
    moved = Signal(float, float)

    def __init__(self, win):
        super().__init__(win)
        self.setMaximumWidth(16384)
        self.setMinimumSize(240, 240)
        self.setAccessibleName("Signature placement preview")
        self.anchor = None
        self.strokes = []
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def paintEvent(self, event):
        paper = self.paper()
        with QPainter(self) as p:
            p.fillRect(self.rect(), self.background)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(paper, self.image)
            scale = paper.width() / self.page.width()
            p.translate(paper.topLeft())
            p.scale(scale, scale)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(QColor("#10857a"), 1 / scale, Qt.PenStyle.DashLine))
            p.drawRect(self.area)
            p.setPen(
                QPen(
                    QColor(self.colour),
                    1,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
            )
            for stroke in self.strokes:
                p.drawPolyline(QPolygonF([QPointF(*pt) for pt in stroke]))

    def point(self, event):
        paper = self.paper()
        return (event.position() - paper.topLeft()) * (self.page.width() / paper.width())

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.paper().contains(event.position()):
            pt = self.point(event)
            self.anchor = (
                pt - self.area.topLeft()
                if self.area.contains(pt)
                else self.area.center() - self.area.topLeft()
            )
            self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        if self.anchor is not None and event.buttons() & Qt.MouseButton.LeftButton:
            pt = self.point(event) - self.anchor
            self.moved.emit(pt.x(), pt.y())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.anchor = None


class Signature(DraftDialog):
    expired = False

    def __init__(self, win, identity, unit):
        super().__init__(win)
        self.identity = identity
        self.setWindowTitle("Add visual signature")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(850, 560)
        layout = QHBoxLayout(self)
        self.preview = Placement(win)
        layout.addWidget(self.preview, 5)
        side = QVBoxLayout()
        layout.addLayout(side, 4)
        side.addWidget(label(f"Sign on page {win.index + 1:,}", "dialogHeading"))
        side.addWidget(label(NOTICE))
        side.addWidget(
            label("Draw below. Click the page or drag the dashed box to position your signature.")
        )
        self.pad = InkCanvas(win)
        self.pad.setAccessibleName("Signature pad")
        self.pad.page = QRectF(0, 0, 360, 120)
        self.pad.image = QImage(360, 120, QImage.Format.Format_RGB32)
        self.pad.image.fill(Qt.GlobalColor.white)
        self.pad.point = self.pad._centre = self.pad.page.center()
        self.pad.setMinimumSize(300, 112)
        side.addWidget(self.pad, 1)
        row = QHBoxLayout()
        side.addLayout(row)
        self.undo = QPushButton("Undo stroke")
        self.redo = QPushButton("Redo stroke")
        self.ink = QComboBox()
        self.ink.setAccessibleName("Signature ink")
        self.ink.addItem("Blue", COLOURS[0])
        self.ink.addItem("Charcoal", COLOURS[3])
        for control in (self.undo, self.redo, self.ink):
            row.addWidget(control)
        self.undo.clicked.connect(self.pad.undo)
        self.redo.clicked.connect(self.pad.redo)
        form = QFormLayout()
        side.addLayout(form)
        self.span, self.left, self.top = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        self.comment = QLineEdit()
        self.comment.setMaxLength(80)
        for title, field in (
            ("Box width (pt)", self.span),
            ("Left (pt)", self.left),
            ("Top (pt)", self.top),
            ("Comment (optional)", self.comment),
        ):
            field.setAccessibleName(title)
            form.addRow(title, field)
        page = self.preview.page
        self.span.setRange(12, min(page.width(), page.height() * 3))
        self.span.setValue(min(180, page.width() * 0.45))
        self.status = label("")
        side.addWidget(self.status)
        actions = QHBoxLayout()
        side.addLayout(actions)
        self.go = QPushButton("Add signature")
        self.go.setObjectName("primary")
        self.cancel = QPushButton("Cancel")
        actions.addWidget(self.go)
        actions.addWidget(self.cancel)
        self.controls = (
            self.pad,
            self.preview,
            self.ink,
            self.span,
            self.left,
            self.top,
            self.undo,
            self.redo,
        )
        for button in (self.undo, self.redo, self.go, self.cancel):
            button.setAutoDefault(False)
        self.go.clicked.connect(self.accept)
        self.cancel.clicked.connect(self.reject)
        self.preview.moved.connect(self.move_box)
        self.span.valueChanged.connect(self.fit_box)
        self.left.valueChanged.connect(self.validate)
        self.top.valueChanged.connect(self.validate)
        self.pad.changed.connect(self.validate)
        self.comment.textChanged.connect(self.validate)
        self.ink.currentIndexChanged.connect(self.pen)
        win.model.modelReset.connect(self.expire)
        win.bridge.fatal.connect(self.expire)
        self.pen()
        self.fit_box()
        self.move_box(page.width() * 0.08, page.height() * 0.8)
        self.pad.setFocus()

    def pen(self):
        self.pad.set_pen(self.ink.currentData(), 2)

    def fit_box(self):
        page = self.preview.page
        self.left.setRange(0, max(0, page.width() - self.span.value()))
        self.top.setRange(0, max(0, page.height() - self.span.value() / 3))
        self.validate()

    def move_box(self, x, y):
        self.left.setValue(x)
        self.top.setValue(y)

    def expire(self):
        if not self.closed:
            self.expired = True
            for control in self.controls:
                control.setEnabled(False)
            self.comment.setReadOnly(True)
            self.go.setEnabled(False)
            self.status.setText("Page changed. Close and reopen the signature tool.")

    def validate(self):
        if self.closed or self.pending or self.expired:
            return
        v = self.preview
        width = self.span.value()
        v.area = QRectF(self.left.value(), self.top.value(), width, width / 3)
        v.colour = self.ink.currentData()
        scale = (width - 4) / 360
        v.strokes = [
            [
                [v.area.left() + 2 + x * scale, v.area.center().y() + (y - 60) * scale]
                for x, y in stroke
            ]
            for stroke in self.pad.strokes
        ]
        v.update()
        self.undo.setEnabled(bool(v.strokes) and not self.pad.drawing)
        self.redo.setEnabled(self.pad.can_redo() and not self.pad.drawing)
        self.ink.setEnabled(not self.pad.drawing)
        fits = width >= 12 and width <= v.page.width() and width / 3 <= v.page.height()
        try:
            check_comment(self.comment.text())
        except ValueError as exc:
            self.go.setEnabled(False)
            self.status.setText(str(exc))
            return
        self.go.setEnabled(bool(fits and v.strokes and not self.pad.drawing))
        self.status.setText(
            "Page too small for a signature."
            if not fits
            else self.pad.notice
            or "Use Save copy to keep this mark. Anyone with the PDF can copy it."
        )

    def accept(self):
        self.validate()
        if self.closed or self.pending or not self.go.isEnabled():
            return
        if mark_page.target(self.parentWidget(), self) != self.identity:
            self.expire()
            return
        self.focus_point = self.preview.area.center().toTuple()
        note = self.comment.text().strip()
        self.submit(
            "freehand",
            self.status,
            self.controls,
            strokes=self.preview.strokes,
            width=1,
            colour=self.preview.colour,
            comment=NOTICE + (" " + note if note else ""),
        )


def start(win):
    if win.editor:
        mark_page.start(win, Signature, drawing=True)
