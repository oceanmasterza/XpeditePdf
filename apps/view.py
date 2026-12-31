"""Point-based word selection and a virtual list of visible page thumbnails."""

from collections import OrderedDict

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QScrollArea, QWidget


class Canvas(QWidget):
    selection = Signal()
    pan = Signal(int, int)
    activated = Signal()
    note_requested = Signal(float, float)
    link_requested = Signal(int, float, float, float, float)

    def __init__(self):
        super().__init__()
        self.data = None
        self.anchor = None
        self.link_press = None
        self.drag = None
        self.selected = []
        self.tiles = OrderedDict()
        self.hits = []
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.setAccessibleName("Document page")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def show_page(self, data, scale):
        self.link_press = None
        self.data = data
        self.scale = scale
        self.setFixedSize(*[max(1, round(s * scale)) for s in data["size"]])
        self.update()

    def reset(self):
        self.link_press = None
        changed = bool(self.selected)
        self.selected = []
        self.anchor = None
        self.hits = []
        if changed:
            self.selection.emit()
        self.update()

    def paintEvent(self, event):
        if not self.data:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        image = self.data["image"]
        if self.data.get("detail"):
            # Drawing into a huge target can overflow Qt's raster coordinates.
            # The base image covers the exposed region until detail arrives.
            target = event.rect()
            sx, sy = image.width() / self.width(), image.height() / self.height()
            source = QRectF(
                target.x() * sx, target.y() * sy, target.width() * sx, target.height() * sy
            )
            p.drawImage(QRectF(target), image, source)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            ratio = self.data["zoom"] / self.scale
            for (x, y), data in self.tiles.items():
                dx, dy = x - data["left"], y - data["top"]
                w = min(data["edge"], data["width"] - dx)
                h = min(data["edge"], data["height"] - dy)
                area = QRectF(x / ratio, y / ratio, w / ratio, h / ratio)
                if area.intersects(QRectF(target)):
                    p.drawImage(area, data["image"], QRectF(dx, dy, w, h))
        else:
            p.drawImage(self.rect(), image)
        night = self.data.get("night_regions") is not None
        if night:
            from .night import recolour

            recolour(p, event.rect(), self.size(), self.data)
        p.scale(self.scale, self.scale)
        for group, color in (
            (self.hits, QColor(255, 157, 0, 105)),
            (self.selected, QColor(35, 130, 235, 90)),
        ):
            if night and group:
                # Stacked fills can obscure the light text of a selected hit.
                edge = QColor("#52baff" if group is self.selected else "#ffb445")
                color.setAlpha(38)
            for x, y, r, b, *_ in group:
                p.fillRect(QRectF(x, y, r - x, b - y), color)
                if night:
                    thickness = min(b - y, 1.5 / self.scale)
                    p.fillRect(QRectF(x, b - thickness, r - x, thickness), edge)
        p.end()

    def word_at(self, point):
        x, y = point.x() / self.scale, point.y() / self.scale
        best = 24**2
        near = None
        for i, (left, top, right, bottom, *_) in enumerate(self.data["words"]):
            distance = max(left - x, 0, x - right) ** 2 + max(top - y, 0, y - bottom) ** 2
            if distance < best:
                near, best = i, distance
                if best == 0:
                    break
        return near

    def mousePressEvent(self, event):
        self.link_press = None
        if self.data and event.button() == Qt.MouseButton.MiddleButton:
            self.drag = event.globalPosition().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if self.data and event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit()
            if self.data and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
                self.link_press = event.position()
                return
            self.reset()
            self.anchor = self.word_at(event.position())
            self.mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event):
        if (
            self.data
            and self.data.get("note_bounds")
            and event.button() == Qt.MouseButton.LeftButton
            and not event.modifiers()
            and self.drag is None
        ):
            point = event.position() / self.scale
            x, y = point.x(), point.y()
            if any(
                left <= x < right and top <= y < bottom
                for left, top, right, bottom in self.data["note_bounds"]
            ):
                self.activated.emit()
                self.anchor = None
                self.note_requested.emit(x, y)
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if self.link_press is not None:
            if (event.position() - self.link_press).manhattanLength() >= 5:
                self.link_press = None
            return
        if self.drag is not None:
            point = event.globalPosition().toPoint()
            delta = self.drag - point
            self.drag = point
            self.pan.emit(delta.x(), delta.y())
            return
        if self.anchor is not None and self.data:
            word = self.word_at(event.position())
            if word is not None:
                a, b = sorted((word, self.anchor))
                self.selected = self.data["words"][a : b + 1]
                self.selection.emit()
                self.update()

    def mouseReleaseEvent(self, event):
        if self.link_press is not None and event.button() == Qt.MouseButton.LeftButton:
            start, self.link_press = self.link_press, None
            if (
                self.data
                and event.modifiers() == Qt.KeyboardModifier.ControlModifier
                and (event.position() - start).manhattanLength() < 5
            ):
                point = start / self.scale
                end = event.position() / self.scale
                self.link_requested.emit(self.data["index"], point.x(), point.y(), end.x(), end.y())
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self.mouseMoveEvent(event)
            self.drag = None
            self.setCursor(Qt.CursorShape.IBeamCursor)
            return
        self.mouseMoveEvent(event)
        self.anchor = None

    def text(self):
        return " ".join(word[4] for word in self.selected)


