"""Mocked worker and real Qt positioning for one sticky note on the visible sheet."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QAccessible, QColor, QFont, QImage, QPainter, QStandardItemModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout

from apps.sticky_note import NoteDialog, start
from apps.theme import style
from apps.view import Paper
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_marks_dialog import paste
from tests.test_text_choice import Host
from tests.test_text_choice import app as app

KEY = Qt.Key
LEFT = Qt.MouseButton.LeftButton


def preview():
    image = QImage(1080, 1440, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.white)
    with QPainter(image) as painter:

        def line(x, y, text, size):
            font = QFont("Segoe UI")
            font.setPixelSize(size)
            painter.setFont(font)
            painter.setPen(QColor("#19324a"))
            painter.drawText(x, y, text)

        painter.fillRect(80, 72, 18, 32, QColor("#08796f"))
        line(115, 100, "HARBOUR WORKS     /     SIGNALS", 31)
        line(80, 240, "Beacon inspection", 71)
        line(80, 310, "North basin    ·    Pier 2", 40)
        painter.fillRect(80, 385, 920, 10, QColor("#08796f"))
        for i, item in enumerate(("Signal lamp", "Lens cover", "Fastenings", "Power supply")):
            y = 485 + i * 137
            line(110, y, item, 44)
            line(790, y, "Pending" if i == 1 else "Ready", 41)
            painter.fillRect(80, y + 40, 920, 2, QColor("#bad4d2"))
        line(80, 1340, "INSPECTION REPORT     /    04", 30)
    return image


@pytest.fixture
def host(app, request):
    win = Host()
    win.dark = getattr(request, "param", False)
    win.editor = win.cancelling = win.bridge.stopping = False
    win.print_job = None
    win.open_generation = 9
    win.current = win
    win.workspace = SimpleNamespace(_dialogs={}, current=lambda: win.current)
    win.navigation = SimpleNamespace(active=lambda: win.current is win)
    win.model = QStandardItemModel(win)
    win.model.epoch = 2
    win.state.update(can_copy=True, count=5, dirty=True)
    win.zoom = 2.5
    win.key = (5, 3, win.zoom, win.devicePixelRatioF())
    win.paper = Paper()
    QVBoxLayout(win).addWidget(win.paper)
    win.canvas = win.paper.canvas
    win.canvas.show_page(dict(index=3, image=preview(), size=[540, 720], rotation=0, words=[]), 2.5)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    style(win, win.dark)
    win.resize(720, 480)
    win.show()
    app.processEvents()
    try:
        yield win
    finally:
        for dialog in win.findChildren(QDialog):
            dialog.reject()
        win.close()
        win.deleteLater()
        QTest.qWait(5)


def info(**options):
    return dict(index=3, revision=5, size=[540.0, 720.0], edge=16.0) | options


def opened(win, **options):
    start(win)
    assert win.calls == [("note_info", dict(index=3, revision=5))]
    win.answer(info(**options))
    QTest.qWait(10)
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, NoteDialog) and dialog.view.hasFocus()
    return dialog


def capture(dialog, name):
    if folder := os.getenv("PDF_TEST_STICKY"):
        assert dialog.grab().save(str(Path(folder) / (name + ".png")))


@pytest.mark.parametrize("host", [False, True], indirect=True)
def test_scroll_centre_arrows_preview_and_literal_comment(host):
    host.paper.horizontalScrollBar().setValue(400)
    host.paper.verticalScrollBar().setValue(520)
    vp = host.paper.viewport()
    before = host.canvas.data["image"].cacheKey()
    dialog = opened(host)
    view = dialog.view
    assert dialog.windowTitle() == "Add sticky note" and not dialog.go.isEnabled()
    assert QAccessible.queryAccessibleInterface(view).text(QAccessible.Text.Name) == "Note position"
    assert view.point.toTuple() == pytest.approx(
        ((400 + vp.width() / 2) / 2.5, (520 + vp.height() / 2) / 2.5)
    )
    assert not dialog.comment.value()
    start_point = view.point
    QTest.keyClick(view, KEY.Key_Left)
    QTest.keyClick(view, KEY.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    point = start_point + QPointF(-1, 10)
    assert view.point == point and "Top" in view.accessibleDescription()
    QTest.keyClick(view, KEY.Key_Tab)
    field = dialog.comment
    assert field.hasFocus()
    paste(field, "Check the lens cover before dusk.")
    mode = "dark" if host.dark else "light"
    capture(dialog, mode)
    dialog.resize(608, 268)
    QTest.qWait(10)
    assert dialog.width() <= 608 and dialog.height() <= 268
    assert dialog.position.width() >= dialog.position.fontMetrics().horizontalAdvance(
        dialog.position.text()
    )
    assert dialog.comment.geometry().bottom() < dialog.status.y()
    capture(dialog, mode + "-compact")
    assert view.point == point
    QTest.keyClick(field, KEY.Key_Return)
    paste(field, "  Café\u00a0€9 — 中文 ☀️ N\u0303 <hello> &  ")
    QTest.keyClick(field, KEY.Key_Tab)
    assert dialog.go.hasFocus() and dialog.go.isEnabled() and not host.edits
    QTest.keyClick(dialog.go, KEY.Key_Return)
    dialog.accept()
    assert host.edits == [
        (
            "note",
            dict(
                point=list(point.toTuple()),
                comment="Check the lens cover before dusk.\n  Café\u00a0€9 — 中文 ☀️ N\u0303 <hello> &  ",
            ),
        )
    ]
    assert host.canvas.data["image"].cacheKey() == before and not host.canvas.selected


@pytest.mark.parametrize("angle,edge", [(0, 16), (90, 32), (180, 16), (270, 32.0)])
def test_click_at_zoom_and_clamp_displayed_corners(host, angle, edge):
    host.editor = True
    data = host.canvas.data
    data["rotation"] = angle
    if angle % 180:
        data["size"] = [720, 540]
        data["image"] = data["image"].scaled(1440, 1080)
    host.canvas.show_page(data, 2.5)
    size = data["size"]
    dialog = opened(host, size=size, edge=edge)
    view = dialog.view
    start_point = view.point
    QTest.mouseClick(view, LEFT, pos=QPoint(1, 1))
    assert view.point == start_point
    for near in (True, False):
        box = view.paper()
        pos = (
            box.topLeft().toPoint() + QPoint(2, 2)
            if near
            else box.bottomRight().toPoint() - QPoint(2, 2)
        )
        QTest.mouseClick(view, LEFT, pos=pos)
        QTest.keyClick(view, KEY.Key_Left if near else KEY.Key_Right)
        assert view.point.toTuple() == tuple(edge if near else n - edge for n in size)
    QTest.keyClick(view, KEY.Key_Plus)
    dialog.plus.click()
    assert view.factor == 4
    sheet = view.paper()
    pos = view.rect().center()
    target = (
        (pos.x() - sheet.left()) * size[0] / sheet.width(),
        (pos.y() - sheet.top()) * size[1] / sheet.height(),
    )
    QTest.mouseClick(view, LEFT, pos=pos)
    assert view.point.toTuple() == pytest.approx(target)
    assert view.anchor().toTuple() == pytest.approx(pos.toTuple())
    dialog.minus.click()
    QTest.keyClick(view, KEY.Key_0)
    assert not dialog.minus.isEnabled()
    dialog.comment.setPlainText("At this point")
    dialog.go.click()
    assert host.edits[0][1]["point"] == pytest.approx(target)


def test_invalid_text_and_escape_do_not_submit(host):
    dialog = opened(host)
    for text in ("", "    ", "\n", "bad\tvalue", "A\x00B", "\u00a0"):
        dialog.comment.setPlainText(text)
        assert not dialog.go.isEnabled()
        dialog.accept()
    dialog.comment.setPlainText("Original draft")
    paste(dialog.comment, "x\ry")
    assert not dialog.go.isEnabled()
    dialog.comment.setPlainText("Different draft")
    QTest.keyClick(dialog.comment, KEY.Key_Escape)
    dialog.accept()
    assert not host.edits


def test_enter_on_zoom_or_cancel_never_submits_and_anchor_stays_visible(host):
    dialog = opened(host)
    dialog.comment.setPlainText("Move before applying.")
    view = dialog.view
    dialog.plus.setFocus()
    QTest.keyClick(dialog.plus, KEY.Key_Return)
    assert view.factor == 2
    view.setFocus()
    QTest.mouseClick(view, LEFT, pos=QPoint(view.width() - 18, view.height() // 2))
    point = view.point
    dialog.resize(608, 268)
    QTest.qWait(10)
    assert view.point == point and view.rect().contains(view.anchor().toPoint())
    capture(dialog, "compact-zoom")
    dialog.cancel.setFocus()
    QTest.keyClick(dialog.cancel, KEY.Key_Return)
    assert not host.edits and not QApplication.activeModalWidget()


@pytest.mark.parametrize("event", ["fatal", "reset"])
def test_lost_page_keeps_draft_available_for_copying(host, event):
    dialog = opened(host)
    dialog.comment.setPlainText("Keep the draft")
    if event == "fatal":
        host.bridge.fatal.emit("Worker disconnected")
    else:
        host.model.clear()
    assert dialog.comment.value() == "Keep the draft" and dialog.comment.isReadOnly()
    assert not dialog.go.isEnabled()
    dialog.accept()
    assert not host.edits


def test_active_popup_blocks_request_and_delayed_reply(host, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(QApplication, "activePopupWidget", lambda: host)
        start(host)
        assert not host.calls
    start(host)
    monkeypatch.setattr(QApplication, "activePopupWidget", lambda: host)
    host.answer(info())
    assert not host.edits and not QApplication.activeModalWidget()


def test_dirty_selection_remains_private_and_position_clears_both_edges(host):
    host.canvas.selected = [[78, 54, 185, 68, "Private text"]]
    host.canvas.data["size"] = [64, 64]
    host.canvas.show_page(host.canvas.data, 1)
    dialog = opened(host, size=[64, 64], edge=32)
    assert dialog.comment.value() == ""
    QTest.keyClick(dialog.view, KEY.Key_Left)
    assert dialog.view.point == QPointF(32, 32)
    dialog.comment.setPlainText("Test")
    dialog.go.click()
    assert host.edits == [("note", dict(point=[32, 32], comment="Test"))]
    assert host.canvas.selected[0][4] == "Private text"


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(index=True),
        dict(index=1),
        dict(revision=6),
        dict(size=[720, 540]),
        dict(edge=0),
        dict(edge=None),
        dict(edge=True),
        dict(edge=float("nan")),
        dict(edge=float("inf")),
        dict(edge=271),
        dict(extra="unexpected"),
    ],
)
def test_incomplete_or_impossible_reply(host, kwargs):
    start(host)
    host.answer(info(**kwargs))
    assert not QApplication.activeModalWidget() and host.notices and not host.edits


@pytest.mark.parametrize("case", ["read-only", "copy", "tab", "pending", "modal", "stopping"])
def test_unavailable_targets_never_start(host, case):
    if case == "read-only":
        host.state["reason"] = "Protected"
    elif case == "copy":
        host.state["can_copy"] = False
    elif case == "tab":
        host.current = None
    elif case == "pending":
        host.workspace._dialogs[host] = object()
    elif case == "modal":
        QDialog(host).open()
    else:
        host.bridge.stopping = True
    start(host)
    assert not host.calls and not host.edits


@pytest.mark.parametrize("when", ["pending", "open"])
@pytest.mark.parametrize("change", ["generation", "epoch", "revision", "tab", "canvas", "busy"])
def test_stale_note_cannot_attach_to_different_page(host, when, change):
    if when == "open":
        dialog = opened(host)
        dialog.comment.setPlainText("Private draft")
    else:
        start(host)
    if change == "generation":
        host.open_generation += 1
    elif change == "epoch":
        host.model.epoch += 1
    elif change == "revision":
        host.state["revision"] += 1
    elif change == "tab":
        host.current = None
    elif change == "canvas":
        host.canvas.data["index"] += 1
    elif when == "open":
        host.busy = True
    else:
        host.cancelling = True
    if when == "open":
        dialog.accept()
        assert not dialog.go.isEnabled() and dialog.comment.isReadOnly()
        assert dialog.comment.value() == "Private draft"
    else:
        host.answer(info())
        assert not QApplication.activeModalWidget()
    assert not host.edits


def test_pending_cancel_keeps_draft_and_retries_only_after_ack(host):
    dialog = opened(host)
    dialog.comment.setPlainText("Save after retry")
    host.edit = lambda *args, **kwargs: host.edits.append(kwargs)
    dialog.go.click()
    assert dialog.pending and dialog.comment.isReadOnly()
    dialog.accept()
    dialog.close()
    assert host.cancelled == 1 and dialog.isVisible()
    assert len(host.edits) == 1 and host.edits[0]["draft"] is dialog
    dialog.failed("Edit cancelled.", False)
    assert dialog.isVisible() and dialog.go.isEnabled()
    assert dialog.comment.value() == "Save after retry"
    assert dialog.status.text() == "Edit cancelled."
    dialog.go.click()
    assert len(host.edits) == 2
    dialog.applied()
    assert not dialog.isVisible()


def test_high_zoom_reveals_entire_new_marker_at_frame_edge(host):
    from PySide6.QtCore import QRectF

    dialog = opened(host)
    view = dialog.view
    view.zoom(16)
    where = view.rect().bottomRight() - QPoint(10, 10)
    QTest.mouseClick(view, LEFT, pos=where)
    side = view.paper().width() * view.edge / view.page.width()
    assert side > 10
    assert QRectF(view.rect()).contains(QRectF(*view.anchor().toTuple(), side, side))


def test_long_error_does_not_widen_dialog_or_outlive_retry(host):
    dialog = opened(host)
    dialog.resize(608, 268)
    QTest.qWait(10)
    dialog.comment.setPlainText("Retry this")
    host.edit = lambda *args, **kwargs: None
    dialog.go.click()
    message = "Unable to reopen <b>" + "y" * 180 + ".pdf"
    dialog.failed(message, False)
    QTest.qWait(10)
    assert dialog.width() <= 608 and dialog.height() <= 268
    assert "&lt;b&gt;" in dialog.status.toolTip()
    assert message == dialog.comment.accessibleDescription()
    dialog.comment.setPlainText("New text")
    assert not dialog.status.toolTip()
    assert message != dialog.comment.accessibleDescription()
