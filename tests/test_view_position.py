"""Logical workspace anchors against the Reader's actual Qt canvases."""

import json

import pymupdf as pdf
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest

from apps.flow_layout import FlowLayout
from apps.view_position import capture, restore
from tests.test_ink_notice import _page
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app


def _sheet(index, size):
    # A small preview is independent of the logical dimensions of its page.
    return _page(index, size=(48, 72)) | dict(size=list(size))


def _open(reader, continuous, size=(1100, 1350)):
    _, win, reply = reader
    reply(win, 0)(_sheet(0, size))
    if continuous:
        win.toggle_flow()
    QTest.qWait(15)
    return win


def _origin(win):
    return win.canvas.mapTo(win.paper.viewport(), QPoint()).toTuple()


def _move(win, x, y):
    if win.flow is not None:
        win.flow.arrange(win.flow.geometry_map.top(win.index) + y, x)
    else:
        win.paper.horizontalScrollBar().setValue(x)
        win.paper.verticalScrollBar().setValue(y)


@pytest.mark.parametrize("continuous", [False, True])
def test_first_display_ends_at_both_edges(reader, continuous):
    _, win, reply = reader
    reply(win, 0)(_sheet(0, (940, 1280)))
    if continuous:
        win.toggle_flow()
    assert restore(win, [[1, 1], [1, 1]])
    QTest.qWait(20)
    assert capture(win) == [[1, 1], [1, 1]]


@pytest.mark.parametrize("continuous", [False, True])
def test_position_round_trip_and_edge_affinity(reader, continuous):
    shell, win, _ = reader
    _open(reader, continuous)
    page, view = win.canvas, win.paper.viewport()
    _move(win, 251, 374)
    assert _origin(win) == (-251, -374)
    anchor = json.loads(json.dumps(capture(win), allow_nan=False))
    assert anchor == [
        [(251 + view.width() / 2) / page.width(), 0.5],
        [(374 + view.height() / 2) / page.height(), 0.5],
    ]
    _move(win, 0, 0)
    start = capture(win)
    assert start == [[0, 0], [0, 0]]
    _move(win, page.width() - view.width(), page.height() - view.height())
    end = capture(win)
    assert end == [[1, 1], [1, 1]]
    assert restore(win, anchor)
    assert _origin(win) == (-251, -374)
    shell.resize(1032, 660)
    QTest.qWait(15)
    assert restore(win, anchor)
    assert _origin(win) == (
        -round(anchor[0][0] * page.width() - view.width() / 2),
        -round(anchor[1][0] * page.height() - view.height() / 2),
    )
    assert restore(win, end)
    assert _origin(win) == (view.width() - page.width(), view.height() - page.height())
    assert restore(win, start)
    QTest.qWait(15)
    assert _origin(win) == (0, 0)


@pytest.mark.parametrize("continuous", [False, True])
@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_restore_after_draw_before_new_scrollbars_settle(reader, continuous, angle):
    _, win, reply = reader
    _open(reader, continuous, (150, 100))
    with pdf.open() as doc:
        page = doc.new_page(width=1560, height=1050)
        page.set_cropbox(pdf.Rect(30, 45, 1520, 1020))
        page.set_rotation(angle)
        size = (page.rect.width, page.rect.height)
    win.goto(1)
    assert not win.ready and capture(win) is None
    reply(win, 1)(_sheet(1, size))
    anchor = [[0.60, 0.5], [0.35, 0.5]]
    assert restore(win, anchor)
    anchor[1][0] = 0
    QTest.qWait(20)
    assert win.index == 1
    x, y = _origin(win)
    view = win.paper.viewport()
    assert abs(x + win.canvas.width() * 0.60 - view.width() / 2) <= 0.5
    assert abs(y + win.canvas.height() * 0.35 - view.height() / 2) <= 0.5


