"""Exercise the actual paired painter independently of document workers."""

import os
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QAccessible, QColor, QFont, QImage, QPainter, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout

from apps.compare_view import PairView
from apps.theme import style
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app

KEY = Qt.Key
MOUSE = Qt.MouseButton.LeftButton
PAPER = QColor("white")


@pytest.fixture
def pair(app, request):
    dark, width, height = getattr(request, "param", (False, 760, 430))
    dialog = QDialog()
    dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    style(dialog, dark)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(0, 0, 0, 0)
    view = PairView(dialog)
    layout.addWidget(view)
    dialog.resize(width, height)
    dialog.show()
    app.processEvents()
    try:
        assert view.width() <= width and view.height() <= height
        yield view
    finally:
        dialog.reject()
        dialog.deleteLater()
        QTest.qWait(5)


def capture(view, name):
    if folder := os.getenv("PDF_TEST_PAIR_VIEW"):
        assert view.grab().save(str(Path(folder) / (name + ".png")))


def blank(left=(780, 1050), right=(780, 1050), boxes=(), code="D"):
    w, h = max(left[0], right[0]), max(left[1], right[1])
    image = QImage(2 * w, h, QImage.Format.Format_RGB888)
    image.fill(QColor("magenta"))  # Must never appear in either page margin.
    with QPainter(image) as p:
        for i, (width, height) in enumerate([left, right]):
            p.fillRect(i * w, 0, width, height, PAPER)
    return image, dict(
        width=w * 2, height=h, left=list(left), right=list(right), boxes=list(boxes), code=code
    )


def dispatch():
    image, data = blank(boxes=[[494, 460, 592, 502], [110, 727, 214, 763]])
    with QPainter(image) as p:
        for other in (False, True):
            x = 780 if other else 0

            def text(dx, y, label, size, colour="#19324a"):
                font = QFont("Segoe UI")
                font.setPixelSize(size)
                p.setFont(font)
                p.setPen(QColor(colour))
                p.drawText(x + dx, y, label)

            p.fillRect(x + 50, 54, 18, 26, QColor("#08796f"))
            text(78, 76, "HARBOUR WORKS    /    OPERATIONS", 22)
            text(50, 190, "Morning dispatch", 58)
            text(50, 250, "North basin     ·     1 August 2026", 28)
            p.fillRect(x + 50, 316, 680, 60, QColor("#07655d"))
            text(74, 354, "Item", 26, "white")
            text(500, 354, "Reference", 26, "white")
            for row, item in enumerate(("Survey tripod", "Range pole", "Compass", "Transit case")):
                y = 428 + row * 64
                text(74, y, item, 28)
                text(500, y, ("00017", "00751" if other else "00741", "00268", "00319")[row], 28)
                p.fillRect(x + 50, y + 18, 680, 2, QColor("#bad4d2"))
            text(50, 753, "Pier", 26)
            text(118, 753, "Basin 3" if other else "Basin 2", 26)
            text(50, 977, "FIELD SERVICES      /      01", 19)
    return image, data


@pytest.mark.parametrize(
    "pair",
    [(dark, w, h) for dark in (False, True) for w, h in ((380, 130), (760, 430))],
    indirect=True,
)
def test_visual_controls_and_originals(pair):
    view = pair
    image, data = dispatch()
    key = image.cacheKey()
    view.show_pair(image, data)
    view.canvas.setFocus()
    QApplication.processEvents()
    assert view.canvas.image.cacheKey() == key
    assert not view.minus.isEnabled() and view.plus.isEnabled()
    assert view.outlines.isEnabled() and view.outlines.isChecked()
    for button, name in [
        (view.fit, "Fit both pages"),
        (view.minus, "Zoom out"),
        (view.plus, "Zoom in"),
        (view.actual, "Actual pixels"),
        (view.outlines, "Outline changes"),
        (view.next, "Next change"),
    ]:
        assert view.rect().contains(button.geometry()) and button.isVisible()
        assert QAccessible.queryAccessibleInterface(button).text(QAccessible.Text.Name) == name
    before = view.canvas.grab().toImage()
    theme = "dark" if view.palette().windowText().color().lightness() > 128 else "light"
    capture(view, f"{theme}-{view.width()}-changes")
    QTest.keyClick(view.outlines, KEY.Key_Space)
    assert not view.outlines.isChecked()
    clear = view.canvas.grab().toImage()
    assert clear != before and image.cacheKey() == key
    QTest.keyClick(view.outlines, KEY.Key_Space)
    assert view.canvas.grab().toImage() == before
    QTest.keyClick(view.actual, KEY.Key_Return)
    assert view.isVisible() and view.percent.text() == "100%"
    capture(view, f"{theme}-{view.width()}-actual")


