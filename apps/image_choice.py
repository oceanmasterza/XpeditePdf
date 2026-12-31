"""Pick an image placement in displayed page coordinates before choosing a file."""

from dataclasses import dataclass
from math import isfinite

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from .table_selection import RowTable, selected_index


@dataclass(frozen=True)
class Placement:
    xref: int
    occurrence: int | None
    bounds: QRectF
    pixels: str
    reason: str
    blocked: str = ""


def placements(images, size):
    """Preserve worker IDs, including nonconsecutive IDs on an individual page."""
    page = QRectF(0, 0, *size)
    if not page.isValid() or not all(map(isfinite, size)):
        raise ValueError("Invalid page bounds")
    rows = []
    seen = set()
    for image in images:
        ref = image["xref"]
        entries = image["placements"]
        if type(ref) is not int or ref <= 0 or not isinstance(entries, list):
            raise ValueError("Invalid image")
        pixels = f"{image['width']:,} × {image['height']:,}"
        for entry in entries or [image]:
            occurrence = entry["occurrence"] if entries else None
            if entries and (type(occurrence) is not int or occurrence < 0):
                raise ValueError("Invalid image placement")
            if (ref, occurrence) in seen:
                raise ValueError("Duplicate image placement")
            seen.add((ref, occurrence))
            x, y, right, bottom = entry["rect"]
            bounds = QRectF(x, y, right - x, bottom - y)
            if (
                not bounds.isValid()
                or not all(map(isfinite, bounds.getRect()))
                or not bounds.intersects(page)
            ):
                raise ValueError("Invalid image bounds")
            reason = str(image.get("reason") or "This image cannot be isolated safely.")[:300]
            blocked = str(image.get("blocked") or "")[:300]
            rows.append(Placement(ref, occurrence, bounds, pixels, reason, blocked))
    return rows


class PlacementList(QAbstractTableModel):
    headers = ("No.", "Image (px)", "Top left (pt)", "Box (pt)")

    def __init__(self, parent, rows):
        super().__init__(parent)
        self.rows = rows

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.headers[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        row = self.rows[index.row()]
        x, y, w, h = row.bounds.getRect()
        return (
            str(index.row() + 1),
            row.pixels,
            f"{x:.1f}, {y:.1f}",
            f"{w:.1f} × {h:.1f}",
        )[index.column()]


class Preview(QWidget):
    chosen = Signal(int)

    def __init__(self, data, rows, dark):
        super().__init__()
        self.image = data["image"]
        self.width_pt, self.height_pt = data["size"]
        self.rows = rows
        self.current = 0
        self.every = False
        self.dense = len(rows) > 64
        self.background = QColor("#121920" if dark else "#dde3e9")
        self.setMinimumSize(210, 240)
        self.setAccessibleName("Page preview with numbered image positions")
        self.setAccessibleDescription(
            "Use the image list to select the same positions by keyboard."
        )

    def paper(self):
        scale = min((self.width() - 24) / self.width_pt, (self.height() - 24) / self.height_pt)
        w, h = self.width_pt * scale, self.height_pt * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def box(self, index):
        paper = self.paper()
        scale = paper.width() / self.width_pt
        r = self.rows[index].bounds
        return QRectF(
            paper.left() + r.x() * scale,
            paper.top() + r.y() * scale,
            r.width() * scale,
            r.height() * scale,
        ).intersected(paper)

    def badge(self, index, box):
        width = max(22, self.fontMetrics().horizontalAdvance(str(index + 1)) + 10)
        x = max(0, min(box.x() - 4, self.width() - width - 2))
        return QRectF(x, max(1, box.y() - 9), width, 21)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        hits = []
        for i in range(len(self.rows)):
            box = self.box(i)
            numbered = not self.dense or i == self.current
            if box.contains(event.position()) or (
                numbered and self.badge(i, box).contains(event.position())
            ):
                hits.append(i)
        if hits:
            # Repeated clicks cycle through overlapping uses. The table always
            # permits direct access, even for exactly coincident placements.
            pos = hits.index(self.current) + 1 if self.current in hits else 0
            self.chosen.emit(hits[pos % len(hits)])

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), self.background)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(self.paper(), self.image)
        if self.current < 0:
            return
        selected = self.rows[self.current]
        others = [j for j in range(len(self.rows)) if j != self.current]
        if self.dense:
            # Avoid painting thousands of overlapping labels on a tiled scan.
            boxes = {False: [], True: []}
            for i in others:
                boxes[self.every and self.rows[i].xref == selected.xref].append(self.box(i))
            for active, group in boxes.items():
                if group:
                    p.setPen(QPen(QColor("#08796f" if active else "#33465a"), 2 if active else 1))
                    p.drawRects(group)
            others = []
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = p.font()
        font.setBold(True)
        p.setFont(font)
        for i in others + [self.current]:
            active = i == self.current or (self.every and self.rows[i].xref == selected.xref)
            ink = QColor("#08796f" if active else "#33465a")
            box = self.box(i)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(Qt.GlobalColor.white, 5 if active else 3))
            p.drawRect(box)
            p.setPen(
                QPen(
                    ink,
                    3 if active else 1,
                    Qt.PenStyle.SolidLine if active else Qt.PenStyle.DashLine,
                )
            )
            p.drawRect(box)
            badge = self.badge(i, box)
            p.setPen(QPen(Qt.GlobalColor.white, 1.5))
            p.setBrush(ink)
            p.drawRoundedRect(badge, 5, 5)
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(i + 1))
        p.end()


