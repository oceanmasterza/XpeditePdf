"""Check zoomed clipping, post-edit identity and navigation on a large plan."""

from contextlib import closing
from pathlib import Path
from threading import Event
from time import monotonic

import pymupdf as pdf
import pytest
from PIL import Image, ImageChops
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.window import Window
from benchmarks.plans import fixture
from core.engine import Session


def pixels(data, raw):
    return Image.frombytes("RGB", (data["width"], data["height"]), raw)


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("zoom", [2.5, 3.125])
def test_crop_fractional_scale_render_matches_full(source, tmp_path, angle, zoom):
    cropped = tmp_path / "crop.pdf"
    with pdf.open(source) as doc:
        pg = doc[0]
        pg.set_cropbox(pdf.Rect(20, 30, 591, 760))
        pg.set_rotation(angle)
        doc.save(cropped)
    with closing(Session(cropped)) as session:
        pg = session.doc[0]
        full = pg.get_pixmap(matrix=pdf.Matrix(zoom, zoom), alpha=False)
        expected = Image.frombytes("RGB", (full.width, full.height), full.samples)
        result = Image.new("RGB", expected.size, "magenta")
        for x in range(0, full.width, 512):
            for y in range(0, full.height, 512):
                data, raw = session.tile(0, zoom, x, y, 512)
                assert data["width"] <= 520 and data["height"] <= 520
                a, b = x - data["left"], y - data["top"]
                assert 0 <= a <= 3 and 0 <= b <= 3
                crop = pixels(data, raw).crop((a, b, a + 512, b + 512))
                result.paste(crop, (x, y))
        assert ImageChops.difference(result, expected).getbbox() is None


def test_fresh_display_list_after_undo_and_move(source):
    with closing(Session(source)) as session:

        def tile():
            return session.tile(0, 4, 0, 300, 768)[1]

        def change(action, **args):
            return session.edit(action, 0, Event(), lambda *_: None, **args)

        data, _ = session.render(0, 4, preview=True)
        assert data["detail"] and data["width"] * data["height"] <= 3_005_000
        before = tile()
        listing = session._display
        assert listing is session._display and before == tile()
        rect = next(w[:4] for w in data["words"] if w[4] == "library")
        change("highlight", rects=[rect])
        assert session._display is None
        marked = tile()
        assert marked != before and listing is not session._display
        change("undo")
        assert tile() == before
        change("redo")
        assert tile() == marked
        change("move", target=2)
        assert tile() != marked
        assert session.tile(2, 4, 0, 300, 768)[1] == marked


@pytest.mark.parametrize(
    "args",
    [
        (0, 0, 0, 1),
        (3, -1, 0, 128),
        (1, 0, 0, 1025),
        (1, 612, 0, 128),
        (2, 0, 1584, 256),
        (float("nan"), 0, 0, 256),
    ],
)
def test_no_oversized_or_off_page_clips(session, args):
    with pytest.raises(ValueError, match="tile|Tile"):
        session.tile(0, *args)


def wait(predicate):
    deadline = monotonic() + 10
    while not predicate():
        assert monotonic() < deadline
        QTest.qWait(6)


def settled(win):
    return (
        win.ready
        and bool(win.canvas.tiles)
        and all(p in win.canvas.tiles for p in win.navigation.visible_tiles())
    )


def test_plan_wheel_anchor_pan_high_dpi_and_sheets(tmp_path):
    app = QApplication.instance() or QApplication([])
    source = fixture(tmp_path / "Junction.pdf")
    original = source.read_bytes()
    win = Window()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    try:
        win.resize(1160, 780)
        win.show()
        win.open_file(source)
        wait(lambda: settled(win))
        canvas = win.canvas
        assert win.key in win.cache
        viewport = win.paper.viewport()
        h, v = win.paper.horizontalScrollBar(), win.paper.verticalScrollBar()
        h.setValue(570)
        v.setValue(420)
        point = QPoint(120, 90)

        def location():
            p = canvas.mapFrom(viewport, point)
            return p.x() / win.zoom, p.y() / win.zoom

        initial = location()
        wheel = QWheelEvent(
            QPointF(point),
            QPointF(viewport.mapToGlobal(point)),
            QPoint(),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        app.sendEvent(viewport, wheel)
        wait(lambda: settled(win))
        assert win.zoom == pytest.approx(1.6)
        assert location() == pytest.approx(initial, abs=1)
        before = h.value(), v.value()
        start = canvas.mapFrom(viewport, QPoint(350, 320))
        QTest.mousePress(canvas, Qt.MouseButton.MiddleButton, pos=start)
        QTest.mouseRelease(canvas, Qt.MouseButton.MiddleButton, pos=start - QPoint(72, 84))
        assert (h.value(), v.value()) == (before[0] + 72, before[1] + 84)
        wait(lambda: settled(win))
        win.zoom = 6.667
        win.render()
        wait(lambda: settled(win))
        win.search.setText("CJ-02-F08")
        win.find(1)
        wait(lambda: win.index == 1 and not win.busy and settled(win))
        assert len(canvas.hits) == 1 and "1 match on page 2." in win.note.text()
        rect = canvas.hits[0]
        mapped = canvas.mapTo(
            viewport, QPoint(round(rect[0] * win.zoom), round(rect[1] * win.zoom))
        )
        assert viewport.rect().contains(mapped)
        Path("build").mkdir(exist_ok=True)
        win.grab().save("build/junction-detail.png")
        win.fit()
        wait(lambda: win.ready)
        assert not canvas.tiles and canvas.width() <= viewport.width()
        assert not canvas.data["detail"]
        win.grab().save("build/junction-fit.png")
        assert original == source.read_bytes()
    finally:
        win.close()
        app.processEvents()
