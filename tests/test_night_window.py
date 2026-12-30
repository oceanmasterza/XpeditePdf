"""Read in subdued colours without altering selections, photos or document pixels."""

import os
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QRect, Qt
from PySide6.QtGui import QAccessible, QAccessibleActionInterface, QColor, QImage, QPainter

from apps.night import recolour
from apps.view import Canvas
from tests.test_desktop import click, wait
from tests.test_ink_notice import _page
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell

PAPER = (22, 28, 34)
WHITE = (255, 255, 255)


def rgb(image, x, y):
    dpr = image.devicePixelRatio()
    return image.pixelColor(round(x * dpr), round(y * dpr)).getRgb()[:3]


def paper(win):
    return rgb(win.canvas.grab().toImage(), 10, 10)


@pytest.mark.parametrize("flow", [False, True])
def test_prior_night_request_cannot_repaint_day(reader, flow):
    _, win, reply = reader
    reply(win, 0)(_page(0))
    if flow:
        win.toggle_flow()
    click(win.reading_colours)
    reply(win, 0)(dict(_page(0), night_regions=[]))
    assert win.ready and win.night and paper(win) == PAPER
    win.goto(4)
    late = reply(win, 4)
    win.goto(0)
    assert win.ready
    click(win.reading_colours)
    assert not win.night and win.ready and paper(win) == WHITE
    win.goto(4)
    assert not win.ready
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    late(dict(_page(4), night_regions=[]))
    assert not win.ready and win.key not in win.cache
    reply(win, 4)(_page(4))
    win.goto(0)
    win.goto(4)
    assert win.ready and paper(win) == WHITE


def test_accessible_toggle_changes_reading_state(reader):
    _, win, reply = reader
    reply(win, 0)(_page(0))

    def toggle(button):
        action = QAccessible.queryAccessibleInterface(button).actionInterface()
        action.doAction(QAccessibleActionInterface.toggleAction())

    toggle(win.reading_colours)
    assert win.reading_colours.isChecked() and win.night
    reply(win, 0)(dict(_page(0), night_regions=[]))
    assert paper(win) == PAPER
    toggle(win.reading_colours)
    assert not win.reading_colours.isChecked() and not win.night and paper(win) == WHITE
    toggle(win.scroll_mode)
    assert win.scroll_mode.isChecked() and win.flow is not None
    toggle(win.scroll_mode)
    assert not win.scroll_mode.isChecked() and win.flow is None


def test_original_picture_and_selection_survive_search_edit_and_tab_change(shell, source, tmp_path):
    first, other = shell.open_paths([source, source])
    ready(first)
    first.goto(1)
    ready(first)
    first.show_find()
    first.search.setText("library")
    first.find(1)
    wait(lambda: first.ready and not first.busy and bool(first.canvas.hits))
    first.select_match()
    bar = first.paper.verticalScrollBar()
    bar.setValue(min(bar.maximum(), 90))
    before = first.canvas.grab().toImage()
    data = first.canvas.data
    words, hits = first.canvas.selected, first.canvas.hits
    assert words and first.last_query == "library"
    offset = bar.value()
    path = source.read_bytes()
    current = first.state.copy()
    click(first.reading_colours)
    ready(first)
    assert first.index == 1 and first.night and not first.dark
    assert abs(bar.value() - offset) <= 1
    assert first.canvas.selected == words and first.canvas.hits == hits
    assert first.last_query == "library" and first.select_result.isEnabled()
    assert first.canvas.data["night_regions"] and first.canvas.data["image"] == data["image"]
    after = first.canvas.grab().toImage()
    assert rgb(after, 10, 10) == PAPER
    # ReportLab uses bottom-left coordinates. The green image fills
    # (60, 242) to (260, 402) in the top-left page coordinate system.
    for x, y in [(60, 242), (140, 300), (258, 400)]:
        pos = round(x * first.zoom), round(y * first.zoom)
        assert rgb(before, *pos) == rgb(after, *pos)
    assert rgb(after, round(140 * first.zoom), round(300 * first.zoom)) == (0, 128, 0)
    if folder := os.getenv("PDF_TEST_NIGHT_VIEW"):
        shell.grab().save(str(Path(folder) / "reader.png"))
    click(first.theme)
    click(first.switch)
    assert first.editor and first.dark and first.night and first.canvas.selected == words
    assert first.state == current
    shell.tabs.setCurrentWidget(other)
    ready(other)
    assert not other.night and paper(other) == WHITE
    shell.tabs.setCurrentWidget(first)
    click(first.reading_colours)
    assert first.ready and first.dark and not first.night
    assert first.canvas.grab().toImage() == before
    assert path == source.read_bytes() and not list(tmp_path.rglob("*.dpapi"))


def test_continuous_neighbours_restore_without_rerender(shell, source, monkeypatch):
    (win,) = shell.open_paths(source)
    ready(win)
    win.zoom = 0.32
    win.render()
    ready(win)
    win.toggle_flow()
    win.toggle_night()
    ready(win)
    wait(lambda: len(win.flow.pages) == 3 and all(p.data for p in win.flow.pages.values()))
    assert all(rgb(p.grab().toImage(), 10, 10) == PAPER for p in win.flow.pages.values())
    win.navigation.pause()
    monkeypatch.setattr(win.bridge, "submit", pytest.fail)
    win.toggle_night()
    win.navigation.pause()
    assert all(rgb(p.grab().toImage(), 10, 10) == WHITE for p in win.flow.pages.values())
    assert all("night_regions" not in item for item in win.cache.values())


def test_preview_and_detail_share_the_same_mask(app):
    page = Canvas()
    data = dict(_page(0, size=(400, 260)), zoom=2, detail=True, night_regions=[[72, 40, 168, 160]])
    tile = QImage(390, 390, QImage.Format.Format_RGB888)
    tile.fill(Qt.GlobalColor.white)
    with QPainter(tile) as p:
        p.fillRect(QRect(144, 80, 192, 240), QColor("#148262"))
    page.show_page(data, 1)
    page.tiles[0, 0] = dict(image=tile, left=0, top=0, width=390, height=390, edge=390)
    page.hits = [[240, 20, 270, 40]]
    result = page.grab().toImage()
    assert rgb(result, 20, 100) == rgb(result, 300, 100) == PAPER
    assert rgb(result, 90, 100) == (20, 130, 98)
    r, g, b = rgb(result, 250, 30)
    assert r > g > b  # warm search highlight is still above this layer
    assert rgb(data["image"], 12, 12) == rgb(tile, 24, 24) == WHITE
    page.deleteLater()


@pytest.mark.parametrize(
    "boxes", [None, [], [[1, 3, 8, 11]], [[]], [[0, 0, 200, 110]], [[0, 0, 4, float("nan")]], "bad"]
)
def test_partial_paint_and_invalid_metadata(boxes):
    data = dict(_page(0, size=(60, 60)), night_regions=boxes)
    target = data["image"].copy()
    with QPainter(target) as painter:
        recolour(painter, QRect(0, 0, 32, 32), target.size(), data)
        assert painter.compositionMode() == QPainter.CompositionMode.CompositionMode_SourceOver
        assert not painter.hasClipping()
    assert rgb(target, 33, 33) == WHITE
    assert rgb(target, 22, 22) == (PAPER if boxes in ([], [[1, 3, 8, 11]]) else WHITE)
    assert rgb(target, 6, 6) == (PAPER if boxes == [] else WHITE)
