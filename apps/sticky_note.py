"""Place one note on the current sheet, in rotated visible PDF points."""

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
)

from core.markup import check_comment

from . import mark_page
from .mark_draft import DraftDialog
from .marks import Comment
from .review_marks import MarkPreview
from .text_choice import label
from .theme import icon


def _visible_centre(win):
    """Use the active canvas, even with other sheets visible or a virtual scrollbar."""
    page, viewport = win.canvas, win.paper.viewport()
    visible = QRectF(viewport.rect()).translated(page.mapFrom(viewport, QPoint()))
    area = visible.intersected(QRectF(page.rect()))
    w, h = page.data["size"]
    if area.isEmpty():
        return QPointF(w / 2, h / 2)
    return QPointF(area.center().x() * w / page.width(), area.center().y() * h / page.height())


class Position(MarkPreview):
    """Fit the same snapshot as Page comments, with a movable top-left anchor."""

    changed = Signal()

    def __init__(self, win, edge):
        super().__init__(win)
        self.setMinimumSize(180, 125)
        self.setMaximumWidth(16384)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("Note position")
        self.edge = edge
        self.factor = 1
        self.place(_visible_centre(win))

    def paper(self):
        paper = super().paper()
        if self.factor > 1:
            paper.setSize(paper.size() * self.factor)
            origin = QRectF(self.rect()).center() - self.centre * (
                paper.width() / self.page.width()
            )
            for n, distance, set_axis in (
                (origin.x(), self.width() - paper.width(), origin.setX),
                (origin.y(), self.height() - paper.height(), origin.setY),
            ):
                set_axis(distance / 2 if distance >= 0 else min(8, max(distance - 8, n)))
            paper.moveTopLeft(origin)
        return paper

    def zoom(self, factor):
        self.centre = self.point
        self.factor = min(16, max(1, factor))
        self.changed.emit()
        self.update()

    def resizeEvent(self, event):
        self.centre = self.point

    def anchor(self):
        paper = self.paper()
        return paper.topLeft() + self.point * (paper.width() / self.page.width())

    def place(self, point):
        self.point = QPointF(
            max(self.edge, min(self.page.width() - self.edge, point.x())),
            max(self.edge, min(self.page.height() - self.edge, point.y())),
        )
        if self.factor > 1:
            side = self.edge * self.paper().width() / self.page.width()
            marker = QRectF(self.anchor().x(), self.anchor().y(), side, side)
            if not QRectF(self.rect()).adjusted(8, 8, -8, -8).contains(marker):
                self.centre = self.point
        self.changed.emit()
        self.update()

    def mousePressEvent(self, event):
        paper = self.paper()
        if event.button() == Qt.MouseButton.LeftButton and paper.contains(event.position()):
            point = (event.position() - paper.topLeft()) * (self.page.width() / paper.width())
            self.place(point)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.zoom(self.factor * 2 if delta > 0 else self.factor // 2)
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        moves = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }
        if key in moves:
            step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            self.place(self.point + QPointF(*moves[key]) * step)
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom(self.factor * 2)
        elif key == Qt.Key.Key_Minus:
            self.zoom(self.factor // 2)
        elif key == Qt.Key.Key_0:
            self.zoom(1)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), self.background)
            paper = self.paper()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            # Avoid a huge raster target on a maximised, zoomed-in display.
            target = paper.intersected(QRectF(self.rect()))
            sx, sy = self.image.width() / paper.width(), self.image.height() / paper.height()
            source = QRectF(
                (target.x() - paper.x()) * sx,
                (target.y() - paper.y()) * sy,
                target.width() * sx,
                target.height() * sy,
            )
            p.drawImage(target, self.image, source)
            side = self.edge * paper.width() / self.page.width()
            anchor = self.anchor()
            box = QRectF(anchor.x(), anchor.y(), side, side)
            for ink, width in (("#ffffff", 3), ("#284159", 1)):
                if width == 1:
                    p.fillRect(box, QColor("#ffce46"))
                p.setPen(QPen(QColor(ink), width))
                p.drawRect(box)
                p.drawLine(anchor - QPointF(10, 0), anchor + QPointF(10, 0))
                p.drawLine(anchor - QPointF(0, 10), anchor + QPointF(0, 10))
            if self.hasFocus():
                p.setPen(QPen(QColor("#18ac9d"), 2))
                p.drawRect(self.rect().adjusted(1, 1, -1, -1))


