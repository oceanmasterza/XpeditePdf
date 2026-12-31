"""Review an atomic edit to one row of a ruled PDF table."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
)

from .paint_preview import PaintPreview
from .vectors import identity


class TableRowDialog(PaintPreview):
    kind = "table_row"
    title = "Edit table row"

    def __init__(self, w, data):
        self.data = data
        super().__init__(w)
        self.image.setFixedSize(420, 380)

    def note(self, w):
        return f"Page {w.index + 1}. Edit one or more cells in a row. The original font size and grid stay fixed. Reset changes to choose another row."

    def summary(self, w, options):
        return (
            f"Preview of row {options['row'] + 1}. Check the alignment and values before applying."
        )

    def controls(self, fields, w):
        self.table = QComboBox()
        for i, rows in enumerate(self.data["tables"], 1):
            self.table.addItem(f"Table {i} ({len(rows)} × {len(rows[0])})")
        fields.addRow("&Table", self.table)
        self.row = QComboBox()
        self.row.setMinimumContentsLength(18)
        self.row.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        fields.addRow("&Row", self.row)
        self.cells = QTableWidget(0, 2)
        self.cells.setAccessibleName("Row values")
        self.cells.setHorizontalHeaderLabels(["Original", "New value"])
        self.cells.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.cells.setMinimumSize(315, 190)
        fields.addRow(self.cells)
        buttons = QHBoxLayout()
        self.add_line = QPushButton("Add line")
        self.remove_line = QPushButton("Remove last line")
        self.restore = QPushButton("Reset changes")
        for button in (self.add_line, self.remove_line, self.restore):
            buttons.addWidget(button)
        fields.addRow(buttons)

    def connect_fields(self):
        self.table.currentIndexChanged.connect(self.populate)
        self.row.currentIndexChanged.connect(self.load_row)
        self.cells.itemChanged.connect(self.reset)
        self.cells.currentCellChanged.connect(self.line_controls)
        self.add_line.clicked.connect(lambda: self.resize_cell(1))
        self.remove_line.clicked.connect(lambda: self.resize_cell(-1))
        self.restore.clicked.connect(self.load_row)
        self.populate()

    def populate(self):
        self.row.blockSignals(True)
        self.row.clear()
        for i, row in enumerate(self.data["tables"][self.table.currentIndex()], 1):
            self.row.addItem(
                f"{i}    " + "  ·  ".join(v[:20] for v in row[:3])[:55].replace("\n", " ")
            )
        self.row.blockSignals(False)
        self.load_row()

    def load_row(self):
        self.original = self.data["tables"][self.table.currentIndex()][self.row.currentIndex()]
        self.cells.blockSignals(True)
        self.counts = [v.count("\n") + 1 for v in self.original]
        self.cells.setRowCount(sum(self.counts))
        pos = 0
        for col, value in enumerate(self.original, 1):
            lines = value.split("\n")
            for n, line in enumerate(lines, 1):
                label = str(col) if len(lines) == 1 else f"{col}.{n}"
                self.cells.setVerticalHeaderItem(pos, QTableWidgetItem(label))
                for j in range(2):
                    item = QTableWidgetItem(line)
                    if not j:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.cells.setItem(pos, j, item)
                pos += 1
        self.cells.setCurrentCell(0, 1)
        self.cells.blockSignals(False)
        self.reset()

    def selected_cell(self):
        start = 0
        for col, count in enumerate(self.counts):
            if start <= self.cells.currentRow() < start + count:
                return col, start, count
            start += count
        return None

    def line_controls(self):
        selected = self.selected_cell()
        enabled = bool(selected and not self.pending)
        self.add_line.setEnabled(enabled and selected[2] < 256)
        self.remove_line.setEnabled(enabled and selected[2] > 1)

    def resize_cell(self, delta):
        col, start, count = self.selected_cell()
        self.cells.blockSignals(True)
        if delta > 0:
            pos = start + count
            self.cells.insertRow(pos)
            old = self.original[col].split("\n")
            item = QTableWidgetItem(old[count] if count < len(old) else "")
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.cells.setItem(pos, 0, item)
            self.cells.setItem(pos, 1, QTableWidgetItem(""))
        else:
            self.cells.removeRow(start + count - 1)
        self.counts[col] += delta
        for n in range(self.counts[col]):
            label = str(col + 1) if self.counts[col] == 1 else f"{col + 1}.{n + 1}"
            self.cells.setVerticalHeaderItem(start + n, QTableWidgetItem(label))
        self.cells.setCurrentCell(start + self.counts[col] - 1, 1)
        self.cells.blockSignals(False)
        self.reset()
        self.cells.setFocus()
        if delta > 0:
            self.cells.editItem(self.cells.currentItem())

    def options(self):
        changes = []
        pos = 0
        for i, old in enumerate(self.original):
            count = self.counts[i]
            value = "\n".join(self.cells.item(j, 1).text() for j in range(pos, pos + count))
            pos += count
            if old != value:
                changes.append([i, value])
        return dict(
            token=self.data["token"],
            table=self.table.currentIndex(),
            row=self.row.currentIndex(),
            changes=changes,
        )

    def reset(self):
        self.approved = None
        self.go.setEnabled(False)
        changed = bool(self.options()["changes"])
        self.restore.setEnabled(changed and not self.pending)
        self.table.setEnabled(not changed and not self.pending)
        self.row.setEnabled(not changed and not self.pending)
        self.cells.setEnabled(not self.pending)
        self.line_controls()
        self.preview.setEnabled(changed and not self.pending)
        self.image.setText("Preparing preview…" if self.pending else "Select Preview")
        self.status.setText(
            "Preview this row before applying."
            if changed
            else "Double-click a new value to edit it. Numbers such as 2.1 identify the column and line. Empty cells use a neighboring cell’s style."
        )


def start(w):
    if not w.editor or not w.ready or w.busy or w.state.get("reason"):
        return
    target = identity(w)

    def ready(data):
        if identity(w) != target:
            w.notify("The page changed. Review the table again.")
        elif "error" in data:
            w.notify(data["error"])
        else:
            TableRowDialog(w, data).open()
            w.notify("Select a table row to edit.")

    w.job("table_row", ready, "Reading table cells", index=w.index)
