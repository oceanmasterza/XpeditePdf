"""Compare one ruled table on the active PDF page with a text-only worksheet."""

import re
from math import isfinite
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableView,
    QVBoxLayout,
)

from .text_choice import label


class Target(NamedTuple):
    bridge: object
    path: object
    epoch: int
    revision: int
    index: int
    key: object
    flow: object


def target(win):
    if (
        not win.path
        or not win.ready
        or win.busy
        or win.bridge.dead
        or getattr(win.bridge, "stopping", False)
        or getattr(win, "print_job", None)
        or not win.navigation.active()
        or win.state.get("can_copy") is not True
        or win.state.get("reason")
        or win.state.get("dirty")
        or win.state.get("undo")
        or not 0 <= win.index < win.state["count"]
    ):
        return None
    return Target(
        win.bridge, win.path, win.model.epoch, win.state["revision"], win.index, win.key, win.flow
    )


class Table(NamedTuple):
    token: str
    crop: QRect
    rows: tuple[tuple[str, ...], ...]
    clip_cells: tuple[str, ...] = ()
    blocked: tuple[int, int] | None = None


def points(values, n):
    return (
        isinstance(values, list)
        and len(values) == n
        and all(type(v) in (int, float) and isfinite(v) for v in values)
    )


def verified(data, initial, *, fmt="xlsx"):
    """Detach text, map display points to source pixels and reject partial replies."""
    if not isinstance(data, dict) or set(data) != {
        "index",
        "revision",
        "size",
        "width",
        "height",
        "image",
        "tables",
    }:
        raise ValueError
    image, tables = data["image"], data["tables"]
    if (
        type(data["index"]) is not int
        or data["index"] != initial.index
        or type(data["revision"]) is not int
        or data["revision"] != initial.revision
        or not points(data["size"], 2)
        or min(data["size"]) <= 0
        or not isinstance(image, QImage)
        or image.isNull()
        or type(data["width"]) is not int
        or data["width"] != image.width()
        or type(data["height"]) is not int
        or data["height"] != image.height()
        or not isinstance(tables, list)
        or not 1 <= len(tables) <= 32
    ):
        raise ValueError
    w, h = data["size"]
    output = []
    seen = set()
    remaining = 512 * 1024
    for item in tables:
        required = {"rows", "box", "token"}
        if not isinstance(item, dict):
            raise ValueError
        if fmt == "csv":
            if set(item) != required | {"csv_issue"} or not isinstance(item["csv_issue"], str):
                raise ValueError
        elif fmt not in ("xlsx", "ods") or set(item) - {"clip_cells"} != required:
            raise ValueError
        token, rows, box = item["token"], item["rows"], item["box"]
        if (
            not isinstance(token, str)
            or not re.fullmatch("[0-9a-f]{64}", token)
            or token in seen
            or not points(box, 4)
            or not 0 <= box[0] < box[2] <= w
            or not 0 <= box[1] < box[3] <= h
            or not isinstance(rows, list)
            or not 2 <= len(rows) <= 256
            or not isinstance(rows[0], list)
            or not 2 <= len(rows[0]) <= 128
            or len(rows) * len(rows[0]) > 900
        ):
            raise ValueError
        seen.add(token)
        used = 0
        for row in rows:
            if not isinstance(row, list) or len(row) != len(rows[0]):
                raise ValueError
            for cell in row:
                if not isinstance(cell, str) or "\0" in cell or len(cell) > 32767:
                    raise ValueError
                used += len(cell.encode("utf8"))
                if used > min(remaining, 128 * 1024):
                    raise ValueError
        remaining -= used
        cells = item.get("clip_cells", [])
        if not isinstance(cells, list) or len(cells) > len(rows) * len(rows[0]):
            raise ValueError
        if cells:
            addresses = {
                f"{column(j)}{i}" for i, row in enumerate(rows, 1) for j in range(len(row))
            }
            for address in cells:
                if not isinstance(address, str) or address not in addresses:
                    raise ValueError
                addresses.remove(address)
        x0, y0, x1, y1 = box
        crop = QRectF(
            x0 / w * image.width(),
            y0 / h * image.height(),
            (x1 - x0) / w * image.width(),
            (y1 - y0) / h * image.height(),
        )
        rect = crop.toAlignedRect().intersected(image.rect())
        if rect.isEmpty():
            raise ValueError
        blocked = None
        if issue := item.get("csv_issue"):
            blocked = next(
                (
                    (i, j)
                    for i, row in enumerate(rows)
                    for j in range(len(row))
                    if f"{column(j)}{i + 1}" == issue
                ),
                None,
            )
            if blocked is None:
                raise ValueError
        output.append(Table(token, rect, tuple(tuple(row) for row in rows), tuple(cells), blocked))
    return QImage(image), output


