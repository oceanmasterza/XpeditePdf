"""Rapid continuous zoom and interrupted visible-page loads on generated sheets."""

import pymupdf as pdf
import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from tests.test_flow_review import active, open_flow, select, wait
from tests.test_flow_review import viewer as viewer


def _plan(win, path):
    with pdf.open() as doc:
        for i in range(4):
            page = doc.new_page(width=1300, height=1490)
            if i == 3:
                page.draw_rect(page.rect, fill=(0.25, 0.75, 0.5), color=None)
            page.insert_text((80, 120), f"SHEET{i + 1}")
            page.insert_text((700, 800), f"TARGET{i + 1}")
        doc.save(path)
    open_flow(win, path)
    win.flow.arrange(650, 450)
    return QPoint(470, 352)


def _burst(win, point, count):
    view = win.flow.viewport()
    for _ in range(count):
        # No processing the worker reply between successive Ctrl-wheel steps.
        event = QWheelEvent(
            QPointF(point),
            QPointF(view.mapToGlobal(point)),
            QPoint(),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        QApplication.sendEvent(view, event)
    assert not win.ready and win.canvas.data is None


def _colour(win, point):
    view = win.flow.viewport()
    assert view.rect().contains(point)
    return view.grab(QRect(point, QSize(2, 2))).toImage().pixelColor(0, 0).getRgb()[:3]


@pytest.mark.parametrize("mode", ["day", "night", "restored"])
def test_burst_holds_picture_and_cursor_point_but_never_an_edit_target(viewer, tmp_path, mode):
    win = viewer
    point = _plan(win, tmp_path / "plan.pdf")
    if mode != "day":
        win.toggle_night(True)
        active(win, 0)
        assert win.canvas.data["night_regions"] == []
    if mode == "restored":
        win.toggle_night(False)
        active(win, 0)
    identity = win.model.epoch, win.state["revision"], win.night

    def location():
        pos = win.canvas.mapFrom(win.flow.viewport(), point)
        return pos.x() / win.zoom, pos.y() / win.zoom

    before, colour, zoom = location(), _colour(win, point), win.zoom
    assert min(before) > 500
    _burst(win, point, 3)
    assert _colour(win, point) == colour
    assert win.flow.viewport().childAt(point) is None
    active(win, 0)
    assert location() == pytest.approx(before, abs=1)
    assert win.zoom == pytest.approx(zoom * 1.2**3)
    assert _colour(win, point) == colour
    assert win.flow.viewport().childAt(point) is win.canvas
    assert identity == (win.model.epoch, win.state["revision"], win.night)


def test_jump_during_zoom_drops_old_picture_even_in_same_revision(viewer, tmp_path):
    win = viewer
    point = _plan(win, tmp_path / "map.pdf")
    wait(lambda: not win.bridge.current and not win.bridge.queue)
    epoch, revision, colour = win.model.epoch, win.state["revision"], _colour(win, point)
    _burst(win, point, 2)
    # Put the request on the pipe before navigating. Its late reply must not
    # clear the new request or restore the first sheet's anchor.
    win.bridge.pump()
    assert win.bridge.active == "render" and win.bridge.request["index"] == 0
    assert _colour(win, point) == colour
    win.goto(3)
    assert _colour(win, point) != colour
    active(win, 3)
    assert _colour(win, point) == pytest.approx((64, 191, 128), abs=1)
    assert (win.model.epoch, win.state["revision"]) == (epoch, revision)
    select(win, win.canvas, "SHEET4")


def test_night_change_during_zoom_discards_the_other_mode(viewer, tmp_path):
    win = viewer
    point = _plan(win, tmp_path / "plan.pdf")
    for night in (True, False):
        old = _colour(win, point)
        _burst(win, point, 2)
        assert _colour(win, point) == old
        win.toggle_night(night)
        assert _colour(win, point) != old
        active(win, 0)
        assert win.night == night and _colour(win, point) != old
        assert (win.canvas.data.get("night_regions") is not None) == night


def test_failed_visible_neighbour_does_not_hide_later_valid_pages(viewer, tmp_path):
    win, path = viewer, tmp_path / "labels.pdf"
    with pdf.open() as doc:
        for i in range(6):
            if i == 1:
                # 2.4 million points wide, outside the viewport policy.
                page = doc.new_page(width=12000, height=1)
                doc.xref_set_key(page.xref, "UserUnit", "200")
            else:
                doc.new_page(width=380, height=46).insert_text((40, 30), f"ITEM{i + 1}")
        doc.save(path)
    open_flow(win, path)
    flow = win.flow
    wait(lambda: all(i in flow.pages and flow.pages[i].data for i in (0, 2, 3, 4, 5)))
    assert win.ready and win.index == 0
    assert 1 not in flow.pages or not flow.pages[1].data
    select(win, flow.pages[5], "ITEM6")
    active(win, 5)
    errors = []
    win.bridge.paint_error.connect(errors.append)
    previous = win.reading_view()
    history = list(win.past_views)
    win.goto(1)
    wait(lambda: errors and win.bridge.request is None)
    assert "too large" in errors[-1]
    # A failed deliberate jump returns to the previous visible sheet.
    active(win, 5)
    assert previous and win.reading_view() == previous
    assert list(win.past_views) == history and not win.future_views
    assert 1 not in flow.pages or not flow.pages[1].data
    win.goto(2)
    active(win, 2)
    select(win, win.canvas, "ITEM3")
