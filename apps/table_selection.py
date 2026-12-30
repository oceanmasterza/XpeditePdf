"""Identify one selected row even when a screen reader selects only a cell."""

from PySide6.QtCore import QItemSelectionModel, QModelIndex
from PySide6.QtWidgets import QTableView


def selected_index(table):
    """Return column zero of the selected row, or an invalid index if ambiguous."""
    row = None
    for span in table.selectionModel().selection():
        if span.top() != span.bottom() or (row is not None and row != span.top()):
            return QModelIndex()
        row = span.top()
    return QModelIndex() if row is None else table.model().index(row, 0)


class RowTable(QTableView):
    """Keep navigation and review actions on the selected row."""

    def selectionChanged(self, selected, deselected):
        super().selectionChanged(selected, deselected)
        # Windows UI Automation can select a row without moving Qt's current
        # index. Do not send a second selection request or enumerate the model.
        if self.selectionMode() == self.SelectionMode.SingleSelection and selected.count() == 1:
            index = selected.first().topLeft()
            if index.isValid() and index.row() != self.currentIndex().row():
                self.selectionModel().setCurrentIndex(
                    index, QItemSelectionModel.SelectionFlag.NoUpdate
                )
