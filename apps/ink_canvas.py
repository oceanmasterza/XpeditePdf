"""Local ink draft on an immutable, already rotated snapshot of the working page."""

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF

from core.freehand import COLOURS, MAX_POINTS, MAX_STROKES, WIDTHS, margin

from .review_marks import MarkPreview

_HELP = (
    "Drag to draw. Use arrows to move 1 point, Shift and arrows for 10. "
    "Space starts or finishes a stroke. Escape cancels it. "
    "Wheel or + and − to zoom, 0 to fit. Right-drag to pan."
)
_ARROWS = {
    Qt.Key.Key_Left: (-1, 0),
    Qt.Key.Key_Right: (1, 0),
    Qt.Key.Key_Up: (0, -1),
    Qt.Key.Key_Down: (0, 1),
}
_OUTSIDE = "Stroke cancelled. Draw inside the page edges."
_FULL = "Ink limit reached. Try a shorter stroke or apply existing strokes."


class InkCanvas(MarkPreview):
    """Expose only finished strokes, in displayed PDF points, for one Ink annotation."""

    changed = Signal()

    def __init__(self, win, unit=1):
        super().__init__(win)
        self.unit = unit
        self.factor = 1
        self.colour, self.pen_width = "#1859C4", 2
        self.point = self._centre = self.page.center()
        self.strokes = []
        self._lines = []
        self._redo = []
        self._draft = self._line = self._pan = None
        self._keyboard = True
        self.setMinimumSize(180, 115)
        self.setMaximumWidth(16384)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("Ink canvas")
        self._refresh()

    @property
    def inset(self):
        return margin(self.pen_width)

    @property
    def drawing(self):
        return self._draft is not None

    def _fits(self, x, y):
        d = self.inset
        return d <= x <= self.page.width() - d and d <= y <= self.page.height() - d

    def _refresh(self, notice=""):
        self.notice = notice
        self.problem = ""
        if min(self.page.width(), self.page.height()) <= self.inset * 2:
            self.problem = "This page is too small for the selected pen."
        elif any(not self._fits(x, y) for stroke in self.strokes for x, y in stroke):
            self.problem = "Ink crosses the page edge. Use a thinner pen or undo the stroke."
        self._describe()
        self.update()
        self.changed.emit()

    def _describe(self):
        state = "Drawing." if self.drawing else f"{len(self.strokes)} completed strokes."
        self.setAccessibleDescription(
            f"{self.problem or self.notice} {state} Left {self.point.x():.2f}, "
            f"top {self.point.y():.2f} points. {_HELP}".strip()
        )

    def _reset(self):
        self._draft = self._line = self._pan = None
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _cancel(self, message="Stroke cancelled."):
        self._reset()
        self._refresh(message)

    def set_pen(self, colour, width):
        if colour not in COLOURS or type(width) is not int or width not in WIDTHS:
            raise ValueError("Choose a pen colour and width.")
        self._reset()
        self.colour, self.pen_width = colour, width
        self._refresh()

    def undo(self):
        if self.drawing:
            self._cancel()
        elif self.strokes:
            self._redo.append((self.strokes.pop(), self._lines.pop()))
            self._refresh()

    def can_redo(self):
        return bool(self._redo)

    def redo(self):
        if self.drawing:
            self._cancel()
        elif self._redo:
            stroke, line = self._redo.pop()
            self.strokes.append(stroke)
            self._lines.append(line)
            self._refresh()

    def paper(self):
        if not self.page.isValid():
            return QRectF()
        box = super().paper()
        if self.factor > 1:
            box.setSize(box.size() * self.factor)
            origin = QRectF(self.rect()).center() - self._centre * (box.width() / self.page.width())
            for pos, room, move in (
                (origin.x(), self.width() - box.width(), origin.setX),
                (origin.y(), self.height() - box.height(), origin.setY),
            ):
                move(room / 2 if room >= 16 else max(room - 8, min(8, pos)))
            box.moveTopLeft(origin)
        return box

    def _page_point(self, position):
        paper = self.paper()
        return (position - paper.topLeft()) * (self.page.width() / paper.width())

    def _cursor_position(self):
        paper = self.paper()
        return paper.topLeft() + self.point * (paper.width() / self.page.width())

    def _keep_cursor_visible(self):
        # A wheel or pan can leave the previous endpoint well off screen.
        # Starting a keyboard stroke there would make its first segment invisible.
        if self.page.isValid() and not QRectF(self.rect()).contains(self._cursor_position()):
            self.point = self._page_point(QRectF(self.rect()).center())
            self._describe()

    def zoom(self, factor, anchor=None):
        if not self.page.isValid():
            return
        interrupted = self.drawing
        self._reset()
        focus = self._page_point(anchor) if anchor is not None else self.point
        self.factor = min(16, max(1, factor))
        self._centre = focus
        if anchor is not None:
            scale = self.paper().width() / self.page.width()
            self._centre = focus + (QRectF(self.rect()).center() - anchor) / scale
        self._keep_cursor_visible()
        self._refresh("Stroke cancelled." if interrupted else "")

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.zoom(self.factor * 2 if delta > 0 else self.factor / 2, event.position())
        event.accept()

    def _begin(self, point, keyboard):
        self._reset()
        if self.problem:
            return
        if len(self.strokes) >= MAX_STROKES or sum(map(len, self.strokes)) + 2 > MAX_POINTS:
            self._refresh(_FULL)
            return
        self._keyboard = keyboard
        self._draft, self._line = [], QPolygonF()
        self._append(point)
        if self.drawing:
            self._refresh()

    def _append(self, point):
        xy = [point.x(), point.y()]
        if not self._fits(*xy):
            self._cancel(_OUTSIDE)
        elif not self._draft or self._draft[-1] != xy:
            if sum(map(len, self.strokes)) + len(self._draft) >= MAX_POINTS:
                self._cancel(_FULL)
                return
            self.point = point
            self._draft.append(xy)
            self._line.append(point)
            self.update()

    def _finish(self):
        if len(self._draft) < 2:
            self._cancel("Drag to draw a stroke or move the pen with the arrows.")
            return
        self.strokes.append(self._draft)
        self._lines.append(self._line)
        self._redo.clear()
        self._reset()
        self._refresh()

    def mousePressEvent(self, event):
        if not self.page.isValid():
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if self.drawing:
            self._cancel()
        if event.button() == Qt.MouseButton.LeftButton:
            self._begin(self._page_point(event.position()), False)
        elif self.factor > 1 and event.button() in (
            Qt.MouseButton.MiddleButton,
            Qt.MouseButton.RightButton,
        ):
            self._pan = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._pan is not None:
            if not event.buttons() & (Qt.MouseButton.MiddleButton | Qt.MouseButton.RightButton):
                self._reset()
                return
            centre = QRectF(self.rect()).center()
            self._centre = self._page_point(centre + self._pan - event.position())
            self._pan = event.position()
            self.update()
        elif self.drawing and not self._keyboard:
            if not event.buttons() & Qt.MouseButton.LeftButton or not QRectF(self.rect()).contains(
                event.position()
            ):
                self._cancel()
            else:
                self._append(self._page_point(event.position()))

    def mouseReleaseEvent(self, event):
        if self._pan is not None:
            self._reset()
            self._keep_cursor_visible()
            self.update()
        elif self.drawing and not self._keyboard and event.button() == Qt.MouseButton.LeftButton:
            if not QRectF(self.rect()).contains(event.position()):
                self._cancel()
                return
            self._append(self._page_point(event.position()))
            if self.drawing:
                self._finish()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape and self.drawing:
            self._cancel()
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom(self.factor * 2)
        elif key == Qt.Key.Key_Minus:
            self.zoom(self.factor / 2)
        elif key == Qt.Key.Key_0:
            self.zoom(1)
        elif key == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                if not self.drawing:
                    self._keep_cursor_visible()
                    self._begin(self.point, True)
                elif self._keyboard:
                    self._finish()
        elif key in _ARROWS and self.page.isValid() and (self._keyboard or not self.drawing):
            self._keyboard = True
            step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            point = self.point + QPointF(*_ARROWS[key]) * step
            d = self.inset
            self.point = QPointF(
                max(d, min(self.page.width() - d, point.x())),
                max(d, min(self.page.height() - d, point.y())),
            )
            if self.drawing:
                self._append(self.point)
            if not QRectF(self.rect()).adjusted(8, 8, -8, -8).contains(self._cursor_position()):
                self._centre = self.point
            self._describe()
            self.update()
        else:
            super().keyPressEvent(event)

    def event(self, event):
        if event.type() in (
            QEvent.Type.FocusOut,
            QEvent.Type.Hide,
            QEvent.Type.UngrabMouse,
            QEvent.Type.Resize,
            QEvent.Type.EnabledChange,
            QEvent.Type.WindowDeactivate,
        ) and (
            getattr(self, "_draft", None) is not None or getattr(self, "_pan", None) is not None
        ):
            self._cancel()
        return super().event(event)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), self.background)
            paper = self.paper()
            if not paper.isValid():
                return
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            target = paper.intersected(QRectF(self.rect()))
            sx, sy = self.image.width() / paper.width(), self.image.height() / paper.height()
            source = QRectF(
                (target.x() - paper.x()) * sx,
                (target.y() - paper.y()) * sy,
                target.width() * sx,
                target.height() * sy,
            )
            painter.drawImage(target, self.image, source)
            scale = paper.width() / self.page.width()
            painter.save()
            painter.translate(paper.topLeft())
            painter.scale(scale, scale)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(QColor(self.colour), self.pen_width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            for line in self._lines:
                painter.drawPolyline(line)
            if self.drawing:
                painter.drawPolyline(self._line)
            painter.restore()
            if self.hasFocus():
                if self._keyboard:
                    centre = paper.topLeft() + self.point * scale
                    for colour, width in (("#ffffff", 3), ("#19324a", 1)):
                        painter.setPen(QPen(QColor(colour), width))
                        painter.drawLine(centre - QPointF(7, 0), centre + QPointF(7, 0))
                        painter.drawLine(centre - QPointF(0, 7), centre + QPointF(0, 7))
                painter.setPen(QPen(QColor("#18ac9d"), 2))
                painter.drawRect(self.rect().adjusted(1, 1, -1, -1))
