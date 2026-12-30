"""Freehand review on the active sheet. One pen and one comment per PDF Ink mark."""

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QVBoxLayout

from core.freehand import COLOURS, WIDTHS
from core.markup import check_comment

from . import mark_page
from .ink_canvas import InkCanvas
from .mark_draft import DraftDialog
from .marks import Comment
from .text_choice import label
from .theme import icon

PENS = ("Blue", "Red", "Green", "Charcoal")
HELP = "Drag to draw. Right-drag to pan. Use arrows to move and Space to start or finish a line."


def _sample(colour):
    pixmap = QPixmap(48, 48)
    pixmap.setDevicePixelRatio(3)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#bbc6d3"), 1))
        painter.setBrush(QColor(colour))
        painter.drawEllipse(QRectF(1, 1, 14, 14))
    return QIcon(pixmap)


class Drawing(DraftDialog):
    expired = False

    def __init__(self, win, identity, unit):
        super().__init__(win)
        self.identity = identity
        self.setWindowTitle("Draw freehand")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        area = win.screen().availableGeometry()
        self.resize(min(920, area.width() - 36), min(630, area.height() - 56))
        self.view = InkCanvas(win, unit=unit)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 9, 16, 9)
        layout.setSpacing(6)
        header = QHBoxLayout()
        layout.addLayout(header)
        header.addWidget(label(f"Draw on page {win.index + 1:,}", "dialogHeading"), 1)
        self.count = label("", "subtitle")
        self.count.setWordWrap(False)
        header.addWidget(self.count)
        body = QHBoxLayout()
        body.setSpacing(16)
        layout.addLayout(body, 1)
        body.addWidget(self.view, 3)
        panel = QVBoxLayout()
        panel.setSpacing(4)
        body.addLayout(panel, 1)

        def button(title, action, glyph="", *, compact=False):
            control = QPushButton("" if compact else title)
            if glyph:
                control.setIcon(icon(glyph, "#e2e8ed" if win.dark else "#23364a", 16))
            control.setAccessibleName(title)
            control.setToolTip(title)
            control.setAutoDefault(False)
            control.clicked.connect(action)
            if glyph or title == "Fit":
                control.setObjectName("languageChoice")
                control.setStyleSheet("QPushButton {padding:4px 7px;}")
            return control

        styles = QHBoxLayout()
        panel.addLayout(styles)
        self.colour = QComboBox()
        for title, colour in zip(PENS, COLOURS, strict=True):
            self.colour.addItem(_sample(colour), title, colour)
        self.widths = QComboBox()
        for width in WIDTHS:
            self.widths.addItem(f"{width} pt", width)
        self.widths.setCurrentIndex(1)
        for title, field in (("Pen colour", self.colour), ("Width", self.widths)):
            box = QVBoxLayout()
            styles.addLayout(box)
            name = label(title)
            name.setBuddy(field)
            field.setAccessibleName(title)
            field.currentIndexChanged.connect(self.pen)
            box.addWidget(name)
            box.addWidget(field)
            # Measure with the dialog's inherited font and stylesheet on Windows.
            field.ensurePolished()
            field.setMinimumHeight(field.sizeHint().height())
        actions = QHBoxLayout()
        panel.addLayout(actions)
        self.undo = button("Undo stroke", self.view.undo, "undo-2")
        self.redo = button("Redo stroke", self.view.redo, "redo-2")
        actions.addWidget(self.undo)
        actions.addWidget(self.redo)
        prompt = label("Comment (optional)")
        self.comment = Comment()
        self.comment.setMinimumSize(224, 50)
        self.comment.setTabChangesFocus(True)
        self.comment.setAccessibleName("Drawing comment")
        self.comment.setPlaceholderText("Add a review comment…")
        border = "#647a8a" if win.dark else "#a7b6c1"
        self.comment.setStyleSheet(
            f"QPlainTextEdit {{border:1px solid {border}; border-radius:5px; padding:5px;}}"
            "QPlainTextEdit:focus {border-color:#18ac9d;}"
        )
        prompt.setBuddy(self.comment)
        panel.addWidget(prompt)
        panel.addWidget(self.comment, 1)
        self.status = label("", "subtitle")
        panel.addWidget(self.status)
        self.status.ensurePolished()
        self.status.setMinimumHeight(self.status.fontMetrics().lineSpacing() * 3 + 2)
        foot = QHBoxLayout()
        layout.addLayout(foot)
        self.fit = button("Fit", lambda: self.view.zoom(1))
        self.fit.setAccessibleName("Fit page")
        self.minus = button(
            "Zoom out", lambda: self.view.zoom(self.view.factor / 2), "minus", compact=True
        )
        self.factor = label("")
        self.plus = button(
            "Zoom in", lambda: self.view.zoom(self.view.factor * 2), "plus", compact=True
        )
        for control in (self.fit, self.minus, self.factor, self.plus):
            foot.addWidget(control)
        foot.addStretch()
        self.go = button("Add drawing", self.accept)
        self.go.setObjectName("primary")
        self.go.setToolTip("Add to this page. Use Save copy to keep your drawing.")
        self.cancel = button("Cancel", self.reject)
        foot.addWidget(self.go)
        foot.addWidget(self.cancel)
        self.controls = (
            self.view,
            self.colour,
            self.widths,
            self.undo,
            self.redo,
            self.fit,
            self.minus,
            self.plus,
        )
        self.setTabOrder(self.comment, self.go)
        self.setTabOrder(self.go, self.cancel)
        self.view.changed.connect(self.validate)
        self.comment.textChanged.connect(self.validate)
        self.comment.rejected.connect(self.validate)
        win.bridge.fatal.connect(self.expire)
        win.model.modelReset.connect(self.expire)
        self.pen()
        self.validate()
        self.view.setFocus()

    def pen(self):
        self.view.set_pen(self.colour.currentData(), self.widths.currentData())

    def keyPressEvent(self, event):
        key = event.key()
        target = self.focusWidget()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if isinstance(target, QPushButton) and not event.isAutoRepeat():
                target.click()
            return
        if target is self.view and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            if key in (Qt.Key.Key_Z, Qt.Key.Key_Y):
                (self.undo if key == Qt.Key.Key_Z else self.redo).click()
                return
        super().keyPressEvent(event)

    def expire(self):
        if self.closed:
            return
        self.expired = True
        for control in self.controls:
            control.setEnabled(False)
        self.go.setEnabled(False)
        self.comment.setReadOnly(True)
        self.status.setText("Page changed. Copy your comment before closing.")

    def validate(self, error=""):
        if self.pending or self.closed or self.expired:
            return
        v = self.view
        count = len(v.strokes)
        self.count.setText("1 stroke" if count == 1 else f"{count:,} strokes")
        self.factor.setText(f"{v.factor:g}×")
        self.fit.setEnabled(not v.drawing and v.factor > 1)
        self.minus.setEnabled(self.fit.isEnabled())
        self.plus.setEnabled(not v.drawing and v.factor < 16)
        self.undo.setEnabled(bool(count and not v.drawing))
        self.redo.setEnabled(v.can_redo() and not v.drawing)
        self.colour.setEnabled(not v.drawing)
        self.widths.setEnabled(not v.drawing)
        try:
            check_comment(self.comment.value())
        except ValueError as problem:
            error = str(problem)
        self.go.setEnabled(bool(count and not v.drawing and not error and not v.problem))
        self.status.setText(error or v.problem or v.notice or HELP)

    def accept(self):
        if self.closed or self.pending or not self.go.isEnabled():
            return
        self.validate()
        if not self.go.isEnabled():
            return
        win = self.parentWidget()
        if mark_page.target(win, self) != self.identity:
            self.expire()
            return
        # Keep the current viewport if it already shows the final stroke.
        x, y = self.view.strokes[-1][-1]
        vp = win.paper.viewport()
        visible = QRectF(vp.rect()).translated(win.canvas.mapFrom(vp, QPoint()))
        self.focus_point = None if visible.contains(x * win.zoom, y * win.zoom) else (x, y)
        self.submit(
            "freehand",
            self.status,
            self.controls,
            strokes=[[list(p) for p in stroke] for stroke in self.view.strokes],
            width=self.widths.currentData(),
            colour=self.colour.currentData(),
            comment=self.comment.value(),
        )


def start(win):
    mark_page.start(win, Drawing, drawing=True)