class Paper(QScrollArea):
    turn = Signal(int)
    zoom = Signal(int, object)
    resized = Signal()

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setObjectName("paper")
        self.canvas = Canvas()
        self.setWidget(self.canvas)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.canvas.pan.connect(self.pan)

    def pan(self, dx, dy):
        for bar, delta in ((self.horizontalScrollBar(), dx), (self.verticalScrollBar(), dy)):
            bar.setValue(bar.value() + delta)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        bar = self.verticalScrollBar()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and delta:
            self.zoom.emit(1 if delta > 0 else -1, event.position().toPoint())
        elif delta < 0 and bar.value() == bar.maximum():
            self.turn.emit(1)
        elif delta > 0 and bar.value() == 0:
            self.turn.emit(-1)
        else:
            super().wheelEvent(event)


class Thumbnails(QAbstractListModel):
    def __init__(self, bridge):
        super().__init__()
        self.count = 0
        self.bridge = bridge
        self.cache = OrderedDict()
        self.epoch = 0
        self.suspended = False

    def refresh(self, count):
        self.beginResetModel()
        self.count = count
        self.cache.clear()
        self.epoch += 1
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.count

    def data(self, index, role):
        n = index.row()
        if role == Qt.ItemDataRole.DisplayRole:
            return str(n + 1)
        if role == Qt.ItemDataRole.DecorationRole:
            if n in self.cache:
                self.cache.move_to_end(n)
                return self.cache[n]
            if self.suspended:
                return None
            epoch = self.epoch

            def done(result):
                if epoch != self.epoch:
                    return
                pix = QPixmap.fromImage(result["image"])
                picture = QIcon(pix)
                picture.addPixmap(pix, QIcon.Mode.Selected)
                self.cache[n] = picture
                if len(self.cache) > 36:
                    self.cache.popitem(last=False)
                i = self.index(n)
                self.dataChanged.emit(i, i, [Qt.ItemDataRole.DecorationRole])

            self.bridge.submit("thumb", done, index=n, zoom=1)
        return None


class Sidebar(QAbstractScrollArea):
    """Viewport virtualisation with O(visible rows) work even on a long jump."""

    clicked = Signal(int)
    row_height = 174

    def __init__(self, model):
        super().__init__()
        self.model = model
        self.current = 0
        self.setAccessibleName("Page thumbnails")
        self.setFixedWidth(170)
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalScrollBar().setSingleStep(48)
        self.model.modelReset.connect(self.layout_pages)
        self.model.dataChanged.connect(self._update_viewport)

    @Slot()
    def _update_viewport(self):
        # Resolving QWidget.update overloads loads extra Qt types at Reader startup.
        self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout_pages()

    def layout_pages(self):
        bar = self.verticalScrollBar()
        height = self.viewport().height()
        bar.setRange(0, max(0, self.model.count * self.row_height - height))
        bar.setPageStep(height)
        self.select(self.current)

    def select(self, index):
        self.current = index
        top = index * self.row_height
        bar = self.verticalScrollBar()
        if top < bar.value():
            bar.setValue(top)
        elif top + self.row_height > bar.value() + self.viewport().height():
            bar.setValue(top + self.row_height - self.viewport().height())
        self.viewport().update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            position = event.position().y() + self.verticalScrollBar().value()
            self.clicked.emit(int(position // self.row_height))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.clicked.emit(self.current + (1 if event.key() == Qt.Key.Key_Down else -1))
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        from PySide6.QtCore import QRect

        painter = QPainter(self.viewport())
        offset = self.verticalScrollBar().value()
        first = offset // self.row_height
        visible = range(
            first, min(self.model.count, first + self.viewport().height() // self.row_height + 2)
        )
        for key in tuple(self.model.bridge.queue):
            if key[0] == "thumb" and key[1] not in visible:
                del self.model.bridge.queue[key]
        for index in visible:
            rect = QRect(
                8,
                index * self.row_height - offset + 4,
                self.viewport().width() - 16,
                self.row_height - 8,
            )
            if index == self.current:
                painter.setPen(QColor("#0a9a89"))
                painter.setBrush(QColor(10, 154, 137, 25))
                painter.drawRoundedRect(rect, 5, 5)
            picture = self.model.data(self.model.index(index), Qt.ItemDataRole.DecorationRole)
            if picture:
                picture.paint(painter, rect.adjusted(8, 5, -8, -23))
            painter.setPen(self.palette().text().color())
            painter.drawText(
                rect.adjusted(0, rect.height() - 23, 0, 0),
                Qt.AlignmentFlag.AlignCenter,
                str(index + 1),
            )
        painter.end()
