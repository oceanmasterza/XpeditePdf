"""Review all split destinations before selecting a parent directory."""

import os
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QVBoxLayout,
)
from shiboken6 import isValid

from core.split_plan import parse

from .extract_choice import button, label
from .number_pages import _target
from .table_selection import RowTable
from .theme import FocusDialog


class Parts(QAbstractTableModel):
    plan = None

    def replace(self, plan):
        self.beginResetModel()
        self.plan = plan
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return self.plan.files if self.plan and not parent.isValid() else 0

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ("New PDF", "Pages", "Count")[section]

    def data(self, index, role):
        if (
            not index.isValid()
            or not self.plan
            or role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole)
        ):
            return
        first, last, name = self.plan.part(index.row())
        pages = f"{last:,}" if last - first == 1 else f"{first + 1:,}\u2013{last:,}"
        return (name, pages, f"{last - first:,}")[index.column()]


class SplitChoice(FocusDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Split into files")
        self.count = window.state["count"]
        self.resize(560, 510)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(9)
        layout.addWidget(label("Split into files", "dialogHeading"))
        self.mode = QComboBox()
        self.mode.setAccessibleName("Split method")
        self.mode.addItem("Pages per file", "fixed")
        if self.count > 1:
            self.mode.addItem("Split after pages", "after")
            self.mode.addItem("Page ranges", "ranges")
        self.values = QLineEdit()
        # Reject long input rather than splitting at a truncated boundary.
        self.values.setMaxLength(1000000)
        row = QHBoxLayout()
        row.addWidget(self.mode)
        row.addWidget(self.values, 1)
        layout.addLayout(row)
        self.help = label("", "subtitle")
        self.help.setWordWrap(True)
        layout.addWidget(self.help)
        self.status = label("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.table = RowTable()
        self.table.setAccessibleName("PDFs to create")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setTabKeyNavigation(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.table.setShowGrid(False)
        self.model = Parts(self.table)
        self.table.setModel(self.model)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 150)
        self.table.setColumnWidth(2, 80)
        layout.addWidget(self.table, 1)
        self.folder = QLineEdit(window.path.stem + " - split")
        self.folder.setAccessibleName("New folder name")
        row = QHBoxLayout()
        row.addWidget(label("New folder"))
        row.addWidget(self.folder, 1)
        layout.addLayout(row)
        warning = label(
            "Links and bookmarks are unsupported. Hidden content and metadata can remain in each PDF. Splitting cannot redact content.",
            "subtitle",
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        row = QHBoxLayout()
        row.addStretch()
        self.cancel = button("Cancel", "tool")
        self.cancel.clicked.connect(self.reject)
        self.cancel.setAutoDefault(False)
        row.addWidget(self.cancel)
        self.go = button("Choose parent folder\u2026", "primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        row.addWidget(self.go)
        layout.addLayout(row)
        self.inputs = {"fixed": "1", "ranges": "", "after": ""}
        self.method = "fixed"
        self.mode.currentIndexChanged.connect(self.change_method)
        self.values.textChanged.connect(self.refresh)
        self.folder.textChanged.connect(self.refresh)
        self.values.setText("1")
        self.change_method()

    def change_method(self):
        self.inputs[self.method] = self.values.text()
        self.method = self.mode.currentData()
        self.values.setAccessibleName(self.mode.currentText())
        example = "1, 2" if self.count == 2 else f"1, 2-{self.count}"
        self.help.setText(
            {
                "fixed": f"Choose up to {self.count:,} pages per file. The last file can be shorter.",
                "after": "Enter page numbers separated by commas. Remaining pages form the last file.",
                "ranges": f"Include every page in order. For example, {example}. Each comma starts a new PDF.",
            }[self.method]
        )
        self.values.setAccessibleDescription(self.help.text())
        self.values.setText(self.inputs[self.method])
        self.values.selectAll()
        self.refresh()

    def refresh(self):
        plan = None
        try:
            plan = parse(self.count, self.method, self.values.text())
            name = self.folder.text()
            if (
                not name.strip()
                or name in (".", "..")
                or Path(name).name != name
                or os.path.isreserved(name)
            ):
                raise ValueError("Enter a valid new folder name without a path.")
            message = f"{plan.files:,} {'PDF' if plan.files == 1 else 'PDFs'}   \u00b7   {self.count:,} {'page' if self.count == 1 else 'pages'}"
            valid = True
        except ValueError as error:
            message = str(error)
            valid = False
        self.model.replace(plan)
        self.status.setText(message)
        self.status.setAccessibleName(message)
        self.go.setEnabled(valid)

    def accept(self):
        self.refresh()
        if self.go.isEnabled():
            super().accept()


def start(window):
    identity = _target(window)
    if identity is None:
        return
    dialog = SplitChoice(window)
    try:
        if (
            dialog.exec() != QDialog.DialogCode.Accepted
            or not isValid(dialog)
            or not dialog.go.isEnabled()
        ):
            return
        plan = dialog.model.plan
        name = dialog.folder.text()
    finally:
        if isValid(dialog):
            dialog.deleteLater()
    if _target(window) != identity:
        return
    path = QFileDialog.getExistingDirectory(
        window, "Choose a parent folder for the new PDFs", str(window.path.parent)
    )
    if not path or _target(window) != identity:
        return
    window.job(
        "split",
        lambda data: window.notify(f"Created {data['files']:,} PDFs in {data['path']}"),
        "Splitting and verifying pages",
        path=str(Path(path) / name),
        **plan.arguments(),
    )