def test_short_active_page_and_sparse_neighbours_beyond_native_scrollbar(reader):
    _, win, reply = reader
    _open(reader, True)
    count, index = 100_000, 99_998
    # Keep the thumbnail model small. Continuous layout owns the virtual height.
    win.state["count"] = count
    win.flow.geometry_map = geom = FlowLayout(count, (600, 18_000), win.zoom)
    win.goto(index)
    reply(win, index)(_sheet(index, (220, 105)))
    QTest.qWait(15)
    assert geom.top(index) > 2**31
    view = win.paper.viewport()
    for y in (-win.canvas.height() + 15, 41, view.height() - 13):
        _move(win, 0, -y)
        anchor = capture(win)
        assert anchor is not None and _origin(win)[1] == y
        _move(win, 0, 0)
        geom.learn(index - 1, (600, 130))
        assert restore(win, anchor)
        QTest.qWait(10)
        assert _origin(win)[1] == y
        assert win.index == index and win.flow.y == geom.top(index) - y
    win.flow.arrange(geom.top(index) - view.height())
    assert capture(win) is None


@pytest.mark.parametrize("continuous", [False, True])
def test_hidden_tab_captured_without_activation_but_not_restored(reader, continuous, tmp_path):
    shell, win, reply = reader
    _open(reader, continuous)
    (other,) = shell.open_paths(tmp_path / "Second tab.pdf")
    reply(other, 0)(_sheet(0, (610, 900)))
    QTest.qWait(10)
    # Opening a second tab adds the tab strip. Capture against that viewport.
    shell.tabs.setCurrentWidget(win)
    _move(win, 89, 125)
    saved = capture(win)
    shell.tabs.setCurrentWidget(other)
    assert saved and capture(win) == saved
    assert not restore(win, [[1, 1], [1, 1]])
    assert shell.current() is other and _origin(win) == (-89, -125)
    shell.tabs.setCurrentWidget(win)
    assert restore(win, saved)


@pytest.mark.parametrize("continuous", [False, True])
@pytest.mark.parametrize("action", ["scroll", "select", "tab", "open", "layout", "resize"])
def test_deferred_position_yields_to_intervening_action(reader, tmp_path, continuous, action):
    shell, win, reply = reader
    _open(reader, continuous, (150, 100))
    win.goto(1)
    reply(win, 1)(_sheet(1, (1000, 1100)))
    assert restore(win, [[0.5, 0.5], [0.5, 0.5]])
    if action == "scroll":
        win.paper.verticalScrollBar().setValue(99)
    elif action == "select":
        win.canvas.selected = [[10, 20, 40, 30, "Dock"]]
        win.canvas.selection.emit()
    elif action == "tab":
        (other,) = shell.open_paths(tmp_path / "Another tab.pdf")
        reply(other, 0)(_sheet(0, (600, 900)))
    elif action == "open":
        win.open_file(tmp_path / "Replacement.pdf")
        reply(win, 0)(_sheet(0, (1000, 1100)))
    elif action == "layout":
        win.toggle_flow()
    elif action == "resize":
        shell.resize(1040, 675)
    bar = win.paper.verticalScrollBar()
    before = bar.value()
    QTest.qWait(20)
    assert bar.value() == before
    if action == "scroll":
        assert before == 99
    elif action == "select":
        assert win.canvas.text() == "Dock"
    elif action == "tab":
        assert shell.current() is other
    elif action == "open":
        assert win.index == 0 and not before
    elif action == "layout":
        assert bool(win.flow) != continuous


def test_reject_stale_and_malformed_positions(reader):
    win = _open(reader, False)
    _move(win, 30, 48)
    for anchor in (
        None,
        [],
        [[], []],
        [[0, 0], 0],
        [[True, 1], [0, 0]],
        [[1, -1], [0, 0]],
        [[1, 0], [2, 1]],
        [[0, 0], [float("nan"), 0]],
        [[0, 0], [0, float("inf")]],
    ):
        assert not restore(win, anchor)
    assert _origin(win) == (-30, -48)
    win.canvas.data["index"] = 1
    assert capture(win) is None and not restore(win, [[0, 0], [0, 0]])
