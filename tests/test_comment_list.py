"""Filtering and selection stay local to the verified document mark list."""

import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from apps.comment_list import CommentList
from apps.theme import style
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app

ROWS = [
    [0, "Highlight", ""],
    [1, "Text", "Check the Straße label.\nUse the new site plan."],
    [4, "Ink", "Verify the north gate clearance."],
    [4, "Text", "Check the Straße label.\nUse the new site plan."],
    [4, "Text", "Check the Straße label.\nUse the new site plan."],
    [15, "Squiggly", "Confirm the section number."],
    [15, "Underline", "   "],
    [20, "StrikeOut", "Remove the old delivery address."],
]


@pytest.fixture
def show(app):
    parent = QWidget()
    parent.show()
    calls = []

    def launch(rows=ROWS, dark=False):
        style(parent, dark)
        dialog = CommentList(parent, rows, lambda row: calls.append((row, dialog.isVisible())))
        dialog.open()
        QTest.qWait(20)
        return dialog, calls

    yield launch
    for dialog in parent.findChildren(CommentList):
        dialog.reject()
    parent.close()
    parent.deleteLater()
    QTest.qWait(10)


@pytest.mark.parametrize("dark", [False, True])
def test_compact_and_keyboard(show, dark):
    dialog, calls = show(dark=dark)
    dialog.resize(560, 342)
    QTest.qWait(30)
    assert dialog.width() <= 560 and dialog.height() <= 342
    assert dialog.table.horizontalScrollBar().maximum() == 0
    assert dialog.preview.isReadOnly() and dialog.search.hasFocus()
    assert dialog.table.accessibleName() and dialog.preview.accessibleName()
    assert dialog.search.accessibleName() and dialog.kind.accessibleName()
    assert dialog.model.rowCount() == 8 and dialog.selected() == 0
    assert dialog.model.index(5, 1).data() == "Wavy underline"
    assert dialog.model.index(7, 0).data() == "21"
    assert dialog.model.index(0, 2).data() == "No comment"
    assert dialog.model.index(1, 2).data() == ROWS[1][2].replace("\n", " ")
    QTest.keyClick(dialog.search, Qt.Key.Key_Return)
    assert dialog.table.hasFocus()
    QTest.keyClick(dialog.table, Qt.Key.Key_Down)
    assert dialog.preview.toPlainText() == ROWS[1][2]
    if folder := os.getenv("PDF_TEST_COMMENT_LIST"):
        assert dialog.grab().save(str(Path(folder) / f"comments-{dark}.png"))
    QTest.keyClick(dialog.table, Qt.Key.Key_Return)
    assert calls == [(1, False)]
    assert QApplication.activeModalWidget() is None


def test_duplicate_text_filter_and_original_index(show):
    d, calls = show()
    d.commented.click()
    assert d.model.rowCount() == 6
    d.search.setText("STRASSE")
    assert d.model.rowCount() == 3
    d.table.setCurrentIndex(d.model.index(2, 0))
    assert d.selected() == 4
    d.kind.setCurrentIndex(d.kind.findData("Text"))
    d.search.clear()
    d.commented.click()
    assert d.selected() == 4
    assert d.model.index(2, 1).data(Qt.ItemDataRole.AccessibleTextRole) == "Note"
    d.go.click()
    assert calls == [(4, False)]


def test_combined_filters_empty_result_cancel_and_reopen(show):
    d, calls = show()
    d.search.setText("gate")
    assert d.selected() == 2
    d.kind.setCurrentIndex(d.kind.findData("Text"))
    assert not d.go.isEnabled() and not d.preview.toPlainText()
    assert d.selected() is None and "No matching" in d.detail.text()
    d.accept()
    assert d.isVisible() and not calls
    d.search.clear()
    assert d.selected() == 1
    QTest.keyClick(d.search, Qt.Key.Key_Escape)
    assert not calls
    fresh, _ = show()
    assert fresh.model.rowCount() == 8 and not fresh.search.text()
    assert fresh.kind.currentData() is None and not fresh.commented.isChecked()
    fresh.dismiss.click()
    assert not calls


def test_plain_text_and_disclosed_preview_limit(show):
    literal = '<a href="https://invalid.example">Gate</a>\n<b>Note</b>'
    note = "x" * (2_000_000 - len(literal) - 6) + "needle"
    d, calls = show([[0, "Text", literal], [1, "Highlight", note]])
    assert d.preview.toPlainText() == literal
    d.search.setText("NEEDLE")
    assert d.selected() == 1
    assert d.preview.toPlainText() == note[-4096:]
    assert f"of {len(note):,}" in d.detail.text()
    d.search.setText("Gate")
    assert "Characters" not in d.detail.text() and d.preview.toPlainText() == literal
    d.dismiss.click()
    assert not calls


def test_long_match_after_expanding_unicode_casefold(show):
    note = "ß" * 8200 + "Straße" + "x" * 5000
    d, _ = show([[1, "Text", note]])
    d.search.setText("STRASSE")
    assert d.match_offset == 8200 and "Straße" in d.preview.toPlainText()
    d.reject()


def test_last_of_fifty_thousand(show):
    rows = [[i * 2, "Highlight", "a" * 40] for i in range(50_000)]
    rows[-1][2] = "z" * 40
    d, calls = show(rows)
    assert d.model.rowCount() == 50_000
    assert d.model.index(49_999, 0).data() == "99,999"
    assert d.table.horizontalScrollBar().maximum() == 0
    d.search.setText("Z")
    assert d.summary.text() == "1 of 50,000"
    d.go.click()
    assert calls == [(49_999, False)]


def test_empty_list(show):
    d, calls = show([])
    assert not d.go.isEnabled() and not d.model.rowCount()
    d.accept()
    assert not calls and d.isVisible()


def test_double_click_and_read_only_preview(show):
    d, calls = show()
    d.search.setText("gate")
    d.preview.setFocus()
    QTest.keyClicks(d.preview, "mutate")
    assert d.preview.toPlainText() == ROWS[2][2]
    QTest.keyClick(d.preview, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert d.search.hasFocus()
    target = d.table.visualRect(d.model.index(0, 2)).center()
    QTest.mouseClick(d.table.viewport(), Qt.MouseButton.LeftButton, pos=target)
    QTest.mouseDClick(d.table.viewport(), Qt.MouseButton.LeftButton, pos=target)
    assert calls == [(2, False)]
