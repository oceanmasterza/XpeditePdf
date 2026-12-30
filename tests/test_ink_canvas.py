"""The pen draft uses display points, independent of zoom, device scale and rotation."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QAccessible, QColor, QFocusEvent, QHideEvent, QImage, QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from apps import ink_canvas
from apps.ink_canvas import InkCanvas
from tests.test_text_choice import app as app

KEY = Qt.Key
LEFT = Qt.MouseButton.LeftButton


@contextmanager
def _canvas(angle=0, unit=1):
    w, h = (240, 320) if angle % 180 else (320, 240)
    image = QImage(w * 2, h * 2, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.white)
    stamp = image.cacheKey()
    data = dict(index=2, size=[w, h], image=image, rotation=angle)
    win = SimpleNamespace(dark=bool(angle), index=2, canvas=SimpleNamespace(data=data))
    view = InkCanvas(win, unit=unit)
    view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    view.resize(2 * w + 16, 2 * h + 16)
    view.show()
    view.activateWindow()
    view.setFocus()
    QApplication.processEvents()
    try:
        yield view
        assert image.cacheKey() == stamp
    finally:
        view.close()
        view.deleteLater()
        QApplication.processEvents()


@pytest.fixture
def canvas(app):
    with _canvas() as view:
        yield view


def _point(x, y):
    return QPoint(round(8 + 2 * x), round(8 + 2 * y))


def _drag(view, first, last):
    QTest.mousePress(view, LEFT, pos=first)
    QTest.mouseRelease(view, LEFT, pos=last)


def _sample(view, point):
    image = view.grab().toImage()
    return image.pixelColor(point * image.devicePixelRatio())


@pytest.mark.parametrize("angle,unit", [(0, 1), (90, 2), (180, 0.5), (270, 1.3)])
def test_rotated_display_points_mouse_paths_and_opaque_pen(app, angle, unit):
    with _canvas(angle, unit) as view:
        assert view.factor == 1 and view.pen_width == 2 and view.colour == "#1859C4"
        changes = QSignalSpy(view.changed)
        QTest.mousePress(view, LEFT, pos=_point(10, 20))
        assert view.drawing and not view.strokes
        for x, y in ((10, 20), (120, 20), (120, 80), (120, 80)):
            QTest.mouseMove(view, _point(x, y))
        QTest.mouseRelease(view, LEFT, pos=_point(10, 20))
        _drag(view, _point(20, 155), _point(200, 155))
        assert view.strokes == [
            [[10, 20], [120, 20], [120, 80], [10, 20]],
            [[20, 155], [200, 155]],
        ]
        assert not view.problem and not view.drawing and changes.count() >= 4
        assert _sample(view, _point(72, 20)) == QColor("#1859C4")
        view.set_pen("#CB3138", 4)
        for y in (20, 155):
            assert _sample(view, _point(72, y)) == QColor("#CB3138")
        assert _sample(view, _point(72, 99)) == QColor("white")


def test_keyboard_movement_zoom_auto_pan_and_undo_branch(canvas):
    info = QAccessible.queryAccessibleInterface(canvas)
    assert info.text(QAccessible.Text.Name) == "Ink canvas"
    assert "Space" in info.text(QAccessible.Text.Description)
    for _ in range(6):
        QTest.keyClick(canvas, KEY.Key_Plus)
    assert canvas.factor == 16
    QTest.keyClick(canvas, KEY.Key_Space)
    QTest.keyClick(canvas, KEY.Key_Down)
    for _ in range(3):
        QTest.keyClick(canvas, KEY.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClick(canvas, KEY.Key_Space)
    expected = [[160, 120], [160, 121], [170, 121], [180, 121], [190, 121]]
    assert canvas.strokes == [expected]
    paper = canvas.paper()
    assert canvas.rect().contains((paper.topLeft() + QPointF(190, 121) * 32).toPoint())
    QTest.keyClick(canvas, KEY.Key_Minus)
    assert canvas.factor == 8
    QTest.keyClick(canvas, KEY.Key_0)
    assert canvas.factor == 1
    canvas.undo()
    assert not canvas.strokes and canvas.can_redo()
    canvas.redo()
    assert canvas.strokes == [expected] and not canvas.can_redo()
    canvas.undo()
    QTest.keyClick(canvas, KEY.Key_Space)
    QTest.keyClick(canvas, KEY.Key_Left)
    QTest.keyClick(canvas, KEY.Key_Escape)
    assert not canvas.drawing and not canvas.strokes and canvas.can_redo()
    _drag(canvas, _point(40, 80), _point(50, 90))
    assert canvas.strokes == [[[40, 80], [50, 90]]] and not canvas.can_redo()


def test_wheel_anchor_pan_and_exact_page_coordinates(canvas):
    here = _point(100, 85)
    event = QWheelEvent(
        here,
        canvas.mapToGlobal(here),
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    QApplication.sendEvent(canvas, event)
    assert canvas.factor == 2 and canvas.paper().topLeft() + QPointF(100, 85) * 4 == here
    _drag(canvas, here, here + QPoint(4, 4))
    assert canvas.strokes == [[[100, 85], [101, 86]]]
    right = Qt.MouseButton.RightButton
    QTest.mousePress(canvas, right, pos=here)
    QTest.mouseMove(canvas, here + QPoint(40, -60))
    QTest.mouseRelease(canvas, right, pos=here + QPoint(40, -60))
    _drag(canvas, here, here + QPoint(8, 0))
    assert canvas.strokes[-1] == [[90, 100], [92, 100]] and len(canvas.strokes) == 2


def test_keyboard_starts_inside_the_new_view_after_a_long_pan(canvas):
    canvas.zoom(8)
    middle = Qt.MouseButton.MiddleButton
    QTest.mousePress(canvas, middle, pos=QPoint(550, 100))
    QTest.mouseMove(canvas, QPoint(70, 100))
    QTest.mouseRelease(canvas, middle, pos=QPoint(70, 100))
    QTest.keyClick(canvas, KEY.Key_Space)
    QTest.keyClick(canvas, KEY.Key_Down)
    QTest.keyClick(canvas, KEY.Key_Space)
    assert canvas.strokes == [[[190, 120], [190, 121]]]
    assert canvas.paper().topLeft() + QPointF(190, 120) * 16 == _point(160, 120)


def test_zoom_and_resize_interrupt_pending_strokes_without_clipping(canvas):
    QTest.keyClick(canvas, KEY.Key_Space)
    QTest.keyClick(canvas, KEY.Key_Left)
    QTest.keyClick(canvas, KEY.Key_Equal)
    assert canvas.factor == 2 and not canvas.drawing and not canvas.strokes
    QTest.mousePress(canvas, LEFT, pos=_point(160, 120))
    QTest.mouseMove(canvas, _point(165, 125))
    canvas.resize(460, 280)
    QApplication.processEvents()
    QTest.mouseRelease(canvas, LEFT, pos=_point(155, 119))
    assert not canvas.drawing and not canvas.strokes


@pytest.mark.parametrize(
    "event",
    [QEvent.Type.FocusOut, QEvent.Type.WindowDeactivate, QEvent.Type.UngrabMouse, QEvent.Type.Hide],
)
def test_lost_mouse_or_focus_cancels_only_the_unfinished_path(canvas, event):
    _drag(canvas, _point(40, 10), _point(60, 10))
    QTest.mousePress(canvas, LEFT, pos=_point(10, 22))
    QTest.mouseMove(canvas, _point(40, 25))
    assert canvas.drawing
    if event == QEvent.Type.FocusOut:
        QApplication.sendEvent(canvas, QFocusEvent(event))
    elif event == QEvent.Type.Hide:
        QApplication.sendEvent(canvas, QHideEvent())
    else:
        QApplication.sendEvent(canvas, QEvent(event))
    QTest.mouseRelease(canvas, LEFT, pos=_point(40, 26))
    assert not canvas.drawing and canvas.strokes == [[[40, 10], [60, 10]]]


def test_discard_outside_path_recover_style_and_refuse_invalid_pen(canvas):
    canvas.set_pen("#16775B", 1)
    _drag(canvas, _point(1, 2), _point(40, 2))
    assert not canvas.problem
    canvas.set_pen("#16775B", 4)
    assert canvas.problem
    canvas.undo()
    assert not canvas.problem
    canvas.redo()
    assert canvas.problem
    canvas.set_pen("#16775B", 1)
    assert not canvas.problem
    QTest.mousePress(canvas, LEFT, pos=_point(60, 80))
    QTest.mouseMove(canvas, _point(61, 0.5))
    QTest.mouseRelease(canvas, LEFT, pos=_point(65, 20))
    assert canvas.notice and not canvas.drawing
    _drag(canvas, _point(90, 90), _point(320, 20))
    QTest.mouseClick(canvas, LEFT, pos=_point(55, 80))
    assert canvas.strokes == [[[1, 2], [40, 2]]]
    for colour, width in [("#801859C4", 1), ("#1859C4", True), ("#1859C4", 3)]:
        with pytest.raises(ValueError):
            canvas.set_pen(colour, width)
    assert canvas.colour == "#16775B" and canvas.pen_width == 1


def test_stroke_point_limits_abort_without_silent_truncation(canvas, monkeypatch):
    monkeypatch.setattr(ink_canvas, "MAX_POINTS", 4)
    monkeypatch.setattr(ink_canvas, "MAX_STROKES", 2)
    _drag(canvas, _point(10, 20), _point(20, 20))
    QTest.mousePress(canvas, LEFT, pos=_point(40, 20))
    QTest.mouseMove(canvas, _point(55, 30))
    QTest.mouseRelease(canvas, LEFT, pos=_point(60, 40))
    assert len(canvas.strokes) == 1 and "limit" in canvas.notice
    _drag(canvas, _point(30, 50), _point(20, 50))
    assert not canvas.notice
    monkeypatch.setattr(ink_canvas, "MAX_POINTS", 10)
    _drag(canvas, _point(20, 90), _point(10, 90))
    assert len(canvas.strokes) == 2 and "limit" in canvas.notice
    canvas.undo()
    _drag(canvas, _point(20, 90), _point(10, 90))
    assert canvas.strokes[-1] == [[20, 90], [10, 90]] and not canvas.notice
