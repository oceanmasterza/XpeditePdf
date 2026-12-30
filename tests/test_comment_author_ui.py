"""Filter untrusted PDF author labels without changing mark or export data."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from apps.comment_list import CommentList
from apps.theme import style
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app

ROWS = [
    [0, "Text", "Check the span"],
    [1, "Ink", ""],
    [2, "Text", "Check the span"],
    [2, "Text", "Check the span"],
    [3, "Text", "Recheck clearance"],
]
AUTHORS = ["", "Eva Straße", "山田", "Eva Straße", "Eva Chan"]


@pytest.fixture
def launch(app):
    owner = QWidget()
    owner.show()
    opened = []

    def show(authors=AUTHORS, dark=False):
        style(owner, dark)
        dialog = CommentList(owner, ROWS, opened.append, authors=authors)
        dialog.open()
        QTest.qWait(20)
        return dialog, opened

    yield show
    for dialog in owner.findChildren(CommentList):
        dialog.reject()
    owner.close()
    owner.deleteLater()
    QTest.qWait(10)


@pytest.mark.parametrize("authors", [None, [], [""] * 5, ["  "] * 5])
def test_no_author_information(launch, authors):
    d, _ = launch(authors)
    assert not d.author.isVisible() and not d.byline.isVisible() and not d.author_label.isVisible()
    assert d.model.rowCount() == len(ROWS) and d.model.columnCount() == 3
    assert d.search.hasFocus() and d.preview.toPlainText() == ROWS[0][2]


@pytest.mark.parametrize("dark", [False, True])
def test_combined_filters_and_original_index(launch, dark):
    d, opened = launch(dark=dark)
    d.resize(560, 342)
    QTest.qWait(30)
    assert d.width() <= 560 and d.height() <= 342
    assert d.author.isVisible() and d.author.accessibleName() and d.search.hasFocus()
    assert d.byline.isReadOnly() and not d.byline.text() and d.byline.placeholderText()
    assert d.table.horizontalScrollBar().maximum() == 0
    assert d.model.columnCount() == 3
    QTest.keyClick(d.search, Qt.Key.Key_Tab)
    assert d.kind.hasFocus()
    QTest.keyClick(d.kind, Qt.Key.Key_A, Qt.KeyboardModifier.AltModifier)
    assert d.author.hasFocus()
    d.author.setText("  STRASSE ")
    assert d.model.visible == [1, 3] and d.selected() == 1
    assert d.byline.text() == "Eva Straße" and not d.preview.toPlainText()
    d.commented.click()
    assert d.selected() == 3 and d.model.visible == [3]
    d.author.setText("eva")
    d.kind.setCurrentIndex(d.kind.findData("Text"))
    d.search.setText("span")
    assert d.model.visible == [3] and d.preview.toPlainText() == ROWS[3][2]
    d.author.clear()
    assert d.model.visible == [0, 2, 3] and d.selected() == 3
    d.author.setText("田")
    assert d.selected() == 2 and d.byline.text() == "山田"
    QTest.keyClick(d.author, Qt.Key.Key_Return)
    assert d.table.hasFocus()
    QTest.keyClick(d.table, Qt.Key.Key_Return)
    assert opened == [2]


def test_author_metadata_is_literal_and_separate_from_comments(launch):
    literal = "<b>R&D</b>\u202eabc\u2069\n\t" + "L" * 900
    authors = [literal, *AUTHORS[1:]]
    d, _ = launch(authors)
    assert d.byline.text() == r"<b>R&D</b>\u202eabc\u2069\n\t" + "L" * 900
    assert d.byline.cursorPosition() == 0 and d.author_label.text() == "Unverified author"
    assert d.preview.toPlainText() == ROWS[0][2] and d.model.rows is ROWS
    assert authors[0] == literal and d.width() <= 780
    d.author.setText("R&D")
    assert d.model.visible == [0]
    d.search.setText("R&D")
    assert d.selected() is None and not d.export.isEnabled() and not d.go.isEnabled()
    assert not d.byline.isVisible() and not d.byline.text()
    assert not d.preview.toPlainText()
    d.search.clear()
    assert d.byline.isVisible() and d.export.isEnabled()


def test_literal_backslash_and_newline_are_visibly_distinct(launch):
    d, _ = launch(["A\\nB", "A\nB", "", "", ""])
    assert d.byline.text() == r"A\\nB"
    d.table.selectRow(1)
    assert d.byline.text() == r"A\nB"


def test_existing_tab_route_to_filtered_export(launch):
    d, _ = launch()
    for control in (d.kind, d.commented, d.table, d.preview, d.export, d.go, d.dismiss, d.author):
        QTest.keyClick(d.focusWidget(), Qt.Key.Key_Tab)
        assert control.hasFocus()
