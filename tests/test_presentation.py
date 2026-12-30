"""Full-page modal controls, focus, stale replies and live serial PDF sessions."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QAccessible, QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.bridge import Bridge
from apps.presentation import BLACK, WHITE
from apps.window import Window
from tests.frozen_slides import PAGES, fixture
from tests.test_desktop import click, wait
from tests.test_ink import _ticket
from tests.test_ink_notice import _page
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app

Key = Qt.Key
ctrl = Qt.KeyboardModifier.ControlModifier
key = QTest.keyClick


def capture(widget, name):
    if folder := os.environ.get("SLIDES_CAPTURE"):
        assert widget.grab().save(str(Path(folder) / (name + ".png")))


@pytest.fixture
def window(app, monkeypatch):
    win = Window()
    win.resize(900, 590)
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)
    win.show()
    QTest.qWait(25)
    yield win
    if win.presentation is not None:
        win.presentation.reject()
    win.bridge.stop(discard=True)
    win.hide()
    win.deleteLater()
    QTest.qWait(10)
    assert not errors


def frame(dialog, number):
    wait(lambda: dialog.index == number - 1 and dialog.image is not None)
    assert dialog.number.text() == str(number)
    assert dialog.status.accessibleName() == f"Slide {number} of {dialog.count}"
    img = dialog.grab().toImage()
    return img.pixelColor(img.rect().center()).getRgb()[:3]


def test_mixed_deck_controls_and_fullscreen_worker(window, app, tmp_path):
    win = window
    path = tmp_path / "Harbour slides.pdf"
    raw = fixture()
    path.write_bytes(raw)
    assert win.slides_button.isHidden()
    win.open_file(path)
    wait(lambda: win.ready)
    worker = win.bridge.worker
    win.canvas.setFocus()
    before = win.focusWidget()
    key(win, Key.Key_F5)
    wait(lambda: win.presentation is not None)
    dialog = win.presentation
    assert dialog.isFullScreen() and app.activeModalWidget() is dialog
    assert dialog.windowTitle() == "Presentation" and dialog.screen() == win.screen()
    assert dialog.bar.isVisible() and win.model.suspended
    assert frame(dialog, 1) == pytest.approx(PAGES[0][-1], abs=1)
    capture(dialog, "first")
    for item, label in (
        (dialog.number, "Slide number"),
        (dialog.previous, "Previous slide"),
        (dialog.next, "Next slide"),
        (dialog.status, "Slide 1 of 3"),
        (dialog.end, "End presentation"),
    ):
        assert QAccessible.queryAccessibleInterface(item).text(QAccessible.Text.Name) == label
        assert dialog.bar.rect().contains(item.geometry())
    assert not dialog.previous.isEnabled()
    click(dialog.next)
    assert frame(dialog, 2) == pytest.approx(PAGES[1][-1], abs=1)
    assert dialog.image.width() > dialog.image.height()
    capture(dialog, "landscape")
    click(dialog.previous)
    assert frame(dialog, 1) == pytest.approx(PAGES[0][-1], abs=1)
    key(dialog, Key.Key_End)
    assert frame(dialog, 3) == pytest.approx(PAGES[2][-1], abs=1)
    assert not dialog.next.isEnabled()
    key(dialog, Key.Key_F6)
    assert dialog.number.selectedText() == "3"
    key(dialog.number, Key.Key_2)
    key(dialog.number, Key.Key_Return)
    assert frame(dialog, 2) == pytest.approx(PAGES[1][-1], abs=1)
    QTest.mouseClick(dialog, Qt.MouseButton.RightButton, pos=dialog.rect().center())
    assert frame(dialog, 1) == pytest.approx(PAGES[0][-1], abs=1)
    QTest.mouseClick(dialog, Qt.MouseButton.LeftButton, pos=dialog.rect().center())
    assert frame(dialog, 2) == pytest.approx(PAGES[1][-1], abs=1)
    key(dialog, Key.Key_B)
    assert dialog.bar.isHidden() and dialog.blank == BLACK
    assert frame(dialog, 2) == (0, 0, 0)
    key(dialog, Key.Key_W)
    key(dialog, Key.Key_Right)
    assert dialog.blank == WHITE and frame(dialog, 3) == (255, 255, 255)
    key(dialog, Key.Key_Space)
    assert frame(dialog, 3) == pytest.approx(PAGES[2][-1], abs=1)
    capture(dialog, "uncovered")
    key(dialog, Key.Key_G, ctrl)
    assert dialog.bar.isVisible() and dialog.number.hasFocus()
    key(dialog.number, Key.Key_Escape)
    wait(lambda: win.presentation is None)
    assert win.focusWidget() is before
    assert win.bridge.worker is worker and win.index == 0 and not win.state["dirty"]
    assert path.read_bytes() == raw and not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("flow", [False, True])
def test_reading_position_and_selection_with_unsaved_edits(window, source, flow):
    win = window
    raw = source.read_bytes()
    win.open_file(source)
    wait(lambda: win.ready)
    win.goto(1)
    wait(lambda: win.ready and win.index == 1)
    win.scale(1)
    wait(lambda: win.ready and win.zoom > 1.5)
    canvas = win.canvas
    x, y, r, b, *_ = next(w for w in canvas.data["words"] if w[4] == "library")
    point = QPoint(round((x + r) * win.zoom / 2), round((y + b) * win.zoom / 2))
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point)
    click(win.highlight)
    wait(lambda: win.ready and win.state["dirty"])
    assert canvas.text() == "library"
    if flow:
        win.toggle_flow()
        wait(lambda: win.ready and win.flow is not None and win.index == 1)
    else:
        win.paper.verticalScrollBar().setValue(90)
        win.paper.horizontalScrollBar().setValue(30)

    def position():
        return (
            win.index,
            win.zoom,
            win.paper.verticalScrollBar().value(),
            win.paper.horizontalScrollBar().value(),
            win.canvas.text(),
            win.state.copy(),
            win.model.epoch,
        )

    before = position()
    click(win.slides_button)
    dialog = win.presentation
    frame(dialog, 2)
    assert dialog.image.height() > dialog.image.width()
    capture(dialog, "highlight")
    key(dialog, Key.Key_Home)
    frame(dialog, 1)
    click(dialog.end)
    QTest.qWait(40)
    assert win.presentation is None and before == position()
    if flow:
        win.toggle_flow()
    click(win.switch)
    click(win.rotate)
    wait(lambda: win.ready and win.canvas.data["rotation"] == 90)
    before = position()
    # Offscreen Qt has no window manager to reactivate a modal dialog's owner.
    if QApplication.platformName() == "offscreen":
        win.activateWindow()
        wait(win.isActiveWindow)
    key(win, Key.Key_L, ctrl)
    wait(lambda: win.presentation is not None)
    dialog = win.presentation
    frame(dialog, 2)
    assert dialog.image.width() > dialog.image.height()
    key(dialog, Key.Key_L, ctrl)
    wait(lambda: win.presentation is None)
    assert before == position()
    capture(win, "editor")
    click(win.undo)
    wait(lambda: win.ready and win.canvas.data["rotation"] == 0)
    assert win.state["dirty"] and source.read_bytes() == raw


def test_worker_render_refusal_replaces_content_and_does_not_disable_tab(window, tmp_path):
    path = tmp_path / "Receipt.pdf"
    raw = _ticket(True)
    path.write_bytes(raw)
    window.open_file(path)
    wait(lambda: window.ready)
    click(window.slides_button)
    dialog = window.presentation
    wait(lambda: "Cannot show" in dialog.message)
    assert dialog.image is None and not window.bridge.dead
    capture(dialog, "error")
    key(dialog, Key.Key_Escape)
    assert window.presentation is None and window.ready and path.read_bytes() == raw


@pytest.fixture
def delayed(reader, monkeypatch):
    shell, doc, reply = reader
    submit = Bridge.submit
    requests = []

    def intercept(bridge, action, callback, **kwargs):
        if action == "slide":
            requests.append((callback, kwargs))
            return
        submit(bridge, action, callback, **kwargs)

    monkeypatch.setattr(Bridge, "submit", intercept)
    reply(doc, 0)(_page(0))
    doc.show_slides()
    dialog = doc.presentation
    QTest.qWait(15)
    assert requests
    yield shell, doc, dialog, requests
    if doc.presentation is not None:
        doc.presentation.reject()


def respond(call):
    callback, args = call
    image = QImage(124, 60, QImage.Format.Format_RGB888)
    image.fill(WHITE)
    callback(dict(index=args["index"], revision=args["revision"], image=image))
    return image


def test_stale_failure_and_after_close(delayed):
    shell, doc, dialog, pending = delayed
    assert dialog.status.accessibleName() == "Loading slide 1"
    original = pending[-1]
    key(dialog, Key.Key_PageDown)
    assert pending[-1][1]["index"] == 1
    respond(original)
    assert dialog.image is None
    pending[-1][0](dict(error="Private path and file name"))
    assert "Private" not in dialog.message and dialog.image is None
    key(dialog, Key.Key_PageUp)
    size = dialog.size() * dialog.devicePixelRatioF()
    _, args = pending[-1]
    assert (args["width"], args["height"]) == (size.width(), size.height())
    key(dialog, Key.Key_Period)
    respond(pending[-1])
    assert frame(dialog, 1) == (0, 0, 0)
    assert doc.presentation is dialog and dialog.blank == BLACK
    key(dialog, Key.Key_Right)
    doc.bridge.queue["slide",] = "queued"
    key(dialog, Key.Key_Escape)
    QTest.qWait(20)
    assert doc.presentation is None and ("slide",) not in doc.bridge.queue
    respond(pending[-1])


@pytest.mark.parametrize("cause", ["epoch", "revision", "switch", "terminal"])
def test_document_changes_dismiss_presentation(delayed, cause, monkeypatch):
    shell, doc, dialog, pending = delayed
    if cause == "epoch":
        doc.model.epoch += 1
    elif cause == "revision":
        doc.state["revision"] += 1
    elif cause == "switch":
        shell.open_paths(["Other tab.pdf"])
        doc.show_slides()
        assert doc.presentation is None
    else:
        monkeypatch.setattr(doc, "show_error", lambda *_: None)
        doc.bridge.disconnected(source_failed=True)
        assert doc.presentation is None
    respond(pending[-1])
    assert doc.presentation is None and not dialog.isVisible()


def test_hide_releases_inactive_dialog(delayed):
    _, doc, dialog, pending = delayed
    dialog.hide()
    wait(lambda: doc.presentation is None)
    respond(pending[-1])


def test_field_enter_and_keyboard_focus_do_not_skip_pages(delayed):
    _, doc, dialog, pending = delayed
    key(dialog, Key.Key_F6)
    dialog.number.setText("2")
    key(dialog.number, Key.Key_Return)
    assert dialog.index == 1 and dialog.number.text() == "2"
    dialog.number.setFocus()
    dialog.number.setText("999")
    key(dialog.number, Key.Key_Enter)
    assert dialog.index == 1 and dialog.number.text() == "2"
    dialog.mask.setFocus()
    dialog.hide_controls()
    assert dialog.bar.isVisible()
    key(dialog.mask, Key.Key_Return)
    assert dialog.blank == BLACK and dialog.bar.isHidden()
    key(dialog, Key.Key_Tab)
    assert dialog.bar.isVisible()
    dialog.end.setFocus()
    key(dialog.end, Key.Key_Return)
    assert doc.presentation is None


def test_wheel_accumulation_reversal_and_cooldown(delayed, monkeypatch):
    _, doc, dialog, pending = delayed
    now = [12.0]
    monkeypatch.setattr("apps.presentation.monotonic", lambda: now[0])

    def wheel(delta):
        event = QWheelEvent(
            QPointF(100, 100),
            QPointF(100, 100),
            QPoint(),
            QPoint(0, delta),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        QApplication.sendEvent(dialog, event)

    wheel(80)
    wheel(-60)
    assert dialog.index == 0
    wheel(-60)
    assert dialog.index == 1
    wheel(-120)
    assert dialog.index == 1
    now[0] += 0.2
    wheel(120)
    assert dialog.index == 0
    assert doc.index == 0


def test_bridge_latest_slide_can_match_active_request_and_cancel_queued_frame(app):
    bridge = Bridge()
    bridge.proc = True
    bridge.pipe = SimpleNamespace(send_bytes=lambda _: None)
    bridge.cancel = SimpleNamespace(clear=lambda: None)
    errors = []
    bridge.paint_error.connect(pytest.fail)
    bridge.failed.connect(pytest.fail)
    bridge.submit("slide", pytest.fail, index=0)
    bridge.submit("slide", pytest.fail, index=1)
    bridge.submit("slide", errors.append, index=0)
    assert not bridge.queue
    bridge.receive({"error": "render error"})
    assert errors == [{"error": "render error"}]
    QTest.qWait(10)
    assert not bridge.current
