"""Review and transform a directly painted vector path on a page snapshot."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from .theme import FocusDialog


def outline(row):
    path = QPainterPath()
    if not row["even"]:
        path.setFillRule(Qt.FillRule.WindingFill)
    for op, *v in row["commands"]:
        if op == "m":
            path.moveTo(*v)
        elif op == "l":
            path.lineTo(*v)
        elif op == "h":
            path.closeSubpath()
        elif op == "re":
            path.moveTo(*v[:2])
            for i in (2, 4, 6):
                path.lineTo(*v[i : i + 2])
            path.closeSubpath()
        elif op == "c":
            path.cubicTo(*v)
        elif op == "v":
            path.cubicTo(path.currentPosition(), QPointF(*v[:2]), QPointF(*v[2:]))
        elif op == "y":
            path.cubicTo(*v, *v[2:])
    return path


def nodes(row):
    for command in row["commands"]:
        for j in range(1, len(command), 2):
            control = command[0] in ("c", "v", "y") and j < len(command) - 2
            yield command, j, control


def anchors(lo, hi):
    return (lo, (lo + hi) / 2, hi)


def snap_axis(targets, low, high, offset, scale, extent):
    """Align the nearest edge or midpoint within six screen pixels."""
    best = None
    for anchor in anchors(low, high):
        for target in targets:
            distance = target - anchor
            error = abs(distance - offset)
            if error * scale <= 6 and low + distance >= 0 and high + distance <= extent:
                if best is None or error < best[0]:
                    best = (error, distance, target)
    return (offset, None) if best is None else best[1:]


def bounds(rects):
    return QRectF(
        QPointF(min(r.left() for r in rects), min(r.top() for r in rects)),
        QPointF(max(r.right() for r in rects), max(r.bottom() for r in rects)),
    )


def guide_positions(text, extent):
    import re

    if not text.strip():
        return ()
    fields = text.split(",")
    if len(fields) > 64:
        raise ValueError("Use up to 64 positions per axis.")
    values = set()
    for item in fields:
        if not re.fullmatch(r"[0-9]{1,8}(?:[.][0-9]{1,2})?", item.strip()):
            raise ValueError("Use numbers like 12 or 24.75, separated by commas.")
        value = float(item)
        if value > extent:
            raise ValueError(f"Keep positions between 0 and {extent:.2f} pt.")
        values.add(value)
    return tuple(sorted(values))


class GuideDialog(FocusDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Custom guides")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(420, 230)
        layout = QVBoxLayout(self)
        hint = QLabel(
            "Enter positions in points, separated by commas. Leave an axis blank to clear its guides. Guides last until you close the vector editor."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.axes = []
        for label, values, limit in zip(
            ("Vertical from left", "Horizontal from top"),
            parent.canvas.custom,
            parent.canvas.data["size"],
            strict=True,
        ):
            field = QLineEdit()
            field.setAccessibleName(label)
            field.setPlaceholderText("60, 120, 180.5")
            field.setText(", ".join(f"{x:.2f}".rstrip("0").rstrip(".") for x in values))
            caption = QLabel(f"{label} (0 to {limit:.2f} pt)")
            caption.setBuddy(field)
            layout.addWidget(caption)
            layout.addWidget(field)
            self.axes.append(field)
        self.error = QLabel()
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        for title, callback in (
            ("Clear both", self.clear),
            ("Cancel", self.reject),
            ("Set guides", self.accept),
        ):
            button = QPushButton(title)
            button.setAutoDefault(False)
            button.clicked.connect(callback)
            buttons.addWidget(button)
        button.setDefault(True)
        button.setObjectName("primary")

    def clear(self):
        for field in self.axes:
            field.clear()
        self.error.clear()

    def accept(self):
        parent = self.parentWidget()
        positions = []
        for field, limit in zip(self.axes, parent.canvas.data["size"], strict=True):
            try:
                positions.append(guide_positions(field.text(), limit))
            except ValueError as exc:
                self.error.setText(str(exc))
                field.setFocus()
                return
        parent.canvas.custom = tuple(positions)
        if any(positions):
            parent.snap.setChecked(True)
        parent.canvas.update()
        super().accept()


class Canvas(QWidget):
    point_picked = Signal(int)
    picked = Signal(int, bool)
    moved = Signal(float, float)

    def __init__(self, data):
        super().__init__()
        self.setMinimumSize(280, 260)
        self.setAccessibleName("Page vector paths")
        self.data = data
        self.paths = [outline(row) for row in data["paths"]]
        self.node = None
        self.selected = {0}
        self.snap = False
        self.custom = ((), ())
        self.guides = (None, None)
        self.turn = QTransform()
        self.offset = QPointF()
        self.targets = None
        self.anchor = None
        self.delta = QPointF()
        self.preview = None

    def frame(self):
        w, h = self.data["size"]
        scale = min((self.width() - 20) / w, (self.height() - 20) / h)
        return QRectF(
            (self.width() - w * scale) / 2, (self.height() - h * scale) / 2, w * scale, h * scale
        ), scale

    def selection(self, selected, angle, factor, offset, height=None):
        if self.selected != selected:
            self.targets = None
        self.selected = selected
        self.guides = (None, None)
        self.offset = offset
        self.turn = QTransform()
        if selected:
            center = bounds([self.paths[i].controlPointRect() for i in selected]).center()
            self.turn.translate(center.x(), center.y())
            self.turn.rotate(angle)
            self.turn.scale(factor, factor if height is None else height)
            self.turn.translate(-center.x(), -center.y())

    def guide_bounds(self, index, shape):
        half = self.data["paths"][index]["width"] / 2
        return shape.controlPointRect().adjusted(-half, -half, half, half)

    def drag(self, offset, scale):
        self.guides = (None, None)
        if not self.snap or not self.selected:
            return offset
        width, height = self.data["size"]
        if self.targets is None:
            xs, ys = list(anchors(0, width)), list(anchors(0, height))
            for i, path in enumerate(self.paths):
                if i not in self.selected:
                    r = self.guide_bounds(i, path)
                    xs.extend(anchors(r.left(), r.right()))
                    ys.extend(anchors(r.top(), r.bottom()))
            if self.node is not None:
                for i, (pt, _) in enumerate(self.geometry(QPointF())[1]):
                    if i != self.node:
                        xs.append(pt.x())
                        ys.append(pt.y())
            self.targets = xs, ys
        box = bounds([self.guide_bounds(i, self.turn.map(self.paths[i])) for i in self.selected])
        if self.node is not None:
            pt = self.geometry(QPointF())[1][self.node][0]
            box = QRectF(pt, pt)

        def align(axis, lo, hi, delta, limit):
            for targets in (self.custom[axis], self.targets[axis]):
                value, guide = snap_axis(targets, lo, hi, delta, scale, limit)
                if guide is not None:
                    return value, guide
            return delta, None

        x, gx = align(0, box.left(), box.right(), offset.x(), width)
        y, gy = align(1, box.top(), box.bottom(), offset.y(), height)
        self.guides = gx, gy
        return QPointF(x, y)

    def geometry(self, offset):
        row = self.data["paths"][next(iter(self.selected))]
        copy = dict(row, commands=[list(cmd) for cmd in row["commands"]])
        points = []
        for index, (cmd, j, control) in enumerate(nodes(copy)):
            if index == self.node:
                cmd[j] += offset.x()
                cmd[j + 1] += offset.y()
            points.append((QPointF(cmd[j], cmd[j + 1]), control))
        return copy, points

    def handles(self, painter, shape, points, scale):
        painter.setPen(QPen(QColor("#006bad"), 1 / scale, Qt.PenStyle.DashLine))
        for i in range(1, shape.elementCount()):
            if shape.elementAt(i).isCurveTo():
                start, first, second, end = [
                    QPointF(e.x, e.y) for e in map(shape.elementAt, range(i - 1, i + 3))
                ]
                painter.drawLine(start, first)
                painter.drawLine(second, end)
        radius = 4 / scale
        for i in [*(j for j in range(len(points)) if j != self.node), self.node]:
            pt, control = points[i]
            painter.setBrush(QColor("#d31d75" if i == self.node else "white"))
            painter.setPen(QPen(QColor("#003e64"), 1.5 / scale))
            if control:
                painter.drawRect(QRectF(pt.x() - radius, pt.y() - radius, 2 * radius, 2 * radius))
            else:
                painter.drawEllipse(pt, radius, radius)

    def paintEvent(self, event):
        rect, scale = self.frame()
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#56616c"))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(
                rect, self.preview if self.preview is not None else self.data["image"]
            )
            if self.preview is None:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setClipRect(rect)
                painter.translate(rect.topLeft())
                painter.scale(scale, scale)
                painter.setPen(QPen(QColor("#008579"), 1.25 / scale, Qt.PenStyle.DashLine))
                for x in self.custom[0]:
                    painter.drawLine(QPointF(x, 0), QPointF(x, self.data["size"][1]))
                for y in self.custom[1]:
                    painter.drawLine(QPointF(0, y), QPointF(self.data["size"][0], y))
                gx, gy = self.guides
                painter.setPen(QPen(QColor("#d31d75"), 1.5 / scale))
                if gx is not None:
                    painter.drawLine(QPointF(gx, 0), QPointF(gx, self.data["size"][1]))
                if gy is not None:
                    painter.drawLine(QPointF(0, gy), QPointF(self.data["size"][0], gy))
                offset = self.delta if self.anchor is not None else self.offset
                if self.node is None:
                    painter.translate(offset)
                else:
                    row, points = self.geometry(offset)
                for i in self.selected:
                    shape = self.turn.map(self.paths[i]) if self.node is None else outline(row)
                    painter.setPen(QPen(QColor("white"), 3 / scale))
                    painter.drawPath(shape)
                    painter.setPen(QPen(QColor("#006bad"), 2 / scale, Qt.PenStyle.DashLine))
                    painter.drawPath(shape)

                if self.node is not None:
                    self.handles(painter, shape, points, scale)

    def hit(self, point, scale, proposed=False):
        indices = (
            sorted(self.selected, reverse=True) if proposed else reversed(range(len(self.paths)))
        )
        for i in indices:
            shape = self.turn.map(self.paths[i]) if proposed else self.paths[i]
            row = self.data["paths"][i]
            if row["fill"] and shape.contains(point):
                return i
            if row["width"]:
                stroker = QPainterPathStroker()
                stroker.setWidth(max(6 / scale, row["width"]))
                if stroker.createStroke(shape).contains(point):
                    return i

    def mousePressEvent(self, event):
        rect, scale = self.frame()
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.preview is None
            and rect.contains(event.position())
        ):
            point = (event.position() - rect.topLeft()) / scale
            if self.node is not None:
                _, points = self.geometry(self.offset)
                distance, index = min(
                    ((pt - point).manhattanLength() * scale, i) for i, (pt, _) in enumerate(points)
                )
                if distance <= 10:
                    self.point_picked.emit(index)
                    self.anchor = event.position()
                    self.delta = self.base = self.offset
                return
            toggle = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            index = None
            self.base = QPointF()
            if not toggle and (not self.offset.isNull() or not self.turn.isIdentity()):
                index = self.hit(point - self.offset, scale, proposed=True)
                if index is not None:
                    self.base = self.offset
            if index is None:
                index = self.hit(point, scale)
            if index is not None:
                self.picked.emit(index, toggle)
                if not toggle:
                    self.anchor = event.position()
                    self.delta = self.offset

    def mouseMoveEvent(self, event):
        if self.anchor is not None and self.preview is None:
            scale = self.frame()[1]
            self.delta = self.drag(self.base + (event.position() - self.anchor) / scale, scale)
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.anchor is not None:
            offset = event.position() - self.anchor
            self.anchor = None
            self.delta = QPointF()
            self.update()
            if self.preview is None and offset.manhattanLength() >= 4:
                scale = self.frame()[1]
                delta = self.drag(self.base + offset / scale, scale)
                self.moved.emit(delta.x(), delta.y())
            self.guides = (None, None)


def identity(window):
    return (
        window.bridge,
        window.open_generation,
        window.model.epoch,
        window.path,
        window.index,
        window.state.get("revision"),
        window.editor,
    )


class VectorDialog(FocusDialog):
    def __init__(self, window, data):
        super().__init__(window)
        self.setWindowTitle("Edit vector path")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(840, 668)
        self.target = identity(window)
        self.pending = False
        self.approved = None
        self.canvas = Canvas(data)
        layout = QHBoxLayout(self)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)
        panel = QWidget()
        panel.setFixedWidth(276)
        layout.addWidget(panel)
        side = QVBoxLayout(panel)
        side.setSpacing(5)
        title = QLabel("Select paths")
        title.setObjectName("dialogHeading")
        side.addWidget(title)
        hint = QLabel("Ctrl-click to add paths. Drag to move. List order runs from back to front.")
        self.hint = hint
        self.path_hint = hint.text()
        hint.setWordWrap(True)
        side.addWidget(hint)
        self.path = QListWidget()
        self.path.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.path.setFixedHeight(85)
        self.path.setAccessibleName("Vector paths in paint order")
        self.members = []
        self.row_for_path = []
        groups = {}
        for i, row in enumerate(data["paths"]):
            group = row.get("group")
            if not group or group not in groups:
                groups[group] = len(self.members)
                self.members.append([])
            index = groups[group]
            self.members[index].append(i)
            self.row_for_path.append(index)
        for members in self.members:
            first = members[0]
            kind = "Filled shape" if data["paths"][first]["fill"] else "Stroke"
            if len(members) > 1:
                kind = f"Group of {len(members)} paths"
            self.path.addItem(f"{first + 1}   ·   {kind}")
        self.path.setCurrentRow(0)
        side.addWidget(self.path)
        self.points = QComboBox()
        self.points.setAccessibleName("Path point")
        self.points.hide()
        side.addWidget(self.points)
        self.point_mode = QCheckBox("Edit points")
        modes = QHBoxLayout()
        modes.addWidget(self.point_mode)
        self.custom_button = QPushButton("Custom guides…")
        self.custom_button.clicked.connect(lambda: GuideDialog(self).open())
        modes.addWidget(self.custom_button)
        side.addLayout(modes)
        tools = QHBoxLayout()
        self.snap = QCheckBox("Snap to guides")
        self.snap.setToolTip(
            "Align edges and centers with the page and other paths within six display pixels."
        )
        self.snap.toggled.connect(self.snap_changed)
        tools.addWidget(self.snap)
        self.zoom = QComboBox()
        self.zoom.setAccessibleName("Artwork zoom")
        self.zoom.addItems(["Fit", "2×", "3×", "4×"])
        self.zoom.currentIndexChanged.connect(self.zoom_changed)
        tools.addWidget(self.zoom)
        side.addLayout(tools)
        fields = QFormLayout()
        fields.setVerticalSpacing(4)
        self.fields = {}
        for key, name, low, high, default in (
            ("dx", "Right (pt)", -100000, 100000, 0),
            ("dy", "Down (pt)", -100000, 100000, 0),
            ("scale", "Width (%)", 1, 1000, 100),
            ("scale_y", "Height (%)", 1, 1000, 100),
            ("angle", "Clockwise (°)", -180, 180, 0),
        ):
            spin = QDoubleSpinBox()
            spin.setMinimumHeight(25)
            spin.setAccessibleName(name)
            spin.setRange(low, high)
            spin.setValue(default)
            fields.addRow(name, spin)
            self.fields[key] = spin
            if key in ("scale", "scale_y"):
                spin.valueChanged.connect(lambda value, axis=key: self.resize_axis(axis, value))
            else:
                spin.valueChanged.connect(self.reset)
        side.addLayout(fields)
        self.lock_ratio = QCheckBox("Keep proportions")
        self.lock_ratio.setChecked(True)
        self.lock_ratio.setToolTip(
            "Link width and height. Turning this on copies the width percentage to height."
        )
        self.lock_ratio.toggled.connect(
            lambda: self.resize_axis("scale", self.fields["scale"].value())
        )
        side.addWidget(self.lock_ratio)
        paint = QHBoxLayout()
        self.opacity = QSpinBox()
        self.opacity.setRange(0, 100)
        self.opacity.setSpecialValueText("Opacity")
        self.opacity.setSuffix("%")
        self.opacity.setAccessibleName("Path opacity")
        self.opacity.setToolTip(
            "Set fill and stroke opacity from 1 to 100%. At the minimum, keep existing opacity."
        )
        self.blend = QComboBox()
        self.blend.setAccessibleName("Blend mode")
        self.blend.addItem("Keep blend", None)
        for mode in data.get("modes", []):
            self.blend.addItem(mode, mode)
        paint.addWidget(self.opacity)
        paint.addWidget(self.blend)
        side.addLayout(paint)
        operations = QHBoxLayout()
        self.grouping = QCheckBox("Group")
        self.grouping.setToolTip(
            "Keep the selected paths together in saved copies. Other PDF editors may discard groups."
        )
        operations.addWidget(self.grouping)
        self.remove = QCheckBox("Delete")
        self.remove.setAccessibleName("Delete selected paths")
        operations.addWidget(self.remove)
        side.addLayout(operations)
        self.order = QComboBox()
        self.order.setAccessibleName("Path stacking order")
        for label, action in (
            ("Keep stacking order", None),
            ("Bring forward", "forward"),
            ("Send backward", "backward"),
            ("Bring to front", "front"),
            ("Send to back", "back"),
        ):
            self.order.addItem(label, action)
        side.addWidget(self.order)
        side.addStretch()
        self.status = QLabel()
        self.status.setWordWrap(True)
        side.addWidget(self.status)
        self.preview = QPushButton("Preview")
        self.preview.clicked.connect(self.request)
        side.addWidget(self.preview)
        buttons = QHBoxLayout()
        self.go = QPushButton("Apply")
        self.go.setObjectName("primary")
        self.go.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(self.go)
        buttons.addWidget(cancel)
        side.addLayout(buttons)
        self.path.itemSelectionChanged.connect(self.change_path)
        self.point_mode.toggled.connect(self.change_mode)
        self.canvas.point_picked.connect(self.points.setCurrentIndex)
        self.points.currentIndexChanged.connect(self.pick)
        self.canvas.picked.connect(self.select_path)
        self.canvas.moved.connect(self.move_path)
        self.opacity.valueChanged.connect(self.pick)
        self.blend.currentIndexChanged.connect(self.pick)
        self.order.currentIndexChanged.connect(self.pick)
        self.grouping.toggled.connect(self.pick)
        self.remove.toggled.connect(self.reset)
        window.bridge.failed.connect(self.failed)
        window.bridge.fatal.connect(self.reject)
        self.reset()

    def zoom_changed(self, index):
        if not index:
            self.canvas.setMinimumSize(280, 260)
            return
        w, h = self.canvas.data["size"]
        viewport = self.scroll.viewport()
        scale = min((viewport.width() - 20) / w, (viewport.height() - 20) / h) * (index + 1)
        self.canvas.setMinimumSize(round(w * scale) + 20, round(h * scale) + 20)

    def snap_changed(self, enabled):
        self.canvas.snap = enabled

    def select_path(self, index, toggle):
        index = self.row_for_path[index]
        item = self.path.item(index)
        if toggle:
            item.setSelected(not item.isSelected())
        elif not item.isSelected():
            self.path.setCurrentRow(index)
        self.path.scrollToItem(item)

    def indices(self):
        return sorted(
            i for item in self.path.selectedItems() for i in self.members[self.path.row(item)]
        )

    def move_path(self, dx, dy):
        if self.opacity.value() or self.blend.currentData():
            self.reset()
            return
        if self.pending:
            return
        self.remove.setChecked(False)
        self.fields["dx"].setValue(dx)
        self.fields["dy"].setValue(dy)

    def change_path(self):
        self.opacity.setValue(0)
        self.blend.setCurrentIndex(0)
        self.order.setCurrentIndex(0)
        self.grouping.setChecked(False)
        self.point_mode.setChecked(False)
        self.pick()

    def change_mode(self, active):
        self.path.setVisible(not active)
        self.points.setVisible(active)
        self.hint.setText(
            "Drag a round endpoint or square control point. Each edit moves one point."
            if active
            else self.path_hint
        )
        self.points.blockSignals(True)
        self.points.clear()
        if active:
            row = self.canvas.data["paths"][self.indices()[0]]
            for i, (_, _, control) in enumerate(nodes(row), 1):
                self.points.addItem(f"{i}   " + ("Control point" if control else "Endpoint"))
        self.points.blockSignals(False)
        self.pick()

    def resize_axis(self, axis, value):
        if self.lock_ratio.isChecked():
            other = self.fields["scale_y" if axis == "scale" else "scale"]
            if other.value() != value:
                other.setValue(value)
                return
        self.reset()

    def pick(self):
        self.remove.setChecked(False)
        for key, spin in self.fields.items():
            spin.setValue(100 if key in ("scale", "scale_y") else 0)
        self.reset()

    def group_action(self):
        rows = [self.path.row(item) for item in self.path.selectedItems()]
        if len(rows) == 1 and len(self.members[rows[0]]) > 1:
            return "ungroup"
        if len(rows) > 1 and all(len(self.members[i]) == 1 for i in rows):
            return "group"

    def options(self):
        return dict(
            **({"opacity": self.opacity.value()} if self.opacity.value() else {}),
            **({"blend": self.blend.currentData()} if self.blend.currentData() else {}),
            **({"order": self.order.currentData()} if self.order.currentData() else {}),
            **({"grouping": self.group_action()} if self.grouping.isChecked() else {}),
            **({"node": self.points.currentIndex()} if self.point_mode.isChecked() else {}),
            token=self.canvas.data["token"],
            position=self.indices(),
            remove=self.remove.isChecked(),
            **{
                k: v.value()
                for k, v in self.fields.items()
                if k != "scale_y" or v.value() != self.fields["scale"].value()
            },
        )

    def reset(self):
        self.approved = None
        self.go.setEnabled(False)
        indices = self.indices()
        active = self.point_mode.isChecked()
        self.canvas.node = self.points.currentIndex() if active else None
        self.canvas.targets = None
        self.canvas.selection(
            set(indices),
            self.fields["angle"].value(),
            self.fields["scale"].value() / 100,
            QPointF(self.fields["dx"].value(), self.fields["dy"].value()),
            self.fields["scale_y"].value() / 100,
        )
        self.canvas.preview = None
        self.canvas.update()
        for control in (self.path, self.points, self.canvas):
            control.setEnabled(not self.pending)
        painting = bool(self.opacity.value() or self.blend.currentData())
        ordering = bool(self.order.currentData())
        for control in (self.opacity, self.blend):
            control.setEnabled(
                not self.pending
                and not active
                and not ordering
                and not self.grouping.isChecked()
                and not self.remove.isChecked()
            )
        self.order.setEnabled(
            not painting
            and not self.pending
            and not active
            and not self.remove.isChecked()
            and not self.grouping.isChecked()
            and bool(indices)
        )
        self.point_mode.setEnabled(
            not self.pending and len(indices) == 1 and not ordering and not painting
        )
        action = self.group_action()
        grouping = self.grouping.isChecked() or ordering or painting
        self.grouping.setText("Ungroup" if action == "ungroup" else "Group")
        self.grouping.setEnabled(
            not painting
            and not self.pending
            and not ordering
            and bool(action)
            and not self.remove.isChecked()
        )
        self.canvas.setEnabled(not self.pending and (not grouping or painting))
        self.remove.setEnabled(not self.pending and not active and not grouping)
        self.lock_ratio.setEnabled(
            not self.pending and not active and not grouping and not self.remove.isChecked()
        )
        for key, spin in self.fields.items():
            spin.setEnabled(
                not self.pending
                and not self.remove.isChecked()
                and not grouping
                and (not active or key in ("dx", "dy"))
            )
        self.custom_button.setEnabled(not self.pending)
        self.preview.setText("Preview")
        self.preview.setEnabled(not self.pending and bool(indices))
        if self.pending:
            message = "Rendering…"
        elif not indices:
            message = "Select one or more paths to edit."
        elif painting:
            message = "Preview opacity and blending on the selected paths."
        elif ordering:
            message = "Preview the new stacking order before applying."
        elif grouping:
            message = (
                f"{action.capitalize()} {len(indices)} paths without changing their appearance."
            )
        elif active:
            message = "The highlighted point will move."
        elif self.remove.isChecked():
            message = f"{len(indices)} selected for deletion. Check the preview."
        else:
            message = f"{len(indices)} selected. The outline shows the proposed position."
        self.status.setText(message)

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

    def request(self):
        if self.approved:
            self.reset()
            return
        if self.pending or not self.current():
            return
        options = self.options()
        self.pending = True
        self.reset()

        def ready(data):
            if not isValid(self) or not self.pending:
                return
            self.pending = False
            self.reset()
            if not self.current() or options != self.options():
                self.status.setText("The page or settings changed. Reopen the tool.")
                return
            if data.get("token") != options["token"] or not data.get("image"):
                self.status.setText(data.get("error", "Preview unavailable."))
                return
            self.custom_button.setEnabled(False)
            self.canvas.preview = data["image"]
            self.canvas.update()
            self.approved = options
            self.preview.setText("Show original")
            self.go.setEnabled(True)
            self.status.setText(
                "Check the preview before deleting the selection."
                if options["remove"]
                else f"{options['grouping'].capitalize()} {len(options['position'])} paths. Appearance verified."
                if "grouping" in options
                else "Preview of the edited page."
            )

        window = self.parentWidget()
        window.job("vectors", ready, "Reviewing vector path", index=window.index, change=options)

    def failed(self, message):
        if self.pending:
            self.pending = False
            self.reset()
            self.status.setText(message)

    def accept(self):
        if self.current() and self.approved == self.options():
            window = self.parentWidget()
            options = self.approved
            super().accept()
            window.edit("vector", **options)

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
        if identity(window) != target:
            window.notify("The page changed. Select a path again.")
        elif "error" in data:
            window.notify(data["error"])
        else:
            VectorDialog(window, data).open()
            window.notify("Select a vector path to edit.")

    window.job("vectors", ready, "Reading vector paths", index=window.index)
