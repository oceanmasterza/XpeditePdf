"""Exercise page numbering from the searchable Pages command in the real workspace."""

from pypdf import PdfReader
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.command_palette import Palette
from apps.number_pages import NumberPages
from tests.test_desktop import wait
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def _menu(win):
    menu = win.build_pages_menu()
    try:
        return {action.text().removesuffix("…"): action.isEnabled() for action in menu.actions()}
    finally:
        menu.deleteLater()


def test_command_reaches_worker_then_undo_redo_and_save(shell, source, tmp_path):
    original = source.read_bytes()
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    win.goto(1)
    ready(win)
    assert win.rotate.isEnabled()
    assert _menu(win)["Page numbers"]
    win.canvas.setFocus()
    QTest.keyClick(win.canvas, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    wait(lambda: isinstance(QApplication.activeModalWidget(), Palette))
    palette = QApplication.activeModalWidget()
    QTest.keyClicks(palette.query, "footer")
    assert palette.run.isEnabled() and palette.current().name == "Page numbers…"
    choices = []

    def choose():
        widget = QApplication.activeModalWidget()
        if isinstance(widget, NumberPages):
            widget.first.setText("2")
            widget.digits.setText("3")
            widget.prefix.setText("ISSUE-")
            widget.start.setText("9")
            choices.append((widget.first_label.text(), widget.last_label.text()))
            widget.go.click()

    timer = QTimer()
    timer.timeout.connect(choose)
    timer.start(10)
    try:
        palette.run.click()
        wait(lambda: bool(choices))
    finally:
        timer.stop()
    ready(win)
    assert choices == [("ISSUE-009", "ISSUE-010")] and win.index == 1
    assert win.state["dirty"] and win.state["numbered"]
    assert "ISSUE-009" in [word[4] for word in win.canvas.data["words"]]
    for button in (win.rotate, win.rotate_back, win.scan_button, win.batch_scan, win.edit_image):
        assert not button.isEnabled()
    actions = _menu(win)
    assert actions["Page numbers"] and actions["Extract pages"]
    assert not any(
        actions[name] for name in ("Delete page", "Reverse pages", "Append PDF", "Straighten scan")
    )
    win.undo.click()
    ready(win)
    assert not win.state["dirty"] and not win.state["numbered"]
    assert "ISSUE-009" not in [word[4] for word in win.canvas.data["words"]]
    assert win.rotate.isEnabled() and _menu(win)["Append PDF"]
    win.redo.click()
    ready(win)
    assert win.state["numbered"]
    target = tmp_path / "Printed labels.pdf"
    win.save(target)
    wait(lambda: target.exists() and not win.busy)
    assert not win.state["dirty"] and source.read_bytes() == original
    with PdfReader(target, strict=True) as saved:
        assert "ISSUE-" not in saved.pages[0].extract_text()
        assert "ISSUE-009" in saved.pages[1].extract_text()
        assert "ISSUE-010" in saved.pages[2].extract_text()