def centers(view):
    """Both halves at 1:1 must have the same physical origin within a pixel."""
    canvas = view.canvas
    return [
        tuple(round(v * canvas.devicePixelRatioF()) for v in box.center().toTuple())
        for box in canvas.panels()
    ]


def test_exact_pixels_and_separate_panels(pair):
    image, data = blank((1200, 1050), (1200, 1050), code="=")
    with QPainter(image) as p:
        for i in range(1200):
            for start in (0, 1200):
                p.fillRect(start + i, 0, 1, 1050, QColor(i % 256, 37, 255 - i % 256))
    pair.show_pair(image, data)
    QTest.keyClick(pair.canvas, KEY.Key_1)
    assert pair.percent.text() == "100%" and not pair.outlines.isEnabled()
    for key, shift in [(None, 0), (KEY.Key_Right, 40), (KEY.Key_Left, 0)]:
        if key:
            QTest.keyClick(pair.canvas, key)
        shot = pair.canvas.grab().toImage()
        for cx, cy in centers(pair):
            for dx in range(-10, 10):
                source = 600 + dx + round(shift * pair.devicePixelRatioF())
                assert shot.pixelColor(cx + dx, cy) == image.pixelColor(source, 525)
    QTest.keyClick(pair.canvas, KEY.Key_0)
    assert not pair.minus.isEnabled()


def test_nearby_marks_cannot_cover_single_changed_pixels(pair):
    image, data = blank(boxes=[[389, 524, 391, 526], [393, 525, 394, 526]])
    for x in (390, 393):
        image.setPixelColor(x, 525, QColor("#101216"))
        image.setPixelColor(x + 780, 525, QColor("#5ea0bc"))
    pair.show_pair(image, data)
    pair.actual.click()
    shot = pair.canvas.grab().toImage()
    for side, (cx, cy) in enumerate(centers(pair)):
        for dx in (0, 3):
            assert shot.pixelColor(cx + dx, cy) == image.pixelColor(side * 780 + 390 + dx, 525)


