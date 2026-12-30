"""Reach scan correction from the real Editor. No angle may apply on dismissal."""

import os
from pathlib import Path

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.command_palette import commands, release
from apps.straighten import Review
from tests.test_deskew_ocr import invoice
from tests.test_desktop import click, wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def capture(dialog, name):
    if folder := os.getenv("PDF_TEST_COMPARE"):
        assert dialog.grab().save(str(Path(folder) / f"{name}.png"))


def review():
    wait(lambda: isinstance(QApplication.activeModalWidget(), Review))
    dialog = QApplication.activeModalWidget()
    QTest.qWait(45)
    return dialog


@pytest.fixture
def tilted(tmp_path, shell):
    source = tmp_path / "Tilted invoice.pdf"
    source.write_bytes(invoice("spa", -360, 300)[0])
    (win,) = shell.open_paths(source)
    ready(win)
    click(win.switch)
    return win, source


def test_real_preview_zoom_keep_apply_and_save(tilted, tmp_path):
    win, path = tilted
    source = path.read_bytes()
    menus = []
    [item] = [entry for entry in commands(win, menus) if entry.match("deskew") is not None]
    assert not item.reason(win) and item.group == "Pages"
    item.action.trigger()
    release(menus)
    dialog = review()
    assert dialog.keep.isDefault() and not dialog.apply.isDefault()
    assert dialog.keep.hasFocus()
    field = dialog.angle
    assert field.width() >= field.fontMetrics().horizontalAdvance("−5.00°") + 4
    click(dialog.left)
    assert dialog.panels.angle == 359
    click(dialog.right)
    assert dialog.panels.angle == 364
    dialog.keep.setFocus()
    assert dialog.angle.read() == 364 and not dialog.reset.isEnabled()
    assert not win.state["dirty"] and dialog.apply.isEnabled()
    assert "91.9%" in dialog.detail.text()
    capture(dialog, "suggested")
    QTest.keyClick(dialog, Qt.Key.Key_Return)
    wait(lambda: QApplication.activeModalWidget() is None)
    assert not win.state["dirty"]
    win.toggle_theme()
    win.straighten()
    dialog = review()
    dialog.resize(620, 435)
    QTest.qWait(60)
    canvas = dialog.panels
    first = canvas.grab().toImage()
    dialog.guides.click()
    assert first != canvas.grab().toImage()
    dialog.guides.click()
    dialog.zoom.setCurrentIndex(1)
    assert canvas.zoom == 2
    canvas.setFocus()
    QTest.keyClick(canvas, Qt.Key.Key_Left)
    assert canvas.offset.x() > 0
    centre = canvas.rect().center()
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=centre)
    QTest.mouseMove(canvas, centre - QPoint(80, 22))
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=centre - QPoint(80, 22))
    assert canvas.offset.x() < 0 and canvas.anchor is None
    capture(dialog, "zoom")
    dialog.zoom.setCurrentIndex(0)
    assert canvas.offset.manhattanLength() < 0.0001
    dialog.angle.setText("0")
    assert not dialog.apply.isEnabled()
    dialog.angle.setText("-2.35")
    assert dialog.panels.angle == -235 and "counterclockwise" in dialog.detail.text()
    click(dialog.reset)
    assert dialog.panels.angle == 364
    click(dialog.apply)
    wait(lambda: win.ready and not win.busy and win.state["dirty"])
    click(win.undo)
    wait(lambda: win.ready and not win.busy and not win.state["dirty"])
    click(win.redo)
    wait(lambda: not win.busy and win.state["dirty"])
    output = tmp_path / "Corrected.pdf"
    win.save(output)
    wait(lambda: output.exists() and not win.busy)
    assert not win.state["dirty"] and path.read_bytes() == source
    page = PdfReader(output, strict=True).pages[0]
    assert float(page.get_contents().operations[1][0][1]) == pytest.approx(-0.05831584)


