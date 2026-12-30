"""Zoom a selected point range with real renders in both reading layouts."""

import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest

from apps.zoom import _selection
from tests.test_desktop import wait
from tests.test_ink_notice import _page
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell

Ctrl = Qt.KeyboardModifier.ControlModifier


def shortcut(win, key, shift=False):
    win.canvas.setFocus()
    QTest.keyClick(win.canvas, key, Ctrl | Qt.KeyboardModifier.ShiftModifier if shift else Ctrl)
    QTest.qWait(20)
    ready(win)


@pytest.mark.parametrize("continuous", [False, True])
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_zoom_centres_selected_words(shell, source, continuous, rotate):
    original = source.read_bytes()
    shell.resize(910, 600)
    (win,) = shell.open_paths(source)
    ready(win)
    win.goto(1)
    ready(win)
    if rotate:
        for _ in range(rotate // 90):
            win.edit("rotate", angle=90)
            ready(win)
    if continuous:
        win.toggle_flow()
        ready(win)
    win.show_find()
    win.search.setText("invoice number.")
    win.find(1)
    wait(lambda: not win.busy and win.ready and bool(win.canvas.hits))
    win.select_match()
    assert win.canvas.text() == "invoice number."
    selected = win.canvas.selected
    hits = win.canvas.hits
    state = win.state.copy()
    shortcut(win, Qt.Key.Key_4)
    assert win.zoom > 4 / 3 and win.index == 1
    assert win.canvas.selected == selected and win.canvas.hits == hits
    area = _selection(win)
    viewport = win.paper.viewport()
    x, y, r, b = [round(n * win.zoom) for n in area]
    bounds = QRect(
        win.canvas.mapTo(viewport, QPoint(x, y)), win.canvas.mapTo(viewport, QPoint(r, b))
    )
    assert viewport.rect().contains(bounds)
    # Near a page edge the scrollbars can clamp the requested centre.
    for bar, delta in (
        (win.paper.horizontalScrollBar(), bounds.center().x() - viewport.rect().center().x()),
        (win.paper.verticalScrollBar(), bounds.center().y() - viewport.rect().center().y()),
    ):
        assert abs(delta) <= 2 or bar.value() in (0, bar.maximum())
    shortcut(win, Qt.Key.Key_1)
    assert win.zoom == 4 / 3 and win.percent.text() == "100%"
    assert QAccessible.queryAccessibleInterface(win.percent).text(QAccessible.Text.Name) == "100%"
    shortcut(win, Qt.Key.Key_2, shift=True)
    assert win.flow is not None if continuous else win.flow is None
    assert 0 <= viewport.width() - win.canvas.width() <= 40
    assert win.paper.horizontalScrollBar().maximum() == 0
    assert win.canvas.selected == selected and win.canvas.hits == hits
    assert win.state == state and source.read_bytes() == original


@pytest.mark.parametrize("dark", [False, True])
def test_compact_menu_and_presets(reader, app, dark):
    shell, win, reply = reader
    reply(win, 0)(_page(0))
    if dark:
        win.toggle_theme()
    win.model.refresh(100000)
    win.state["count"] = 100000
    win.count.setText(" / 100,000")
    shell.resize(900, 550)
    app.processEvents()
    # QTabWidget can reserve another four pixels around the document.
    assert win.tools.minimumSizeHint().width() <= 900 <= win.tools.width() <= 904
    assert win.percent.toolTip() and win.percent.isEnabled()
    menu = win.percent.menu()
    menu.popup(win.percent.mapToGlobal(win.percent.rect().bottomLeft()))
    wait(menu.isVisible)
    actions = {item.text().split("\t")[0]: item for item in menu.actions()}
    assert actions["100%"].isChecked() and not actions["Zoom to selection"].isEnabled()
    assert all(actions[name].isEnabled() for name in ("Fit page", "Fit width", "125%"))
    if folder := os.getenv("PDF_TEST_ZOOM_VIEW"):
        shell.grab().save(str(Path(folder) / f"zoom-{dark}.png"))
        menu.grab().save(str(Path(folder) / f"menu-{dark}.png"))
    menu.close()
    actions["125%"].trigger()
    assert win.zoom == 125 / 75 and not win.ready
    reply(win, 0)(_page(0))
    assert win.percent.text() == "125%" and win.percent.isEnabled()


@pytest.mark.parametrize("continuous", [False, True])
@pytest.mark.parametrize("intervene", [False, True])
def test_new_scrollbars_after_fit(reader, continuous, intervene):
    shell, win, reply = reader
    shell.resize(900, 550)

    def draw():
        reply(win, 0)(_page(0, size=(612, 792)))

    draw()
    if continuous:
        win.toggle_flow()
    win.canvas.selected = [[425, 624, 465, 642, "Ticket"]]
    win.canvas.selection.emit()
    win.fit()
    draw()
    QTest.qWait(20)
    viewport = win.paper.viewport()
    assert win.canvas.width() <= viewport.width() and win.canvas.height() <= viewport.height()
    win.zoom_to("selection")
    draw()
    bar = win.paper.verticalScrollBar()
    if intervene:
        bar.setValue(101)
    QTest.qWait(20)
    if intervene:
        assert abs(bar.value() - 101) <= 1
    else:
        middle = QPoint(round(445 * win.zoom), round(633 * win.zoom))
        delta = win.canvas.mapTo(viewport, middle) - viewport.rect().center()
        assert abs(delta.x()) <= 2 and abs(delta.y()) <= 2


def test_keyboard_focus_survives_pending_and_cached_zoom(app, reader):
    shell, win, reply = reader
    reply(win, 0)(_page(0))
    shell.hide()
    shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
    shell.show()
    shell.activateWindow()
    win.percent.setFocus()
    wait(win.percent.hasFocus)
    menu = win.percent.menu()

    def choose():
        for _ in range(16):
            QTest.keyClick(menu, Qt.Key.Key_Down)
            item = menu.activeAction()
            if item and item.text() == "500%":
                QTest.keyClick(menu, Qt.Key.Key_Return)
                return
        menu.close()

    for cached in (False, True):
        QTimer.singleShot(20, menu, choose)
        QTest.keyClick(win.percent, Qt.Key.Key_Space)
        QTest.qWait(30)
        assert win.percent.text() == "500%" and win.ready is cached
        if not cached:
            win.zoom_choices()
            assert not menu.actions()[0].isEnabled() and menu.actions()[-1].isEnabled()
            reply(win, 0)(_page(0))
        QTest.qWait(15)
        assert win.percent.hasFocus() and win.ready
        QTest.keyClick(win.percent, Qt.Key.Key_1, Ctrl)
        assert win.zoom == 4 / 3 and win.percent.hasFocus()


def test_stale_action_and_outside_selection(reader):
    _, win, reply = reader
    reply(win, 0)(_page(0))
    win.canvas.selected = [[2, 3, 30, 12, "Dock"]]
    win.zoom_choices()
    selection = next(a for a in win.percent.menu().actions() if a.text().startswith("Zoom to"))
    assert selection.isEnabled()
    win.goto(1)
    reply(win, 1)(_page(1))
    win.canvas.selected = [[3, 4, 18, 14, "Boat"]]
    selection.trigger()
    assert win.zoom == 4 / 3 and win.ready
    win.state["can_copy"] = False
    win.zoom_to("selection")
    assert win.zoom == 4 / 3
    win.state["can_copy"] = True
    for boxes in ([], [[3, 4, float("inf"), 10]], [[600, 3, 700, 15]]):
        win.canvas.selected = boxes
        win.zoom_to("selection")
        assert win.ready and win.zoom == 4 / 3
