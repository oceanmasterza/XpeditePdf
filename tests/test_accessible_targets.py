"""Exercise cell-level selection independent of the Qt keyboard cursor."""

import pytest
from PySide6.QtCore import QItemSelectionModel
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest

from apps.image_choice import show
from apps.recognition import OcrResults, WordReview
from tests.test_checkbox_dialog import parent as parent
from tests.test_checkbox_dialog import review
from tests.test_form_dialog import open_fields
from tests.test_form_dialog import win as win
from tests.test_image_choice import host as host
from tests.test_image_choice import images as images
from tests.test_text_choice import app as app


def select_cell(table, row):
    index = table.model().index(row, 1)
    assert index.isValid()
    table.selectionModel().select(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
    assert table.currentIndex().row() == row


def select_accessible(table, row):
    accessible = QAccessible.queryAccessibleInterface(table)
    grid = accessible.selectionInterface()
    cell = next(
        child
        for child in (accessible.child(i) for i in range(accessible.childCount()))
        if child.role() == QAccessible.Role.Cell and child.tableCellInterface().rowIndex() == row
    )
    assert grid.select(cell) and grid.isSelected(cell)
    assert table.currentIndex().row() == row


@pytest.fixture(params=[select_cell, select_accessible])
def select(request):
    return request.param


def test_image_target_resets_scope_and_preserves_occurrence(host, images, select):
    dialog = show(host, images)
    dialog.all_uses.click()
    select(dialog.table, 1)
    assert dialog.preview.current == 1 and not dialog.preview.every
    assert dialog.single.isChecked() and dialog.crop.isEnabled()
    dialog.table.clearSelection()
    assert not dialog.go.isEnabled() and not dialog.crop.isEnabled()
    dialog.accept()
    assert not host.edits
    select(dialog.table, 1)
    dialog.go.click()
    assert host.edits == [("image", dict(path="blue.png", xref=33, occurrence=9))]


def test_form_location_uses_selected_cell(win, select):
    dialog = open_fields(win)
    select(dialog.table, 2)
    assert "Page 3" in dialog.details.toPlainText()
    dialog.table.clearSelection()
    dialog.accept()
    assert not win.moves
    select(dialog.table, 2)
    dialog.go.click()
    assert len(win.moves) == 1 and win.moves[0][0] == 2


def test_checkbox_change_uses_selected_cell(parent, select):
    dialog = review(parent)
    select(dialog.table, 1)
    assert dialog.check.isChecked() and "Box" in dialog.details.toPlainText()
    dialog.check.click()
    assert dialog.model.changes() == [dict(name="Box", before=True, checked=False)]
    dialog.table.clearSelection()
    dialog.toggle()
    assert not dialog.check.isEnabled() and dialog.model.changed == {1}


def test_ocr_result_selection_opens_right_page(app, select):
    report = dict(recognized=[5], scores=[91.0], existing=[6], blank=[7])
    dialog = OcrResults(None, 5, report)
    try:
        select(dialog.table, 2)
        assert dialog.page_index() == 6
        dialog.table.clearSelection()
        assert not dialog.inspect.isEnabled() and dialog.page_index() is None
        dialog.accept()
        assert not dialog.result()
    finally:
        dialog.deleteLater()


def test_ocr_text_and_preview_follow_selected_word(host, select):
    data = dict(host.canvas.data)
    data["words"] = [
        dict(text="Alpha", confidence=42, rect=[10, 10, 80, 28], corrected=False),
        dict(text="Beta", confidence=92, rect=[10, 50, 35, 68], corrected=False),
    ]
    dialog = WordReview(host, data)
    try:
        first = dialog.crop.pixmap().width()
        select(dialog.table, 1)
        assert dialog.value.text() == "Beta" and dialog.crop.pixmap().width() < first
        QTest.keyClicks(dialog.value, "Gamma")
        assert dialog.model.edits == {1: "Gamma"}
        dialog.table.clearSelection()
        assert not dialog.value.isEnabled() and not dialog.value.text()
        dialog.update_word("wrong")
        assert dialog.model.edits == {1: "Gamma"}
    finally:
        dialog.deleteLater()