def test_weak_scan_manual_choice(shell, tmp_path):
    path = tmp_path / "Weak.pdf"
    path.write_bytes(invoice("eng", 400, 180)[0])
    (win,) = shell.open_paths(path)
    ready(win)
    click(win.switch)
    win.straighten()
    dialog = review()
    assert dialog.panels.angle == 0 and not dialog.apply.isEnabled()
    dialog.resize(520, 374)
    QTest.qWait(50)
    capture(dialog, "manual")
    dialog.angle.setFocus()
    dialog.angle.selectAll()
    QTest.keyClicks(dialog.angle, "-4")
    QTest.keyClick(dialog.angle, Qt.Key.Key_Tab)
    assert dialog.panels.angle == -400
    assert dialog.panels.offset == QPointF()
    click(dialog.apply)
    wait(lambda: not win.busy and win.state["dirty"])
    output = tmp_path / "Manual.pdf"
    win.save(output)
    wait(lambda: output.exists() and not win.busy)
    ops = PdfReader(output, strict=True).pages[0].get_contents().operations
    assert float(ops[1][0][1]) > 0


def test_cancel_after_worker_completed(tilted, monkeypatch):
    win, _ = tilted
    pending = []
    monkeypatch.setattr(win.bridge, "submit", lambda action, done, **kw: pending.append(done))
    monkeypatch.setattr(win.bridge, "interrupt", lambda: None)
    win.straighten()
    assert win.busy and win.straighten_request is not None
    click(win.cancel)
    pending.pop()({})
    assert "cancelled" in win.note.toolTip() and QApplication.activeModalWidget() is None
    assert win.straighten_request is None and not win.state["dirty"]


def test_superseded_and_stale_reviews(tilted, monkeypatch):
    win, _ = tilted
    pending = []
    monkeypatch.setattr(win, "job", lambda action, done, *args, **kw: pending.append(done))
    image = QImage(15, 20, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.white)
    result = dict(image=image, clockwise=200, paper=[300, 450])
    win.straighten()
    win.straighten()
    pending.pop(0)(result)
    assert QApplication.activeModalWidget() is None
    with monkeypatch.context() as patch:
        patch.setattr(win.model, "epoch", win.model.epoch + 1)
        pending.pop()(result)
    assert QApplication.activeModalWidget() is None
    win.straighten()
    pending.pop()(result)
    dialog = review()
    with monkeypatch.context() as patch:
        patch.setattr(win, "index", 1)
        click(dialog.apply)
    assert not pending and "changed" in win.note.toolTip() and not win.state["dirty"]


def test_incomplete_and_out_of_range_input_never_accept_a_prefix(tilted):
    win, _ = tilted
    win.straighten()
    dialog = review()
    field = dialog.angle
    field.setFocus()
    for typed in ("-", ".", "-.", "+", "10.00", "-5.10", "0.004", "1.", "4,726", "1e1", "1 2"):
        field.selectAll()
        QTest.keyClicks(field, typed)
        assert field.text() == typed and field.read() is None
        QTest.keyClick(field, Qt.Key.Key_Return)
        dialog.accept()
        assert dialog.isVisible() and dialog.approved is None
        assert not dialog.apply.isEnabled() and not dialog.panels.angle
    field.selectAll()
    QTest.keyClick(field, Qt.Key.Key_Backspace)
    assert field.read() is None and not dialog.apply.isEnabled()
    for valid, value in (("-1,23", -123), ("-.2", -20), ("−5", -500), ("+5.0", 500), (".25", 25)):
        field.setText(valid)
        assert dialog.panels.angle == value and field.read() == value
        assert dialog.apply.isEnabled()
    QTest.keyClick(field, Qt.Key.Key_Down)
    assert dialog.panels.angle == 20
    field.blockSignals(True)
    field.setText("1,54")
    field.blockSignals(False)
    dialog.accept()
    assert dialog.isVisible() and dialog.approved is None
    click(dialog.keep)
    assert not win.state["dirty"]


@pytest.mark.parametrize("key", [Qt.Key.Key_Space, Qt.Key.Key_Return])
def test_keyboard_review_can_reach_apply_without_changing_default(tilted, key):
    win, _ = tilted
    win.straighten()
    dialog = review()
    for _ in range(12):
        focus = QApplication.focusWidget()
        if focus is dialog.apply:
            break
        QTest.keyClick(focus, Qt.Key.Key_Tab)
    assert dialog.apply.hasFocus() and dialog.keep.isDefault()
    QTest.keyClick(dialog.apply, key)
    wait(lambda: win.ready and not win.busy and win.state["dirty"])
    click(win.undo)
    wait(lambda: win.ready and not win.busy and not win.state["dirty"])