class NoteDialog(DraftDialog):
    def __init__(self, win, identity, edge):
        super().__init__(win)
        self.identity = identity
        self.closed = self.expired = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Add sticky note")
        area = win.screen().availableGeometry()
        self.resize(min(795, area.width() - 32), min(533, area.height() - 56))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.addWidget(label(f"Sticky note on page {win.index + 1:,}", "dialogHeading"), 1)
        self.position = label("", "subtitle")
        self.position.setWordWrap(False)
        self.position.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.position)
        layout.addLayout(header)
        body = QHBoxLayout()
        body.setSpacing(16)
        layout.addLayout(body, 1)
        self.view = Position(win, edge)
        body.addWidget(self.view, 3)
        side = QVBoxLayout()
        side.setSpacing(5)
        body.addLayout(side, 2)
        side.addWidget(
            label(
                "Click to place the top left of the note. Arrows move 1 pt, Shift + arrows 10 pt."
            )
        )
        title = label("Comment (required)")
        side.addWidget(title)
        self.comment = Comment()
        title.setBuddy(self.comment)
        self.comment.setAccessibleName("Comment")
        self.comment.setPlaceholderText("Enter a note…")
        self.comment.setTabChangesFocus(True)
        self.comment.setMinimumSize(234, 62)
        border = "#647a8a" if win.dark else "#a7b6c1"
        self.comment.setStyleSheet(
            f"QPlainTextEdit {{border:1px solid {border}; border-radius:5px; padding:5px;}}"
            "QPlainTextEdit:focus {border-color:#18ac9d;}"
        )
        side.addWidget(self.comment, 1)
        self.status = label("", "subtitle")
        side.addWidget(self.status)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.fit = QPushButton("Fit")
        self.fit.setAccessibleName("Fit page")
        self.fit.setToolTip("Fit page   0")
        self.fit.clicked.connect(lambda: self.view.zoom(1))
        row.addWidget(self.fit)
        self.factor = label("")
        self.factor.setToolTip("Magnification of the fitted page")
        for name, glyph, multiplier in (("Zoom out", "minus", 0.5), ("Zoom in", "plus", 2)):
            button = QPushButton()
            button.setToolTip(name)
            button.setAccessibleName(name)
            button.setIcon(icon(glyph, "#e2e8ed" if win.dark else "#23364a", 16))
            button.clicked.connect(
                lambda _, step=multiplier: self.view.zoom(self.view.factor * step)
            )
            row.addWidget(button)
            if multiplier < 1:
                self.minus = button
                row.addWidget(self.factor)
            else:
                self.plus = button
        row.addStretch()
        self.go = QPushButton("Add note")
        self.go.setObjectName("primary")
        self.go.clicked.connect(self.accept)
        row.addWidget(self.go)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        row.addWidget(self.cancel)
        for button in (self.fit, self.minus, self.plus):
            button.setObjectName("languageChoice")
            button.setStyleSheet("QPushButton {padding:3px 7px;}")
        for button in (self.fit, self.minus, self.plus, self.cancel, self.go):
            button.setAutoDefault(False)
        self.setTabOrder(self.comment, self.go)
        self.setTabOrder(self.go, self.cancel)
        self.view.changed.connect(self.locate)
        self.comment.textChanged.connect(self.validate)
        self.comment.rejected.connect(self.validate)
        win.bridge.fatal.connect(self.expire)
        win.model.modelReset.connect(self.expire)
        self.locate()
        self.validate()
        self.view.setFocus()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            control = self.focusWidget()
            if isinstance(control, QPushButton) and not event.isAutoRepeat():
                control.click()
            return
        super().keyPressEvent(event)

    def locate(self):
        factor = self.view.factor
        self.factor.setText(f"{factor:g}×")
        self.minus.setEnabled(factor > 1)
        self.plus.setEnabled(factor < 16)
        x, y = self.view.point.toTuple()
        text = f"Left {x:,.1f} pt   ·   Top {y:,.1f} pt"
        self.position.setText(text)
        self.view.setAccessibleDescription(text + ". Arrows move the note. Plus and minus zoom.")

    def validate(self, error=""):
        value = self.comment.value()
        if self.expired:
            error = "Page changed. Copy your draft before closing."
        elif not error:
            try:
                check_comment(value)
            except ValueError as problem:
                error = str(problem)
        self.go.setEnabled(bool(value) and not error)
        self.status.setText(error or "Use Save copy to keep your note.")
        self.comment.setAccessibleDescription(
            error or "Required. Enter starts a new line. Tab moves to Add note."
        )

    def expire(self):
        if self.closed:
            return
        self.expired = True
        self.comment.setReadOnly(True)
        self.validate()

    def accept(self):
        if self.closed or not self.go.isEnabled():
            return
        self.validate()
        if not self.go.isEnabled():
            return
        win = self.parentWidget()
        if mark_page.target(win, self) != self.identity:
            self.expire()
            return
        point = list(self.view.point.toTuple())
        # Use the same centring path as Zoom to selection only if necessary.
        # Leave the user's view intact for an already visible placement.
        vp = win.paper.viewport()
        visible = QRectF(vp.rect()).translated(win.canvas.mapFrom(vp, QPoint()))
        box = QRectF(*(n * win.zoom for n in (*point, self.view.edge, self.view.edge)))
        self.focus_point = (
            None if visible.contains(box) else tuple(n + self.view.edge / 2 for n in point)
        )
        self.submit(
            "note",
            self.status,
            (self.view, self.fit, self.minus, self.plus),
            point=point,
            comment=self.comment.value(),
        )


def start(win):
    mark_page.start(win, NoteDialog)
