"""Use a real rotated snapshot, keyboard and mouse against an isolated worker reply."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.draw_mark import Drawing, start
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_sticky_dialog import capture
from tests.test_sticky_dialog import host as host
from tests.test_text_choice import app as app

KEY = Qt.Key
LEFT = Qt.MouseButton.LeftButton
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
REPLY = dict(index=3, revision=5, size=[540, 720], unit=1)


def opened(host):
    start(host)
    assert host.calls == [("ink_info", dict(index=3, revision=5))]
    host.answer(dict(REPLY))
    QTest.qWait(15)
    d = QApplication.activeModalWidget()
    assert isinstance(d, Drawing) and d.view.hasFocus() and not d.go.isEnabled()
    return d


def stroke(d):
    v = d.view
    QTest.keyClick(v, KEY.Key_Space)
    assert v.drawing and not d.go.isEnabled()
    for k in [KEY.Key_Down, KEY.Key_Right, KEY.Key_Up, KEY.Key_Up]:
        QTest.keyClick(v, k, SHIFT)
    QTest.keyClick(v, KEY.Key_Space)
    assert not v.drawing and d.go.isEnabled()


@pytest.mark.parametrize("host", [True, False], indirect=True)
def test_two_strokes_and_pen_preview(host):
    d = opened(host)
    v = d.view
    area = v.paper()

    def point(x, y):
        return QPoint(round(area.x() + x * area.width()), round(area.y() + y * area.height()))

    QTest.mousePress(v, LEFT, pos=point(0.72, 0.41))
    QTest.mouseMove(v, point(0.78, 0.45))
    QTest.mouseRelease(v, LEFT, pos=point(0.9, 0.35))
    assert d.go.isEnabled() and len(v.strokes) == 1
    stroke(d)
    assert len(v.strokes) == 2
    QTest.keyClick(v, KEY.Key_Z, CTRL)
    assert len(v.strokes) == 1 and d.redo.isEnabled()
    QTest.keyClick(v, KEY.Key_Y, CTRL)
    assert len(v.strokes) == 2
    d.undo.click()
    d.colour.setCurrentIndex(1)
    d.widths.setCurrentIndex(2)
    assert (v.colour, v.pen_width) == ("#CB3138", 4)
    d.comment.setPlainText("Check the lens cover before dusk.")
    theme = "dark" if host.dark else "light"
    capture(d, "ink-" + theme)
    d.resize(594, 306)
    QTest.qWait(10)
    assert d.width() <= 594 and d.height() <= 306
    for field in (d.widths, d.colour):
        assert field.height() >= field.sizeHint().height()
    assert d.comment.geometry().bottom() < d.status.y()
    assert d.status.geometry().bottom() < d.go.y()
    capture(d, "ink-small-" + theme)
    d.plus.click()
    assert v.factor == 2
    d.fit.click()
    assert v.factor == 1
    d.comment.setFocus()
    assert d.comment.hasFocus()
    QTest.keyClick(d.comment, KEY.Key_Tab)
    assert d.go.hasFocus()
    QTest.keyClick(d.go, KEY.Key_Return)
    assert host.edits == [
        (
            "freehand",
            dict(
                strokes=v.strokes,
                comment="Check the lens cover before dusk.",
                width=4,
                colour="#CB3138",
            ),
        )
    ]


def test_pending_preserves_strokes_and_comment_until_result(host):
    host.edit = lambda *a, **kw: host.edits.append(kw)
    d = opened(host)
    stroke(d)
    d.comment.setPlainText("   ")
    assert not d.go.isEnabled()
    d.comment.setPlainText("Keep this line.")
    d.go.click()
    assert d.pending and not d.view.isEnabled() and d.comment.isReadOnly()
    d.close()
    assert host.cancelled == 1 and d.isVisible()
    d.failed("Edit cancelled.", False)
    assert d.isVisible() and d.status.text() == "Edit cancelled."
    assert d.view.isEnabled() and d.go.isEnabled() and not d.redo.isEnabled()
    assert d.comment.value() == "Keep this line."
    d.go.click()
    assert host.edits[0] == host.edits[1] and len(host.edits[1]["strokes"]) == 1
    d.applied()


def test_reject_incomplete_and_stale(host):
    d = opened(host)
    stroke(d)
    QTest.keyClick(d.view, KEY.Key_Space)
    d.accept()
    assert not host.edits
    QTest.keyClick(d.view, KEY.Key_Escape)
    assert d.go.isEnabled() and len(d.view.strokes) == 1
    host.state["revision"] += 1
    d.go.click()
    assert d.expired and not d.go.isEnabled() and not host.edits


@pytest.mark.parametrize(
    "invalid",
    [
        dict(index=True),
        dict(revision=6),
        dict(unit=float("inf")),
        dict(unit=True),
        dict(unit=0),
        dict(size=[720, 540]),
    ],
)
def test_inconsistent_geometry(host, invalid):
    start(host)
    host.answer(REPLY | invalid)
    assert not host.edits and host.notices and not QApplication.activeModalWidget()
