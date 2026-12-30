"""Continuous scrolling with a real Qt viewport and a serial document worker."""

import hashlib
import time
from math import ceil

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from apps.window import Window
from benchmarks.large import make_pdf
from benchmarks.ocr_range import inspect_copy
from tests.ocr.targets import SAMPLES
from tests.ocr.test_overlay import scan_pdf


def wait(check):
    deadline = time.monotonic() + 8
    while not check():
        assert time.monotonic() < deadline, "Continuous viewport did not settle"
        QTest.qWait(6)


@pytest.fixture
def viewer(monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    alerts = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: alerts.append(box.text()))
    win = Window()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.resize(1120, 840)
    win.show()
    QTest.qWait(20)
    try:
        yield win
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()
    assert not alerts, alerts


def mixed(path):
    """Two short sheets, a rotated scan, a report, a wide plan and a tall tail."""
    with pdf.open() as doc:
        for w, h, angle, token, location in [
            (424, 204, 0, "START101", (80, 110)),
            (208, 480, 90, "VALVE202", (40, 220)),
            (612, 792, 0, "REPORT404", (24, 54)),
            (1100, 1500, 90, "REMOTE427", (960, 70)),
            (500, 960, 0, "FINISH606", (60, 890)),
        ]:
            if len(doc) == 2:
                data, _ = scan_pdf(SAMPLES["eng"], 270, 16)
                with pdf.open(stream=data, filetype="pdf") as scan:
                    doc.insert_pdf(scan)
            page = doc.new_page(width=w + 24, height=h + 24)
            page.set_cropbox(pdf.Rect(12, 12, w + 12, h + 12))
            page.insert_text(location, token, fontsize=16)
            page.set_rotation(angle)
        doc.save(path)
    return path


def open_flow(win, path):
    win.open_file(path)
    wait(lambda: win.path == path and win.ready and not win.busy)
    win.toggle_flow()
    wait(lambda: win.flow is not None and win.paper is win.flow)
    active(win)


def active(win, index=None):
    wait(
        lambda: (
            win.ready
            and not win.busy
            and (index is None or win.index == index)
            and win.flow.pages.get(win.index) is win.canvas
            and win.canvas.data is not None
        )
    )
    assert win.canvas.data["index"] == win.index == win.side.current
    assert win.page.text() == str(win.index + 1)
    assert win.canvas.isVisible()
    assert bounds(win, win.canvas).intersects(win.paper.viewport().rect())


def bounds(win, page):
    return QRect(page.mapTo(win.paper.viewport(), QPoint()), page.size())


def center(rect, zoom):
    x, y, r, b = rect[:4]
    return QPoint(round((x + r) * zoom / 2), round((y + b) * zoom / 2))


def select(win, page, token):
    word = next(w for w in page.data["words"] if w[4] == token)
    point = center(word, win.zoom)
    viewport = win.paper.viewport()
    assert viewport.rect().contains(page.mapTo(viewport, point))
    QTest.mouseClick(page, Qt.MouseButton.LeftButton, pos=point)
    assert win.canvas.text() == token


def ready_pair(win):
    wait(lambda: all(i in win.flow.pages and win.flow.pages[i].data for i in (0, 1)))
    first, second = (win.flow.pages[i] for i in (0, 1))
    assert bounds(win, first).bottom() < bounds(win, second).top()
    assert first.width() == pytest.approx(424 * win.zoom, abs=1)
    assert second.width() == pytest.approx(480 * win.zoom, abs=1)
    assert second.height() == pytest.approx(208 * win.zoom, abs=1)
    return first, second


def retained_bytes(win):
    """Deduplicate implicitly shared QImages and include visible pages outside the LRU."""
    images = {}
    data = list(win.cache.values())
    for page in win.flow.pages.values():
        if page.data:
            data.append(page.data)
        data.extend(page.tiles.values())
    for record in data:
        image = record["image"]
        images[image.cacheKey()] = image.sizeInBytes()
    return sum(images.values())


def test_secondary_page_click_handoff_rotate_save_and_reopen(viewer, tmp_path):
    win = viewer
    path = mixed(tmp_path / "mixed.pdf")
    raw = path.read_bytes()
    initial = inspect_copy(path)
    open_flow(win, path)
    first, second = ready_pair(win)
    select(win, first, "START101")
    active(win, 0)
    select(win, second, "VALVE202")
    active(win, 1)
    assert not first.selected
    location = bounds(win, win.canvas).topLeft()
    win.highlight.click()
    wait(lambda: win.state["dirty"])
    active(win, 1)
    assert win.canvas.text() == "VALVE202"
    assert bounds(win, win.canvas).topLeft() == location
    # A preceding page's learned height can shift the scrollbar origin
    # without moving the active page. Compare the bar after that refill.
    ready_pair(win)
    vbar = win.flow.verticalScrollBar()
    handoff = win.zoom, vbar.value(), win.state.copy()
    win.switch.click()
    QTest.qWait(30)
    active(win, 1)
    assert win.editor and win.canvas.text() == "VALVE202"
    assert handoff == (win.zoom, vbar.value(), win.state)
    assert bounds(win, win.canvas).topLeft() == location
    for button, angle in [(win.rotate, 180), (win.undo, 90), (win.redo, 180)]:
        button.click()
        active(win, 1)
        assert win.canvas.data["rotation"] == angle
        assert win.canvas.width() == pytest.approx((208 if angle == 180 else 480) * win.zoom, abs=1)
        assert all(key[0] == win.state["revision"] for key in win.cache)
    result = tmp_path / "checked.pdf"
    win.save(result)
    wait(lambda: not win.busy and result.exists())
    assert not win.state["dirty"] and path.read_bytes() == raw
    checked = inspect_copy(result)
    assert len(checked) == len(initial)
    assert all(checked[i] == initial[i] for i in initial if i != 2)
    assert checked[2][0] != initial[2][0] and checked[2][1] == "VALVE202"
    parsed = PdfReader(result, strict=True)
    assert parsed.pages[1].rotation == 180
    assert [len(page.get("/Annots", [])) for page in parsed.pages] == [0, 1, 0, 0, 0, 0]
    assert parsed.pages[1]["/Annots"][0].get_object()["/Subtype"] == "/Highlight"


