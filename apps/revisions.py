"""Review the current session and restore any reachable edit in one step."""

from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QVBoxLayout,
)
from shiboken6 import isValid

from .extract_choice import button, label
from .number_pages import _target
from .table_selection import RowTable, selected_index


class Steps(QAbstractTableModel):
    def __init__(self, data, parent):
        super().__init__(parent)
        self.data_set = data

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.data_set["rows"])

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else 4

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ("Step", "Change", "Page", "State")[section]
        return None

    def data(self, index, role):
        if not index.isValid() or role not in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
        ):
            return None
        d = self.data_set
        step = d["offset"] + index.row()
        name, page = d["rows"][index.row()]
        flags = []
        if step == d["current"]:
            flags.append("Current")
        if step == d["baseline"]:
            flags.append("Saved")
        if not flags and step > d["current"]:
            flags.append("Redo")
        return (str(step), name, page, ", ".join(flags))[index.column()]


class EditHistory(QDialog):
    def __init__(self, window, data):
        super().__init__(window)
        self.setWindowTitle("Edit history")
        self.restore = None
        self.browse = None
        self.entries = data
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        layout.addWidget(
            label(
                f"Edit history   /   Step {data['current']:,} of {data['latest']:,}",
                "dialogHeading",
            )
        )
        hint = label(
            "Select the state immediately after a change. Page numbers refer to the document at the time of each edit.",
            "subtitle",
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = RowTable()
        self.table.setAccessibleName("Edits in this session")
        self.table.setModel(Steps(data, self.table))
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(30)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        head.setMinimumSectionSize(66)
        head.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        head.setResizeContentsPrecision(2000)
        layout.addWidget(self.table, 1)
        nav = QHBoxLayout()
        layout.addLayout(nav)
        for title, step in (
            ("Original", 0),
            ("Current", data["current"]),
            ("Saved", data["baseline"]),
            ("Latest", data["latest"]),
        ):
            if step is None:
                continue
            self._add(nav, title, step)
        nav.addStretch()
        end = data["offset"] + len(data["rows"])
        if data["offset"]:
            self._add(nav, "Earlier", data["offset"] - 1)
        if end <= data["latest"]:
            self._add(nav, "Later", end)
        note = label(
            "You can redo later steps until you make another edit. A new edit replaces all steps after the selected one.",
            "subtitle",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.status = label("", "subtitle")
        self.status.setWordWrap(True)
        actions.addWidget(self.status, 1)
        cancel = button("Cancel", "tool")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.go = button("Restore step", "primary")
        self.go.clicked.connect(self.accept)
        self.go.setDefault(True)
        actions.addWidget(self.go)
        self.table.selectionModel().selectionChanged.connect(self.refresh)
        self.jump(data["focus"])
        self.table.setFocus()
        rect = window.screen().availableGeometry()
        self.resize(min(672, rect.width() - 32), min(506, rect.height() - 60))

    def _add(self, row, title, step):
        b = button(title, "tool")
        b.setAutoDefault(False)
        b.setToolTip(f"Select step {step:,}")
        b.clicked.connect(lambda _checked=False: self.jump(step))
        row.addWidget(b)

    def jump(self, step):
        i = step - self.entries["offset"]
        if 0 <= i < len(self.entries["rows"]):
            self.table.selectRow(i)
            self.table.scrollTo(self.table.model().index(i, 0))
        else:
            self.browse = step
            self.reject()

    def refresh(self, *_):
        index = selected_index(self.table)
        self.restore = index.row() + self.entries["offset"] if index.isValid() else None
        delta = (self.restore - self.entries["current"]) if self.restore is not None else 0
        self.go.setEnabled(bool(delta))
        self.status.setText(
            ("Redo" if delta > 0 else "Undo")
            + f" {abs(delta):,} "
            + ("change" if abs(delta) == 1 else "changes")
            if delta
            else "Current state"
            if self.restore is not None
            else "Select one step"
        )
        self.go.setAccessibleDescription(self.status.text())

    def accept(self):
        shown = self.restore
        self.refresh()
        if self.go.isEnabled() and shown == self.restore:
            super().accept()


def start(window, focus=None):
    identity = _target(window)
    if identity is None:
        return
    revision = window.state["revision"]

    def show(data):
        if _target(window) != identity or data["revision"] != revision:
            return
        dialog = EditHistory(window, data)
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            if not isValid(dialog) or _target(window) != identity:
                return
            if accepted and dialog.restore is not None:
                window.edit("restore_step", revision=revision, step=dialog.restore)
            elif dialog.browse is not None:
                start(window, dialog.browse)
            else:
                window.notify("Edit history closed. No change applied.")
        finally:
            if isValid(dialog):
                dialog.deleteLater()

    window.job("edit_history", show, "Reading edit history", revision=revision, focus=focus)