def column(number):
    prefix, letter = divmod(number, 26)
    return (chr(64 + prefix) if prefix else "") + chr(65 + letter)


def toggle(text, description):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.setObjectName("languageChoice")
    button.setCheckable(True)
    button.setAccessibleDescription(description)
    button.setStyleSheet("QPushButton {padding:3px 8px;}")
    return button


class Cells(QAbstractTableModel):
    rows = ()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() or not self.rows else len(self.rows[0])

    def headerData(self, section, orientation, role):
        if role == Qt.ItemDataRole.DisplayRole:
            return column(section) if orientation == Qt.Orientation.Horizontal else str(section + 1)

    def data(self, index, role):
        if index.isValid() and role in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
        ):
            return self.rows[index.row()][index.column()]

    def show(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class Source(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("Source table")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setObjectName("scanPreview")
        self.picture = QLabel()
        self.picture.setScaledContents(True)
        self.setWidget(self.picture)
        self.actual = False
        self.setMinimumSize(128, 70)

    def crop(self, image, rect):
        self.picture.setPixmap(QPixmap.fromImage(image.copy(rect)))
        self.fit(self.actual)
        self.verticalScrollBar().setValue(0)
        self.horizontalScrollBar().setValue(0)

    def fit(self, actual):
        self.actual = actual
        pix = self.picture.pixmap()
        if pix.isNull():
            return
        width = pix.width() if actual else min(2 * pix.width(), max(1, self.viewport().width()))
        # Fit the last few rows of a short table. A long table still scrolls
        # vertically at reading width instead of collapsing into a tiny image.
        available = self.maximumViewportSize()
        fitted = available.height() * pix.width() // pix.height()
        if not actual and fitted >= 0.8 * min(2 * pix.width(), available.width()):
            width = max(1, min(width, fitted))
        self.picture.resize(width, max(1, round(width * pix.height() / pix.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit(self.actual)


class TableChoice(QDialog):
    def __init__(self, win, initial, image, tables, *, fmt="xlsx"):
        super().__init__(win)
        self.fmt = fmt
        self.short = win.screen().availableGeometry().height() < 460
        self.csv = fmt == "csv"
        self.initial, self.image, self.tables = initial, image, tables
        self.pending = self.stopping = self.expired = self.closed = self.picking = False
        self.request = 0
        self.grace = QTimer(self)
        self.grace.setSingleShot(True)
        self.grace.timeout.connect(self.allow_dismiss)
        self.dismissed = False
        self.kind = {"csv": "CSV", "xlsx": "Excel", "ods": "ODS"}[fmt]
        self.setWindowTitle(f"Export table to {self.kind}")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.ensurePolished()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(9)
        top = QHBoxLayout()
        top.addWidget(label(f"Page {initial.index + 1:,}", "dialogHeading"))
        self.combo = QComboBox()
        self.combo.setAccessibleName("Table to export")
        self.combo.setStyleSheet("QComboBox:focus {border:1px solid #18ac9d;}")
        for i, t in enumerate(tables):
            self.combo.addItem(
                f"Table {i + 1} of {len(tables)}   ·   {len(t.rows)} rows, {len(t.rows[0])} columns"
            )
        top.addWidget(self.combo, 1)
        layout.addLayout(top)
        self.panes = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.panes.setSpacing(12)
        layout.addLayout(self.panes, 1)
        source = QVBoxLayout()
        title = QHBoxLayout()
        source_name = label("Source PDF")
        source_name.setStyleSheet("font-weight:600;")
        title.addWidget(source_name, 1)
        self.actual = toggle("Actual size", "Show the original pixels in the source preview.")
        title.addWidget(self.actual)
        source.addLayout(title)
        self.source = Source()
        source.addWidget(self.source, 1)
        self.actual.toggled.connect(self.source.fit)
        self.panes.addLayout(source, 5)
        worksheet = QVBoxLayout()
        tools = QHBoxLayout()
        grid_name = label("CSV data" if self.csv else f"{self.kind} worksheet")
        grid_name.setStyleSheet("font-weight:600;")
        grid_name.setFixedHeight(self.actual.sizeHint().height())
        tools.addWidget(grid_name, 1)
        self.stack = toggle("Stack views", "Show the PDF above the cells for a wider preview.")
        self.stack.toggled.connect(self.arrange)
        tools.addWidget(self.stack)
        worksheet.addLayout(tools)
        self.table = QTableView()
        self.table.setAccessibleName("CSV preview" if self.csv else "Worksheet preview")
        self.table.setAccessibleDescription(
            "Use the arrow keys to check each cell. Full text is below."
        )
        self.model = Cells(self)
        self.table.setModel(self.model)
        self.table.setWordWrap(False)
        self.table.setTabKeyNavigation(False)
        self.table.setMinimumSize(160, 88)
        self.table.setStyleSheet("QTableView:focus {border:1px solid #18ac9d;}")
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().setDefaultSectionSize(self.fontMetrics().height() + 13)
        self.table.horizontalHeader().setMinimumSectionSize(64)
        self.table.selectionModel().currentChanged.connect(self.selected)
        worksheet.addWidget(self.table, 1)
        self.panes.addLayout(worksheet, 6)
        detail = QHBoxLayout()
        self.address = label("")
        self.address.setWordWrap(False)
        self.address.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.address.setStyleSheet(
            "background:#08796f; color:white; font-weight:600; border-radius:4px; padding:4px;"
        )
        self.address.setMinimumWidth(self.fontMetrics().horizontalAdvance("DX256") + 8)
        detail.addWidget(self.address, 0, Qt.AlignmentFlag.AlignVCenter)
        self.value = QPlainTextEdit()
        self.value.setAccessibleName("Selected cell text")
        self.value.setReadOnly(True)
        self.value.setTabChangesFocus(True)
        self.value.setPlaceholderText("Blank cell")
        line = self.fontMetrics().lineSpacing()
        field_height = line + 14 if self.short else line * 2 + 16
        self.value.setFixedHeight(field_height)
        detail.addWidget(self.value, 1)
        layout.addLayout(detail)
        self.warning = QPlainTextEdit()
        self.warning.setObjectName("inkNotice")
        self.warning.setAccessibleName("CSV import guidance" if self.csv else "Print warning")
        self.warning.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByKeyboard
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.warning.document().setDocumentMargin(1)
        self.warning.setTabChangesFocus(True)
        self.warning.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.warning.setFixedHeight(line * 2 + (16 if self.short else 22))
        layout.addWidget(self.warning)
        actions = QHBoxLayout()
        self.status = label("", "subtitle")
        actions.addWidget(self.status, 1)
        # A native error can include a long, unbroken path. A wrapping QLabel
        # would then make the dialog wider than the screen.
        self.problem = QPlainTextEdit()
        self.problem.setAccessibleName("Export error")
        self.problem.setReadOnly(True)
        self.problem.setTabChangesFocus(True)
        self.problem.setFixedHeight(field_height)
        if self.short:
            self.status.setMinimumHeight(field_height)
        actions.addWidget(self.problem, 1)
        self.cancel = QPushButton("Close")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        actions.addWidget(self.cancel)
        self.save = QPushButton("Save " + self.fmt.upper())
        self.save.setObjectName("primary")
        self.save.setDefault(True)
        self.save.setToolTip(self.save.text() + "   Ctrl+S")
        self.save.clicked.connect(self.accept)
        actions.addWidget(self.save)
        layout.addLayout(actions)
        self.combo.currentIndexChanged.connect(self.choose)
        self.choose(0)
        self.combo.setFocus()
        QShortcut(QKeySequence.StandardKey.Save, self, activated=self.accept)
        win.bridge.failed.connect(self.failed)
        win.bridge.fatal.connect(self.lost)
        screen = win.screen().availableGeometry()
        self.resize(
            min(980, screen.width() - 36), min(650, screen.height() - (40 if self.short else 74))
        )

    def resizeEvent(self, event):
        self.arrange()
        super().resizeEvent(event)

    def arrange(self):
        narrow = self.width() < 680
        # A stacked preview can push Save and Close below the taskbar
        # on short high-DPI displays. Keep both grids scrollable.
        compact = self.short or (narrow and not self.warning.isHidden())
        self.layout().setSpacing(3 if self.short else 4 if compact else 9)
        edge = 4 if self.short else 6 if compact else 12
        self.layout().setContentsMargins(16, edge, 16, edge)
        stacked = not self.short and (narrow or self.stack.isChecked())
        self.stack.setVisible(not narrow and not self.short)
        order = QBoxLayout.Direction
        self.panes.setDirection(order.TopToBottom if stacked else order.LeftToRight)
        self.panes.setSpacing(6 if compact else 12)
        # Keep the worksheet header and first rows visible above the warning.
        self.panes.setStretch(0, 6 if stacked and not compact else 5)
        self.panes.setStretch(1, 5 if stacked and not compact else 6)

    def choose(self, number):
        table = self.tables[number]
        self.save.setEnabled(not self.expired and not self.pending and table.blocked is None)
        self.warning.setVisible(self.csv or bool(table.clip_cells))
        notice = ""
        if self.csv:
            self.message("Comma-separated text · UTF-8")
            if table.blocked:
                row, col = table.blocked
                notice = (
                    f"CSV blocked. {column(col)}{row + 1} could be read as a formula. "
                    "Choose Export → XLSX to keep literal text."
                )
            else:
                notice = (
                    "Import all columns as text. Keep spaces. Use commas and double quotes. "
                    "Turn formulas off. Check dates and leading zeros."
                )
        else:
            self.message("Values stay as text, including formulas. Empty cells stay blank.")
        if cells := table.clip_cells:
            which = cells[0] if len(cells) == 1 else f"{len(cells)} cells"
            notice = (
                f"Printing may clip {which} at the 408 pt row limit. "
                "The workbook keeps the full text."
            )
            if len(cells) > 1:
                notice += "\nCheck " + ", ".join(cells) + "."
        self.warning.setPlainText(notice)
        self.arrange()
        self.source.crop(self.image, table.crop)
        self.source.setAccessibleDescription(f"Table {number + 1} on page {self.initial.index + 1}")
        # Do not carry the previous table's stretched final column into the next one.
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        self.model.show(table.rows)
        width = self.table.fontMetrics().horizontalAdvance
        for col, cells in enumerate(zip(*table.rows, strict=True)):
            longest = max(width(value[:64]) for value in cells)
            self.table.setColumnWidth(col, min(300, max(68, longest + 22)))
        header.setStretchLastSection(True)
        self.table.scrollToTop()
        self.table.horizontalScrollBar().setValue(0)
        index = self.model.index(*(table.blocked or (0, 0)))
        self.table.setCurrentIndex(index)
        if table.blocked:
            self.table.scrollTo(index)

    def selected(self, index):
        if index.isValid():
            self.address.setText(f"{column(index.column())}{index.row() + 1}")
            self.value.setPlainText(index.data())

    def live(self):
        if self.closed or self.expired:
            return False
        if target(self.parentWidget()) != self.initial:
            self.lost()
            return False
        return True

    def refresh(self):
        if not self.pending:
            self.grace.stop()
        self.combo.setEnabled(not self.pending and not self.expired)
        self.save.setEnabled(
            self.combo.isEnabled() and self.tables[self.combo.currentIndex()].blocked is None
        )
        self.cancel.setText("Cancel export" if self.pending else "Close")
        self.cancel.setEnabled(not self.stopping)

    def message(self, text):
        self.problem.hide()
        self.problem.clear()
        self.status.setText(text)
        self.status.show()

    def accept(self):
        if self.pending or self.picking or not self.live() or not self.save.isEnabled():
            return
        win = self.parentWidget()
        number = self.combo.currentIndex()
        if not 0 <= number < len(self.tables) or self.tables[number].blocked is not None:
            return
        path = Path(self.initial.path)
        suffix = "." + self.fmt
        proposed = path.with_name(
            f"{path.stem} - page {self.initial.index + 1} table {number + 1}{suffix}"
        )
        self.picking = True
        try:
            name, _ = QFileDialog.getSaveFileName(
                self,
                self.save.text(),
                str(proposed),
                {
                    "csv": "Comma-separated values (*.csv)",
                    "xlsx": "Excel workbooks (*.xlsx)",
                    "ods": "OpenDocument spreadsheets (*.ods)",
                }[self.fmt],
                options=QFileDialog.Option.DontConfirmOverwrite,
            )
        finally:
            self.picking = False
        if not name or not self.live() or self.combo.currentIndex() != number:
            return
        if not Path(name).suffix:
            name += suffix
        if Path(name).suffix.lower() != suffix:
            self.message(f"Choose a new file ending in {suffix}.")
            return
        self.pending = True
        self.request += 1
        request = self.request
        self.message(
            "Writing and checking CSV…" if self.csv else "Writing and checking the workbook…"
        )
        self.refresh()
        item = self.tables[number]

        def completed(data):
            if self.request != request:
                return
            if not self.closed and self.pending:
                self.saved(item, data)
            elif self.dismissed and target(win) == self.initial:
                self.dismissed = False
                win.notify("Export ended after dismissal. Check the destination before retrying.")

        win.job(
            "table_save",
            completed,
            "Exporting " + self.fmt.upper(),
            index=self.initial.index,
            revision=self.initial.revision,
            token=item.token,
            path=name,
            **({"fmt": self.fmt} if self.fmt != "xlsx" else {}),
        )

    def saved(self, item, data):
        self.pending = self.stopping = False
        if not self.live():
            return
        self.refresh()
        if isinstance(data, dict) and set(data) == {"problem"} and isinstance(data["problem"], str):
            self.status.hide()
            self.problem.setPlainText(
                data["problem"][:500] or "Export failed. Check the destination."
            )
            self.problem.show()
            self.parentWidget().notify("Export stopped. Review the table or try again.")
            self.save.setFocus()
            return
        rows, cols = len(item.rows), len(item.rows[0])
        if (
            not isinstance(data, dict)
            or set(data) != {"rows", "columns"}
            or type(data["rows"]) is not int
            or type(data["columns"]) is not int
            or (data["rows"], data["columns"]) != (rows, cols)
        ):
            self.lost()
            return
        kind = self.kind
        self.parentWidget().notify(f"Exported {rows} rows and {cols} columns to {kind}.")
        super().accept()

    def failed(self):
        if self.pending:
            self.pending = self.stopping = False
            self.refresh()
            self.message("Export stopped. Check the destination before retrying.")

    def lost(self):
        if not self.closed:
            self.expired = True
            self.pending = self.stopping = False
            self.refresh()
            self.message("Preview expired. Check any output and open the preview again.")

    def allow_dismiss(self):
        if self.pending and self.stopping and not self.closed:
            self.cancel.setText("Dismiss preview")
            self.cancel.setEnabled(True)
            self.message("Still cancelling. Export may finish even after you dismiss the preview.")

    def reject(self):
        if self.closed:
            return
        if self.pending:
            if not self.stopping:
                self.stopping = True
                self.grace.start(10_000)
                self.refresh()
                self.message("Cancelling export…")
                self.parentWidget().cancel_job()
                return
            if not self.cancel.isEnabled():
                return
            # Only the view goes away. The worker still owns the destination
            # and the tab stays busy until its normal completion callback.
            self.pending = self.stopping = False
            self.dismissed = True
            self.parentWidget().notify(
                "Still cancelling export. Check the destination before retrying."
            )
        super().reject()

    def done(self, result):
        if not self.pending:
            self.closed = True
            super().done(result)


def start(win, *, fmt="xlsx"):
    initial = target(win)
    if initial is None:
        if win.path and win.navigation.active():
            if win.state.get("undo") or win.state.get("dirty"):
                win.notify(
                    f"{fmt.upper()} needs an unedited PDF. Open the original or save and reopen a copy."
                )
            elif win.state.get("reason") or win.state.get("can_copy") is not True:
                win.notify(
                    f"{fmt.upper()} needs an unedited, unrestricted PDF that allows copying."
                )
        return

    def received(data):
        if target(win) != initial:
            return
        if win.cancelling:
            win.notify("Table preview cancelled.")
            return
        try:
            image, tables = verified(data, initial, fmt=fmt)
        except (ValueError, OverflowError):
            win.notify("Could not verify the table preview.")
            return
        win.notify("Compare one table with the original page before exporting.")
        TableChoice(win, initial, image, tables, fmt=fmt).open()

    win.job(
        "table_preview",
        received,
        "Finding tables",
        index=initial.index,
        revision=initial.revision,
        **({"fmt": fmt} if fmt != "xlsx" else {}),
    )