class ImageChoice(QDialog):
    def __init__(self, window, images):
        data = window.canvas.data
        rows = placements(images, data["size"])
        if data["index"] != window.index or not rows or data["image"].isNull():
            raise ValueError("Page preview unavailable")
        super().__init__(window)
        self.target = window.path, window.index, window.state["revision"], window.model.epoch
        self.setWindowTitle("Edit image")
        self.resize(850, 515)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        heading = QLabel(f"Edit an image on page {window.index + 1:,}")
        heading.setObjectName("dialogHeading")
        layout.addWidget(heading)
        instructions = QLabel("Select a box on the page or use the arrow keys in the list.")
        instructions.setObjectName("subtitle")
        layout.addWidget(instructions)

        body = QHBoxLayout()
        body.setSpacing(18)
        self.preview = Preview(data, rows, window.dark)
        body.addWidget(self.preview, 4)
        choices = QVBoxLayout()
        choices.setSpacing(10)
        self.table = RowTable()
        self.table.setAccessibleName("Image placements on this page")
        self.table.setModel(PlacementList(self.table, rows))
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setTabKeyNavigation(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(
            0, max(46, self.fontMetrics().horizontalAdvance(str(len(rows))) + 20)
        )
        self.table.setMinimumSize(400, 124)
        choices.addWidget(self.table, 1)
        title = QLabel("What should change?")
        title.setStyleSheet("font-weight:600;")
        choices.addWidget(title)
        self.single = QRadioButton("Only this placement")
        self.all_uses = QRadioButton("Every use of this image in the PDF")
        inactive = "#96a9bb" if window.dark else "#6b7b88"
        active = "#4ed2c6" if window.dark else "#08796f"
        self.setStyleSheet(
            "QRadioButton {border:1px solid transparent; padding:2px; spacing:7px;}"
            f"QRadioButton:disabled {{color:{inactive};}}"
            f"QRadioButton:focus {{border-color:{active};border-radius:4px;}}"
            "QRadioButton::indicator {width:14px;height:14px;border-radius:8px;"
            f"border:1px solid {inactive};}}"
            "QRadioButton::indicator:checked {width:6px;height:6px;"
            f"border:5px solid {active};}}"
            f"QRadioButton::indicator:disabled {{border:1px dashed {inactive};}}"
        )
        self.scope = QButtonGroup(self)
        for option in (self.single, self.all_uses):
            self.scope.addButton(option)
            choices.addWidget(option)
        self.explanation = QLabel()
        self.explanation.setWordWrap(True)
        self.explanation.setTextFormat(Qt.TextFormat.PlainText)
        self.explanation.setObjectName("subtitle")
        self.explanation.setMinimumHeight(self.fontMetrics().lineSpacing() * 3)
        choices.addWidget(self.explanation)
        body.addLayout(choices, 5)
        layout.addLayout(body, 1)
        hint = QLabel(
            "A crop keeps the remaining pixels in place. A replacement fills the box and may stretch."
        )
        hint.setWordWrap(True)
        hint.setObjectName("subtitle")
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.paint = buttons.addButton("Opacity and blend…", QDialogButtonBox.ButtonRole.ActionRole)
        self.paint.setAutoDefault(False)
        self.paint.clicked.connect(lambda: self.open_crop(paint=True))
        self.crop = buttons.addButton("Crop image…", QDialogButtonBox.ButtonRole.ActionRole)
        self.crop.setAutoDefault(False)
        self.crop.clicked.connect(lambda: self.open_crop())
        self.go = buttons.addButton("Choose replacement…", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setObjectName("primary")
        self.go.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.table.selectionModel().selectionChanged.connect(self.select)
        self.scope.buttonToggled.connect(self.refresh)
        self.preview.chosen.connect(self.pick)
        self.table.selectRow(0)
        self.table.setFocus()

    def pick(self, index):
        self.table.selectRow(index)
        self.table.setFocus()

    def select(self):
        index = selected_index(self.table)
        self.preview.current = index.row()
        if not index.isValid():
            self.scope.setExclusive(False)
            for button in (self.all_uses, self.single):
                button.setChecked(False)
                button.setEnabled(False)
            self.scope.setExclusive(True)
            self.refresh()
            return
        row = self.preview.rows[index.row()]
        supported = row.occurrence is not None and not row.blocked
        # Changing the target always discards prior document-wide intent.
        self.scope.setExclusive(False)
        self.all_uses.setChecked(False)
        self.all_uses.setEnabled(not row.blocked)
        self.single.setEnabled(supported)
        self.single.setChecked(supported)
        self.scope.setExclusive(True)
        self.refresh()

    def refresh(self):
        if self.preview.current < 0:
            self.preview.every = False
            self.explanation.setText("Select an image placement.")
            self.go.setEnabled(False)
            self.crop.setEnabled(False)
            self.paint.setEnabled(False)
            self.preview.update()
            return
        row = self.preview.rows[self.preview.current]
        self.preview.every = self.all_uses.isChecked() and not row.blocked
        if row.blocked:
            text = row.blocked
        elif self.preview.every:
            text = "This includes uses on other pages and uses outside the preview. You’ll be asked to confirm."
        elif row.occurrence is None:
            text = f"{row.reason} Only document-wide replacement is available for this image."
        else:
            text = "Other placements of this image will stay unchanged."
        self.explanation.setText(text)
        self.go.setEnabled(
            not row.blocked
            and self.matches_selection()
            and (self.preview.every or (self.single.isChecked() and row.occurrence is not None))
        )
        self.crop.setEnabled(self.go.isEnabled() and not self.preview.every)
        self.paint.setEnabled(self.crop.isEnabled())
        self.preview.update()

    def matches_selection(self):
        return (
            self.preview.current >= 0 and selected_index(self.table).row() == self.preview.current
        )

    def open_crop(self, *, paint=False):
        if (
            not self.isVisible()
            or not self.crop.isEnabled()
            or not self.matches_selection()
            or not self.current()
        ):
            return
        from .crop_choice import show as show_crop

        row = self.preview.rows[self.preview.current]
        if row.blocked or row.occurrence is None or not self.single.isChecked():
            return
        parent = self.parentWidget()
        super().accept()
        if paint:
            from .image_paint import ImagePaintDialog

            ImagePaintDialog(parent, row).open()
        else:
            show_crop(parent, row)

    def current(self):
        win = self.parentWidget()
        if (
            win.ready
            and not win.busy
            and not getattr(getattr(win, "bridge", None), "dead", False)
            and not win.state.get("reason")
            and self.target == (win.path, win.index, win.state.get("revision"), win.model.epoch)
        ):
            return True
        self.reject()
        win.notify("The page changed. Choose Edit image again.")
        return False

    def accept(self):
        if not self.go.isEnabled() or not self.matches_selection() or not self.current():
            return
        row = self.preview.rows[self.preview.current]
        every = self.all_uses.isChecked()
        if not every and (row.occurrence is None or not self.single.isChecked()):
            return
        path = QFileDialog.getOpenFileName(
            self, "Replacement image", "", "Images (*.png *.jpg *.jpeg *.webp)"
        )[0]
        if not path or not self.current():
            return
        if not every:
            self.apply(row, path, False)
            return
        warning = QMessageBox(QMessageBox.Icon.Warning, "Replace image", "", parent=self)
        warning.setTextFormat(Qt.TextFormat.PlainText)
        warning.setText("Replace every use of this image?")
        warning.setInformativeText(
            "This will change the selected image throughout the PDF, including on other pages."
        )
        replace = warning.addButton("Replace every use", QMessageBox.ButtonRole.DestructiveRole)
        cancel = warning.addButton(QMessageBox.StandardButton.Cancel)
        warning.setDefaultButton(cancel)
        warning.setEscapeButton(cancel)
        warning.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        def confirmed():
            if warning.clickedButton() is replace:
                self.apply(row, path, True)

        warning.finished.connect(confirmed)
        warning.open()

    def apply(self, row, path, every):
        if (
            not self.isVisible()
            or not self.go.isEnabled()
            or not self.matches_selection()
            or not self.current()
            or self.preview.rows[self.preview.current] is not row
            or every != self.all_uses.isChecked()
        ):
            return
        window = self.parentWidget()
        super().accept()
        if every:
            window.edit("image", xref=row.xref, path=path)
        else:
            window.edit("image", xref=row.xref, path=path, occurrence=row.occurrence)


def show(window, images):
    if not images:
        window.notify("No replaceable images found on this page.")
        return None
    try:
        dialog = ImageChoice(window, images)
    except (KeyError, ValueError, TypeError, OverflowError):
        window.notify("Could not verify the image placements on this page.")
        return None
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.open()
    window.notify("Choose an image to edit.")
    return dialog
