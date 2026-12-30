"""Exercise the owner's bridge review samples through the desktop and PDF worker."""

import csv

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from apps.comment_list import CommentList
from apps.compare_dialog import CompareDialog
from apps.review_marks import ReviewMarks
from benchmarks.review_samples import generate
from tests.test_compare_dialog import capture, pick
from tests.test_desktop import click, wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def open_drainage_note(win):
    win.window().activateWindow()
    wait(win.window().isActiveWindow)
    QTest.keyClick(
        win.canvas,
        Qt.Key.Key_C,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
    )
    wait(lambda: isinstance(QApplication.activeModalWidget(), CommentList))
    dialog = win.review_dialog
    assert [dialog.model.index(i, 0).data() for i in range(dialog.model.rowCount())] == [
        "1",
        "3",
        "3",
    ]
    QTest.keyClicks(dialog.search, "DRAINAGE")
    assert dialog.model.rowCount() == 1 and dialog.selected() == 2
    note = dialog.preview.toPlainText()
    assert "drainage" in note.casefold()
    QTest.keyClick(dialog.search, Qt.Key.Key_Return)
    QTest.keyClick(dialog.table, Qt.Key.Key_Return)
    wait(lambda: isinstance(QApplication.activeModalWidget(), ReviewMarks))
    review = QApplication.activeModalWidget()
    assert win.ready and win.index == win.canvas.data["index"] == 2
    assert review.row == 1 and review.comment.value() == note
    assert review.comment.isReadOnly() and not review.go.isEnabled()
    QTest.keyClick(review.marks, Qt.Key.Key_PageUp, Qt.KeyboardModifier.AltModifier)
    wait(lambda: win.index == 0 and isinstance(QApplication.activeModalWidget(), ReviewMarks))
    first = QApplication.activeModalWidget()
    assert "upstream" in first.comment.value()
    click(first.close_button)
    canvas = win.canvas
    ((left, top, right, bottom),) = canvas.data["note_bounds"]
    point = QPoint(
        round((left + right) * canvas.scale / 2), round((top + bottom) * canvas.scale / 2)
    )
    win.paper.ensureVisible(point.x(), point.y())
    QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point)
    wait(lambda: isinstance(QApplication.activeModalWidget(), ReviewMarks))
    reopened = QApplication.activeModalWidget()
    assert "upstream" in reopened.comment.value() and reopened.comment.isReadOnly()
    click(reopened.close_button)
    assert win.review_dialog is None and not win.state["dirty"]


def inspect_date_change(win):
    win.window().activateWindow()
    wait(win.window().isActiveWindow)
    menu = win.build_documents_menu()
    action = next(a for a in menu.actions() if a.text().startswith("Compare PDFs with shifted"))
    assert action.isEnabled()
    action.trigger()
    menu.deleteLater()
    wait(lambda: isinstance(win.review_dialog, CompareDialog))
    dialog = win.review_dialog
    assert dialog.report.align and dialog.report.codes == "S=D="
    assert dialog.findings.isChecked() and dialog.report.rowCount() == 2
    assert dialog.report.pair(dialog.page) == (None, 0) and not dialog.go.isEnabled()
    wait(lambda: not dialog.view.canvas.image.isNull())
    assert dialog.view.canvas.sizes[0] == (0, 0)
    QTest.keyClick(dialog.table, Qt.Key.Key_Down)
    wait(lambda: bool(dialog.view.canvas.boxes))
    assert dialog.report.pair(dialog.page) == (1, 2)
    assert dialog.go.isEnabled() and "Working 2" in dialog.position.text()
    assert "Disk 3" in dialog.position.text()
    # The sole change sits within the midspan visit date on the Letter sheet.
    width, height = dialog.view.canvas.sizes[0]
    for left, top, right, bottom in dialog.view.canvas.boxes:
        assert 480 <= left * 612 / width < right * 612 / width <= 530
        assert 345 <= top * 792 / height < bottom * 792 / height <= 365
    return dialog


@pytest.mark.parametrize("editor", [False, True], ids=["reader", "editor"])
def test_sample_note_then_shifted_comparison(shell, tmp_path, monkeypatch, editor):
    original, revised, tiled = generate(tmp_path)
    assert original.name == "Bridge notes.pdf" and revised.name == "Bridge notes - revised.pdf"
    before = {p: p.read_bytes() for p in (original, revised, tiled)}
    schedule = PdfReader(original, strict=True).pages[1].extract_text()
    changed = PdfReader(revised, strict=True).pages[2].extract_text()
    assert "12 May" in schedule and schedule.replace("12 May", "19 May") == changed
    (win,) = shell.open_paths(original)
    ready(win)
    if editor:
        click(win.switch)
    assert win.editor is editor and win.state["count"] == 3 and win.index == 0
    state = win.state.copy()
    open_drainage_note(win)
    pick(monkeypatch, revised)
    dialog = inspect_date_change(win)
    click(dialog.findings)
    assert dialog.report.rowCount() == 4 and dialog.report.pair(dialog.page) == (1, 2)
    wait(lambda: bool(dialog.view.canvas.boxes))
    click(dialog.view.next)
    assert dialog.view.canvas.region == 0
    capture(dialog, f"bridge-{editor}")
    target = tmp_path / "Bridge comparison.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(target), ""))
    click(dialog.export)
    ready(win)
    assert win.review_dialog is None and win.index == 0
    with target.open(encoding="ascii", newline="") as stream:
        header, *rows = csv.reader(stream, strict=True)
    assert header[:2] == ["Working page", "File on disk page"]
    assert header[2].startswith("Suggested alignment")
    assert rows == [
        ["", "1", "Unpaired disk page"],
        ["1", "2", "No visible difference at checked resolution"],
        ["2", "3", "Appearance differs"],
        ["3", "4", "No visible difference at checked resolution"],
    ]
    # Saving closes the report. Run it again to check the jump independently.
    dialog = inspect_date_change(win)
    QTest.keyClick(dialog.table, Qt.Key.Key_Return)
    ready(win)
    assert win.review_dialog is None and win.index == win.canvas.data["index"] == 1
    assert win.path == original and win.state == state
    assert all(path.read_bytes() == data for path, data in before.items())
