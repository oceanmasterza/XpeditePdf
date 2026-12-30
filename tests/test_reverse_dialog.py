"""Live reversal from the Pages menu and the command palette."""

import os
from pathlib import Path

import pymupdf as pdf
import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.command_palette import Palette
from apps.extract_choice import ExtractChoice
from apps.extract_choice import choose as choose_range
from tests.test_desktop import wait
from tests.test_extract_choice import app as app
from tests.test_extract_choice import ensure_visible, parent
from tests.test_reverse import verified
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("width", [356, 484])
def test_reverse_range_keyboard_and_bounds(app, dark, width):
    owner = parent(count=100000, dark=dark, index=2)
    dialog = ExtractChoice(owner, fmt="reverse")
    dialog.resize(width, dialog.sizeHint().height())
    try:
        dialog.show()
        app.processEvents()
        assert dialog.first.hasFocus() and dialog.first.selectedText() == "1"
        assert dialog.current.accessibleName() == "From here"
        assert dialog.go.accessibleName() == "Reverse pages"
        QTest.keyClick(dialog, Qt.Key.Key_H, Qt.KeyboardModifier.AltModifier)
        wait(lambda: dialog.diagram.chosen == (3, 100000))
        for text in ("", "3", "2", "100001", "not a page"):
            dialog.last.setText(text)
            QTest.keyClick(dialog.last, Qt.Key.Key_Return)
            assert dialog.isVisible() and not dialog.go.isEnabled()
            assert dialog.diagram.chosen is None and dialog.selection is None
            assert "moves" not in dialog.warning.text()
        dialog.last.setText("100000")
        app.processEvents()
        for widget in (dialog.warning, dialog.detail, dialog.go, dialog.status, dialog.cancel):
            ensure_visible(widget)
        assert dialog.width() <= width
        assert "100,000 moves to 3" in dialog.warning.text()
        assert "Save copy" in dialog.detail.text()
        if folder := os.environ.get("PDF_TEST_REVERSE"):
            assert dialog.grab().save(str(Path(folder) / f"range-{width}-{dark}.png"))
        QTest.keyClick(dialog.last, Qt.Key.Key_Return)
        assert dialog.selection == dict(first=2, last=100000)
    finally:
        dialog.reject()
        owner.close()


@pytest.mark.parametrize("fmt", ["pdf", "docx", "reverse"])
@pytest.mark.parametrize("all_pages", [False, True])
def test_immediate_enter_after_preset_never_uses_old_span(app, fmt, all_pages):
    owner = parent(count=5, index=2)
    dialog = ExtractChoice(owner, fmt=fmt)
    try:
        dialog.show()
        app.processEvents()
        if all_pages:
            dialog.set_pages(2, 3)
            key = Qt.Key.Key_A
            expected = dict(first=0, last=5)
        elif fmt == "reverse":
            key = Qt.Key.Key_H
            expected = dict(first=2, last=5)
        else:
            key = Qt.Key.Key_C
            expected = dict(first=2, last=3)
        QTest.keyClick(dialog, key, Qt.KeyboardModifier.AltModifier)
        QTest.keyClick(dialog, Qt.Key.Key_Return)
        assert dialog.selection == expected
        assert not dialog.current.isDown() and not dialog.all_pages.isDown()
    finally:
        dialog.reject()
        owner.close()


@pytest.mark.parametrize("fmt", ["pdf", "docx", "reverse"])
def test_parent_disposed_in_nested_range_dialog(app, fmt):
    owner = parent(count=5, index=2)
    QTimer.singleShot(0, owner, owner.deleteLater)
    assert choose_range(owner, fmt=fmt) is None


def pages_action(win):
    menu = win.build_pages_menu()
    try:
        (action,) = [a for a in menu.actions() if a.text().startswith("Reverse pages")]
        assert action.isEnabled()
        action.trigger()
    finally:
        menu.deleteLater()


def test_live_command_preserves_page_and_original(shell, source, tmp_path):
    original = source.read_bytes()
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    win.goto(1)
    ready(win)
    seen = []

    def choose():
        widget = QApplication.activeModalWidget()
        if isinstance(widget, ExtractChoice):
            seen.append(widget.windowTitle())
            widget.current.click()
            widget.go.click()

    win.canvas.setFocus()
    QTest.keyClick(win.canvas, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    wait(lambda: isinstance(QApplication.activeModalWidget(), Palette))
    palette = QApplication.activeModalWidget()
    QTest.keyClicks(palette.query, "reverse pages")
    assert palette.run.isEnabled() and palette.current().name == "Reverse pages…"
    timer = QTimer()
    timer.timeout.connect(choose)
    timer.start(10)
    try:
        palette.run.click()
        wait(lambda: bool(seen))
    finally:
        timer.stop()
    ready(win)
    assert seen == ["Reverse pages"] and win.index == 1 and win.state["dirty"]
    assert "3" in [word[4] for word in win.canvas.data["words"]]
    win.undo.click()
    ready(win)
    assert not win.state["dirty"]
    win.redo.click()
    ready(win)
    assert win.state["dirty"]
    output = tmp_path / "new.pdf"
    win.save(output)
    ready(win)
    assert output.exists() and not win.state["dirty"]
    verified(source, output, [0, 2, 1])
    assert source.read_bytes() == original


@pytest.mark.parametrize("changed", ["epoch", "tab", "cancel"])
def test_menu_refuses_changes_while_choosing(shell, source, changed):
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    modes = []

    def mutate():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, ExtractChoice):
            return
        modes.append(dialog.windowTitle())
        if changed == "cancel":
            dialog.reject()
            return
        if changed == "tab":
            shell.tabs.setCurrentWidget(shell._add(False))
        else:
            win.model.epoch += 1
        dialog.accept()

    QTimer.singleShot(0, win, mutate)
    pages_action(win)
    assert modes == ["Reverse pages"]
    assert not win.state["dirty"] and not win.busy


def test_one_sheet_reversal_is_unavailable(shell, tmp_path):
    source = tmp_path / "single.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.save(source)
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    palette = win.find_command()
    try:
        palette.query.setText("reverse pages")
        assert not palette.run.isEnabled() and palette.note.text() == "Need two pages"
    finally:
        palette.reject()