def test_drag_wheel_anchor_keyboard_limits_and_clear_mid_drag(pair):
    pair.show_pair(*blank((1280, 1350), (1280, 1350), code="="))
    canvas = pair.canvas
    pair.actual.click()
    left, right = canvas.panels()
    point = right.center() + QPointF(30, -18)

    def source_point():
        return (point - right.center() - canvas.pan) / canvas.scale

    before = source_point()
    event = QWheelEvent(
        point,
        point,
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    QApplication.sendEvent(canvas, event)
    assert source_point().toTuple() == pytest.approx(before.toTuple(), abs=1)
    assert pair.percent.text() == "150%"
    pos = left.center().toPoint()
    delta = QPoint(-38, 27)
    old = canvas.pan
    QTest.mousePress(canvas, MOUSE, pos=pos)
    QTest.mouseMove(canvas, pos + delta)
    QTest.mouseRelease(canvas, MOUSE, pos=pos + delta)
    assert (canvas.pan - old).toTuple() == delta.toTuple()
    QTest.keyClick(canvas, KEY.Key_Up)
    assert (canvas.pan - old).toTuple() == (-38, 67)
    for _ in range(9):
        QTest.keyClick(canvas, KEY.Key_Plus)
    assert pair.percent.text() == "800%" and not pair.plus.isEnabled()
    QTest.mousePress(canvas, MOUSE, pos=pos)
    pair.clear("Comparison unavailable")
    QTest.mouseMove(canvas, pos + delta)
    QTest.mouseRelease(canvas, MOUSE, pos=pos + delta)
    assert canvas.image.isNull() and not pair.actual.isEnabled()
    assert canvas.accessibleDescription() == "Comparison unavailable"
    pair.show_pair(*blank(code="="))
    assert canvas.pan.isNull() and not pair.minus.isEnabled() and not pair.outlines.isEnabled()


@pytest.mark.parametrize("pair", [(False, 338, 130)], indirect=True)
@pytest.mark.parametrize("real", [False, True], ids=["single-pixel", "two-pdfs"])
def test_cycle_changes_at_every_edge_with_keyboard(pair, real):
    size = 1536
    corners = [(0, 0), (size - 1, 0), (0, size - 1), (size - 1, size - 1)]
    if real:
        import pymupdf as pdf

        from core.compare_pixels import assess

        with pdf.open() as doc:
            doc.new_page(width=size, height=size)
            page = doc.new_page(width=size, height=size)
            for x, y in corners:
                page.draw_rect((x, y, x + 1, y + 1), color=None, fill=(0.1, 0.2, 0.6))
            code, data, pix = assess(doc[0], page, Event(), preview=True)
            assert code == "D" and len(data["boxes"]) == 4
            data["code"] = code
            image = QImage(
                pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
            ).copy()
    else:
        boxes = [[x, y, x + 1, y + 1] for x, y in corners]
        image, data = blank((size, size), (size, size), boxes=boxes)
        for x, y in corners:
            image.setPixelColor(x + size, y, QColor("#300aff"))
    pair.show_pair(image, data)
    QApplication.processEvents()
    assert pair.width() <= 338 and pair.rect().contains(pair.next.geometry())
    assert "Next change" in pair.next.toolTip() and "1 of 4" in pair.next.accessibleDescription()
    canvas = pair.canvas
    dpr = canvas.devicePixelRatioF()
    for index, (x, y) in enumerate(corners + corners[:1]):
        if index == 0:
            QTest.keyClick(canvas, KEY.Key_1)
        elif index == 1:
            QTest.keyClick(pair.next, KEY.Key_Return)
        else:
            QTest.keyClick(canvas, KEY.Key_N)
        assert pair.percent.text() == "100%"
        assert f"Change {index % 4 + 1} of 4" in canvas.accessibleDescription()
        shot = canvas.grab().toImage()
        for side, panel in enumerate(canvas.panels()):
            px = round((panel.right() - 8) * dpr) - 1 if x else round((panel.left() + 8) * dpr)
            py = round((panel.bottom() - 8) * dpr) - 1 if y else round((panel.top() + 8) * dpr)
            expected = image.pixelColor(x + side * size, y)
            assert (expected == PAPER) == (side == 0)
            assert shot.pixelColor(px, py) == expected
        if index == 3:
            capture(pair, "corner")
    QTest.keyClick(canvas, KEY.Key_0)
    assert "1 of 4" in pair.next.accessibleDescription()
    pair.clear("Loading pages…")
    QTest.keyClick(canvas, KEY.Key_N)
    assert not pair.next.isEnabled() and canvas.image.isNull()


@pytest.mark.parametrize("code", ["W", "S", "G"])
def test_missing_and_different_sized_pages_keep_their_geometry(pair, code):
    left = [0, 0] if code == "S" else [420, 630]
    right = [0, 0] if code == "W" else [840, 630]
    image, data = blank(left, right, code=code)
    pair.show_pair(image, data)
    capture(pair, "geometry-" + code)
    assert not pair.outlines.isEnabled()
    description = pair.canvas.accessibleDescription()
    assert ("no page" in description) == (code != "G")
    shot = pair.canvas.grab().toImage()
    dpr = pair.devicePixelRatioF()
    for panel, size in zip(pair.canvas.panels(), [left, right]):
        y = round((panel.center().y() - 20) * dpr)
        row = [
            shot.pixelColor(x, y)
            for x in range(round(panel.left() * dpr), round(panel.right() * dpr))
        ]
        assert QColor("magenta") not in row
        width = row.count(PAPER)
        assert width == pytest.approx(size[0] * pair.canvas.scale * dpr, abs=1)