def test_scroll_out_of_selection_then_find_rotated_far_edge(viewer, tmp_path):
    win = viewer
    open_flow(win, mixed(tmp_path / "engineering.pdf"))
    _, second = ready_pair(win)
    select(win, second, "VALVE202")
    win.show_find()
    win.search.setText("START101")
    win.find(-1)
    active(win, 0)
    first, second = ready_pair(win)
    assert first.hits and not second.hits
    select(win, first, "START101")
    view = win.paper.viewport()
    bar = win.paper.verticalScrollBar()
    spot = view.rect().center()
    wheel = QWheelEvent(
        QPointF(spot),
        QPointF(view.mapToGlobal(spot)),
        QPoint(),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    before = bar.value()
    QApplication.sendEvent(view, wheel)
    wait(lambda: bar.value() > before)
    bar.setValue(bar.maximum())
    active(win, 5)
    assert not win.canvas.selected and not win.highlight.isEnabled()
    assert bar.value() == bar.maximum()
    assert bounds(win, win.canvas).bottom() == view.rect().bottom()
    select(win, win.canvas, "FINISH606")
    win.show_find()
    win.search.setText("REMOTE427")
    QTest.keyClick(win.search, Qt.Key.Key_Return)
    active(win, 4)
    (hit,) = win.canvas.hits
    for x, y in (hit[:2], hit[2:]):
        position = win.canvas.mapTo(view, QPoint(round(x * win.zoom), round(y * win.zoom)))
        assert view.rect().contains(position)
    select(win, win.canvas, "REMOTE427")
    assert not any(c.selected for i, c in win.flow.pages.items() if i != 4)
    win.toggle_flow()
    wait(lambda: win.paper is not win.flow and win.ready and not win.busy)
    assert win.index == win.canvas.data["index"] == 4
    assert "REMOTE427" in {w[4] for w in win.canvas.data["words"]}
    win.toggle_flow()
    active(win, 4)


def test_reversed_jump_does_not_leave_a_visible_placeholder(viewer, tmp_path):
    win = viewer
    path = mixed(tmp_path / "cancelled-jump.pdf")
    win.open_file(path)
    wait(lambda: win.ready)
    # Coalesce these operations before Qt dispatches the intermediate render.
    win.toggle_flow()
    win.goto(2)
    win.goto(0)
    active(win, 0)
    ready_pair(win)
    wait(lambda: 2 in win.flow.pages and win.flow.pages[2].data is not None)
    scan = win.flow.pages[2]
    assert scan.data["index"] == 2 and scan.isVisible()
    assert bounds(win, scan).intersects(win.paper.viewport().rect())
    assert not scan.data["words"]
    QTest.mouseClick(scan, Qt.MouseButton.LeftButton, pos=QPoint(30, 25))
    active(win, 2)
    win.resize(920, 550)
    QTest.qWait(30)
    # A smaller viewport must not allow edits to a wholly invisible page.
    active(win)


def test_recycled_scan_has_fresh_ocr_text_and_pixels(viewer, tmp_path):
    win = viewer
    path = mixed(tmp_path / "inspection.pdf")
    open_flow(win, path)
    win.goto(2)
    active(win, 2)
    assert not win.canvas.data["words"]
    before = hashlib.sha256(win.canvas.data["image"].constBits()).digest()
    win.toggle_editor()
    win.edit("ocr", language="eng")
    active(win, 2)
    assert win.canvas.data["reviewable"]
    win.goto(5)
    active(win, 5)
    win.search.setText("Invoice number 7821")
    win.find(-1)
    active(win, 2)
    assert win.canvas.hits and win.canvas.data["reviewable"]
    assert hashlib.sha256(win.canvas.data["image"].constBits()).digest() == before
    select(win, win.canvas, "7821")
    win.undo.click()
    active(win, 2)
    assert not win.canvas.data["words"] and not win.canvas.data["reviewable"]
    assert not win.canvas.text() and not win.canvas.hits


def test_fast_distant_jumps_and_structural_revisions(viewer, tmp_path):
    win = viewer
    path = tmp_path / "numbered.pdf"
    make_pdf(path, 1000)
    original = path.read_bytes()
    open_flow(win, path)
    for index in (999, 2, 371, 48, 650, 87):
        win.goto(index)
    active(win, 87)
    win.scale(1)
    win.scale(-1)
    active(win, 87)
    win.toggle_editor()
    for action, page, token in [
        ("duplicate", 87, "ID000088"),
        ("delete", 88, "ID000089"),
        ("undo", 88, "ID000088"),
        ("redo", 88, "ID000089"),
    ]:
        win.goto(page)
        active(win, page)
        win.edit(action)
        active(win, page)
        assert token in {w[4] for w in win.canvas.data["words"]}
        assert all(key[0] == win.state["revision"] for key in win.cache)
    assert win.state["count"] == 1000
    bar = win.flow.verticalScrollBar()
    for target in (0, 523, 999):
        win.goto(target)
        active(win, target)
        assert f"ID{target + 1:06d}" in {w[4] for w in win.canvas.data["words"]}
        assert len(win.cache) <= 8 and retained_bytes(win) <= 48 * 1024**2
    assert bar.value() > 0 and path.read_bytes() == original


def test_scale_eviction_preserves_active_canvas_and_budget(viewer, source):
    win = viewer
    open_flow(win, source)
    win.goto(1)
    active(win, 1)
    for delta in (3, 1, 1, 1, 1, 1, 1, -1, -1):
        win.scale(delta)
        active(win, 1)
        assert win.key in win.cache
        assert win.cache[win.key]["image"].cacheKey() == win.canvas.data["image"].cacheKey()
        assert len(win.cache) <= 8
        assert retained_bytes(win) <= 48 * 1024**2
    wait(lambda: win.canvas.tiles)
    assert retained_bytes(win) <= 48 * 1024**2
    win.fit()
    active(win, 1)
    assert "library" in {w[4] for w in win.canvas.data["words"]}


def test_visible_shelf_labels_outnumber_the_page_cache(viewer, tmp_path):
    win = viewer
    path = tmp_path / "labels.pdf"
    count = 24
    with pdf.open() as doc:
        for index in range(count):
            page = doc.new_page(width=360, height=24)
            page.insert_text((12, 16), f"LABEL{index:03d}", fontsize=11)
        doc.save(path)
    open_flow(win, path)
    wait(lambda: 1 in win.flow.pages and win.flow.pages[1].data)
    view = win.flow.viewport()
    stride = bounds(win, win.flow.pages[1]).y() - bounds(win, win.flow.pages[0]).y()
    visible = ceil(view.height() / stride)
    assert 8 < visible < count

    def verify(indices):
        wait(lambda: all(i in win.flow.pages and win.flow.pages[i].data for i in indices))
        for i in indices:
            sheet = win.flow.pages[i]
            assert sheet.isVisible() and view.rect().intersects(bounds(win, sheet))
            assert sheet.data["index"] == i
            assert sheet.data["words"][0][4] == f"LABEL{i:03d}"
        assert len(win.cache) <= 8 and retained_bytes(win) <= 48 * 1024**2

    verify(range(visible))
    # Activate a sheet whose image is still displayed despite leaving the LRU.
    cached = {key[1] for key in win.cache}
    target = next(i for i in range(1, visible - 1) if i not in cached)
    select(win, win.flow.pages[target], f"LABEL{target:03d}")
    active(win, target)
    verify(range(visible))
    bar = win.flow.verticalScrollBar()
    bar.setValue(bar.maximum())
    active(win, count - 1)
    verify(range(count - visible, count))
    assert not win.canvas.text()


def test_native_scrollbar_beyond_signed_int_height(viewer, tmp_path):
    # Custom units keep the raw page within 14,400 points. At 500% the
    # cumulative logical height exceeds what QScrollBar can represent.
    win = viewer
    path = tmp_path / "tall.pdf"
    count = 301
    with pdf.open() as doc:
        for index in range(count):
            page = doc.new_page(width=60, height=9600)
            page.insert_text((2, 12), f"ID{index:03d}", fontsize=6)
            doc.xref_set_key(page.xref, "UserUnit", "128")
        doc.save(path)
    open_flow(win, path)
    win.scale(40)
    active(win, 0)
    assert win.canvas.height() * count > 2**31
    bar = win.flow.verticalScrollBar()
    for index, fraction in ((300, 1), (150, 0.5), (0, 0)):
        bar.setValue(round(bar.maximum() * fraction))
        active(win, index)
        assert f"ID{index:03d}" in {w[4] for w in win.canvas.data["words"]}
        assert retained_bytes(win) <= 48 * 1024**2
    view = win.flow.viewport()
    pos = view.rect().center()
    origin = bounds(win, win.canvas).top()
    event = QWheelEvent(
        QPointF(pos),
        QPointF(view.mapToGlobal(pos)),
        QPoint(0, -3),
        QPoint(),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    QApplication.sendEvent(view, event)
    assert bounds(win, win.canvas).top() == origin - 3
