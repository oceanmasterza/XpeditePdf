"""Adversarial navigation checks with generated PDFs and the Windows Qt worker."""

import hashlib
import json
import os
import time
from math import ceil
from pathlib import Path
from threading import Event

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from reportlab.pdfgen.canvas import Canvas

from apps.bridge import Bridge, VisibleFrame
from apps.printing import PrintJob
from apps.window import Window
from benchmarks.large import make_pdf
from benchmarks.ocr_range import generate, inspect_copy


def until(check):
    deadline = time.monotonic() + 15
    while not check():
        assert time.monotonic() < deadline, "Timed out waiting for navigation"
        QTest.qWait(8)


def displayed(win, page):
    until(lambda: win.ready and not win.busy and win.index == page)
    assert win.canvas.data["index"] == page and win.page.text() == str(page + 1)
    assert win.side.current == page
    assert win.canvas.data["zoom"] == pytest.approx(win.zoom * win.devicePixelRatioF())


@pytest.fixture(scope="module")
def qt():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


@pytest.fixture
def window(qt, monkeypatch):
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda message: errors.append(message.text()))
    win = Window()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    win.show()
    QTest.qWait(30)
    try:
        yield win
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        qt.processEvents()
    assert not errors, errors


def capture(win, name):
    if os.environ.get("PDFSUITE_NAV_CAPTURES") == "1":
        directory = Path("build/navigation-review")
        directory.mkdir(parents=True, exist_ok=True)
        scale = round(win.devicePixelRatioF() * 100)
        assert win.grab().save(str(directory / f"{name}-{scale}.png"))


def signature(win):
    return hashlib.sha256(win.canvas.data["image"].constBits()).digest()


def assert_bound(win):
    assert win.key in win.cache
    assert win.cache[win.key]["image"].cacheKey() == win.canvas.data["image"].cacheKey()
    assert len(win.cache) <= 8
    images = [*win.cache.values(), *win.canvas.tiles.values()]
    used = sum(data["image"].sizeInBytes() for data in images)
    assert used <= 48 * 1024**2
    return used


def center(word, zoom):
    x, y, right, bottom, *_ = word
    return QPoint(round((x + right) * zoom / 2), round((y + bottom) * zoom / 2))


class ControlledPipe:
    """Record actual dispatches and independently control worker completion."""

    def __init__(self):
        self.sent = []

    def send_bytes(self, message):
        self.sent.append(json.loads(message))


@pytest.fixture
def bridge(qt):
    transport = Bridge()
    transport.proc = True
    transport.pipe = ControlledPipe()
    transport.cancel = Event()
    return transport


def test_foreground_promotion_drops_obsolete_jump_before_find(bridge):
    seen = []
    bridge.submit("prefetch", lambda _: seen.append("speculative"), index=1, zoom=1)
    bridge.submit("render", lambda _: seen.append("obsolete"), index=50, zoom=1)
    bridge.submit("find", lambda _: seen.append("search"), index=50, query="id", direction=1)
    bridge.submit("render", lambda _: seen.append("current"), index=1, zoom=1)
    assert bridge.active == "render" and len(bridge.pipe.sent) == 1
    bridge.receive({"data": {}})
    bridge.pump()
    assert seen == ["current"] and bridge.active == "find"
    bridge.receive({"data": {}})
    bridge.pump()
    assert seen == ["current", "search"] and not bridge.queue and not bridge.current
    assert [r["action"] for r in bridge.pipe.sent] == ["prefetch", "find"]


def test_queued_cancellation_bypasses_display_work_and_resets(bridge):
    seen = []
    bridge.submit("thumb", seen.append, index=0, zoom=1)
    bridge.submit("prefetch", seen.append, index=3, zoom=1)
    bridge.submit("tile", seen.append, index=0, zoom=6)
    bridge.submit("find", seen.append, index=0, query="id", direction=1)
    bridge.submit("render", seen.append, index=1, zoom=1)
    bridge.interrupt()
    assert not bridge.cancel.is_set()
    bridge.receive({"data": {"name": "thumbnail"}})
    bridge.pump()
    assert bridge.active == "render" and not bridge.cancel.is_set()
    bridge.receive({"data": {"name": "foreground"}})
    bridge.pump()
    assert bridge.active == "find" and bridge.cancel.is_set()
    bridge.receive({"error": "Search cancelled"})
    bridge.pump()
    if bridge.current:
        assert bridge.active == "tile" and not bridge.cancel.is_set()
    assert seen == [{"name": "thumbnail"}, {"name": "foreground"}]


def test_background_error_does_not_swallow_later_foreground_error(bridge):
    alerts = []
    bridge.failed.connect(alerts.append)
    bridge.paint_error.connect(alerts.append)
    bridge.submit("prefetch", alerts.append, index=1, zoom=1)
    bridge.receive({"error": "Background"})
    assert not alerts
    bridge.submit("prefetch", alerts.append, index=1, zoom=1)
    bridge.submit("render", alerts.append, index=1, zoom=1)
    bridge.receive({"error": "Visible page failed"})
    assert alerts == ["Visible page failed"]


def test_visible_prefetch_failure_notifies_only_the_current_consumer(bridge):
    seen = []
    alerts = []
    bridge.paint_error.connect(alerts.append)
    stale = VisibleFrame(lambda _: pytest.fail("Obsolete consumer"))
    bridge.submit("prefetch", stale, index=1, zoom=1)
    bridge.submit("prefetch", VisibleFrame(seen.append), index=1, zoom=1)
    bridge.receive({"error": "Missing preview"})
    assert seen == [None] and not alerts
    bridge.submit("prefetch", stale, index=2, zoom=1)
    bridge.submit("render", VisibleFrame(seen.append), index=2, zoom=1)
    bridge.receive({"error": "Foreground"})
    assert seen == [None, None] and alerts == ["Foreground"]


def plan(path):
    """A 200 inch pipe layout with independent detail at the far page edge."""
    width, height = 14400, 1200
    doc = Canvas(str(path), pagesize=(width, height), invariant=True)
    doc.setStrokeColorRGB(0.82, 0.86, 0.90)
    doc.setLineWidth(0.2)
    for x in range(0, width, 24):
        doc.line(x, 0, x, height)
    for y in range(0, height, 24):
        doc.line(0, y, width, y)
    doc.setFillColorRGB(0.05, 0.14, 0.27)
    doc.setStrokeColorRGB(0.05, 0.14, 0.27)
    doc.setLineWidth(2)
    doc.rect(14, 12, width - 28, height - 24)
    doc.setLineWidth(4)
    doc.line(34, 600, width - 34, 600)
    for column in range(24):
        x = column * 600 + 260
        doc.line(x, 580, x, 620)
        doc.line(x, 590, x + 25, 610)
        doc.line(x, 610, x + 25, 590)
        doc.line(x + 25, 580, x + 25, 620)
        doc.setFont("Helvetica-Bold", 36)
        doc.drawString(x - 25, 690, f"PV-{column + 100}")
        doc.line(x + 100, 350, x + 100, 600)
        doc.circle(x + 100, 300, 50)
        doc.setFont("Helvetica", 18)
        doc.drawCentredString(x + 100, 294, f"P-{column + 20}")
        doc.line(x + 150, 300, x + 200, 300)
        doc.line(x + 200, 300, x + 200, 600)
    doc.setFillColorRGB(0.05, 0.25, 0.55)
    doc.rect(width - 180, 13, 165, 90, fill=1, stroke=0)
    doc.setFillColorRGB(1, 1, 1)
    doc.setFont("Helvetica-Bold", 20)
    doc.drawString(width - 160, 36, "LIMIT")
    doc.setFont("Helvetica", 7)
    doc.drawString(width - 160, 67, "FIELD JOINT 24     REV 03")
    # At 500% these bars have a two-point pitch per colour. A stretched
    # whole-page preview cannot resolve each individual white or blue band.
    for i in range(10):
        doc.rect(width - 160 + 4 * i, 77, 2, 9, fill=1, stroke=0)
    doc.showPage()
    doc.save()
    return path


def test_zoom_out_after_fit_on_wide_plan(window, tmp_path):
    win = window
    win.open_file(plan(tmp_path / "pipe.pdf"))
    displayed(win, 0)
    win.fit()
    displayed(win, 0)
    fitted = win.canvas.width()
    assert 0 < fitted <= win.paper.viewport().width()
    capture(win, "fit")
    win.scale(-1)
    displayed(win, 0)
    assert 0 < win.canvas.width() <= fitted


def test_wide_plan_zoom_keeps_both_axes_centered(window, tmp_path):
    win = window
    win.open_file(plan(tmp_path / "pipe.pdf"))
    displayed(win, 0)
    for bar in (win.paper.horizontalScrollBar(), win.paper.verticalScrollBar()):
        bar.setValue(bar.maximum() // 2)

    def visible_center():
        viewport = win.paper.viewport()
        point = win.canvas.mapFrom(viewport, viewport.rect().center())
        return point.x() / win.zoom, point.y() / win.zoom

    anchor = visible_center()
    for steps in [[1], [1, 1, -1, 1], [-1, -1, 1]]:
        for step in steps:
            win.scale(step)
        displayed(win, 0)
        assert visible_center() == pytest.approx(anchor, abs=2)


def test_far_edge_hit_is_visible_at_maximum_zoom(window, tmp_path):
    win = window
    win.open_file(plan(tmp_path / "pipe.pdf"))
    displayed(win, 0)
    win.scale(40)
    displayed(win, 0)
    win.search.setText("LIMIT")
    win.find(1)
    displayed(win, 0)
    (hit,) = win.canvas.hits
    view = win.paper.viewport()
    await_tiles(win)
    for x, y in (hit[:2], hit[2:]):
        location = win.canvas.mapTo(view, QPoint(round(x * win.zoom), round(y * win.zoom)))
        assert view.rect().contains(location), f"hit corner outside viewport at {location}"
    verify_bands(win, False)
    QTest.mouseClick(win.canvas, Qt.MouseButton.LeftButton, pos=center(hit, win.zoom))
    assert win.canvas.text() == "LIMIT"
    capture(win, "selected")
    win.toggle_editor()
    win.toggle_theme()
    win.edit("rotate", angle=90)
    displayed(win, 0)
    win.find(1)
    displayed(win, 0)
    assert win.canvas.hits and win.canvas.data["rotation"] == 90
    await_tiles(win)
    verify_bands(win, True)
    capture(win, "rotated")


def await_tiles(win):
    assert win.canvas.data["detail"]
    until(lambda: win.canvas.tiles and set(win.navigation.visible_tiles()) == set(win.canvas.tiles))
    for (x, y), data in win.canvas.tiles.items():
        assert (data["index"], data["zoom"]) == (win.index, win.canvas.data["zoom"])
        assert (x, y) == (data["x"], data["y"])
    return assert_bound(win)


def verify_bands(win, rotated):
    """Inspect the painted viewport, independently of worker tile metadata."""
    view = win.paper.viewport()
    frame = view.grab().toImage()
    for i in range(20):
        x = 14400 - 159 + 2 * i
        canvas_x, canvas_y = (81, x) if rotated else (x, 1200 - 81)
        pixel = QPoint(round(canvas_x * win.zoom), round(canvas_y * win.zoom))
        location = win.canvas.mapTo(view, pixel)
        assert view.rect().contains(location)
        rgb = frame.pixelColor(location * frame.devicePixelRatioF())
        if i % 2:
            assert rgb.red() < 30 and 45 < rgb.green() < 85 and 120 < rgb.blue() < 160
        else:
            assert min(rgb.getRgb()[:3]) > 230


def test_rapid_page_zoom_search_and_new_file(window, source, tmp_path):
    win = window
    path = tmp_path / "numbered.pdf"
    make_pdf(path, 600)
    win.open_file(path)
    displayed(win, 0)
    for page in (1, 2, 590, 599, 72, 70, 71, 22):
        win.goto(page)
        win.scale(1)
        win.scale(-1)
    displayed(win, 22)
    assert "ID000023" in {w[4] for w in win.canvas.data["words"]}
    win.search.setText("ID000593")
    win.find(1)
    win.goto(350)
    win.scale(1)
    displayed(win, 592)
    assert win.canvas.hits and "ID000593" in {w[4] for w in win.canvas.data["words"]}
    win.goto(0)
    win.open_file(source)
    until(lambda: win.path == source)
    displayed(win, 0)
    QTest.qWait(180)
    assert not win.canvas.hits and not win.canvas.selected
    assert not win.search.text()
    assert all(0 <= index < 3 for index in win.model.cache)
    assert all("library" in {word[4] for word in item["words"]} for item in win.cache.values())
    assert "library" in {word[4] for word in win.canvas.data["words"]}


def test_release_selection_during_uncached_zoom(window, source):
    win = window
    win.open_file(source)
    displayed(win, 0)
    word = win.canvas.data["words"][0]
    point = center(word, win.zoom)
    QTest.mousePress(win.canvas, Qt.MouseButton.LeftButton, pos=point)
    assert win.canvas.text() == word[4]
    win.scale(1)
    QTest.mouseRelease(win.canvas, Qt.MouseButton.LeftButton, pos=point)
    displayed(win, 0)
    assert win.canvas.anchor is None and win.canvas.text() == word[4]


def test_scale_change_during_uncached_render_uses_new_device_zoom(window, source, qt, monkeypatch):
    win = window
    win.open_file(source)
    displayed(win, 0)
    previous = win.devicePixelRatioF()
    target = 1.5 if previous != 1.5 else 2.0
    win.scale(1)
    assert not win.ready
    monkeypatch.setattr(win, "devicePixelRatioF", lambda: target)
    qt.sendEvent(win, QEvent(QEvent.Type.DevicePixelRatioChange))
    displayed(win, 0)
    assert win.key[-1] == target and win.canvas.data["zoom"] == pytest.approx(win.zoom * target)


def test_4k_size_viewport_covers_every_visible_grid_cell(window, source):
    win = window
    win.open_file(source)
    displayed(win, 0)
    win.scale(40)
    displayed(win, 0)
    await_tiles(win)
    ratio = win.devicePixelRatioF()
    # Resize through both tile grids. An offset near a grid boundary forces
    # extra partial rows and columns at both ends of the visible rectangle.
    for width, height in ((3840, 2160), (2160, 1400), (3840, 2160)):
        win.resize(round(width / ratio), round(height / ratio))
        for bar in (win.paper.horizontalScrollBar(), win.paper.verticalScrollBar()):
            bar.setValue(round(734 / ratio))
        QTest.qWait(20)
        await_tiles(win)
        view = win.paper.viewport()
        corner = win.canvas.mapFrom(view, QPoint())
        x0, y0 = corner.x() * ratio, corner.y() * ratio
        x1, y1 = x0 + view.width() * ratio, y0 + view.height() * ratio
        edge = next(iter(win.canvas.tiles.values()))["edge"]
        # Use the actual viewport. The scheduler itself can omit edge cells
        # if the selected grid overshoots the budget.
        required = {
            (x, y)
            for y in range(int(y0) // edge * edge, ceil(y1), edge)
            for x in range(int(x0) // edge * edge, ceil(x1), edge)
        }
        assert required <= set(win.canvas.tiles)
        assert all(item["edge"] == edge for item in win.canvas.tiles.values())


def test_delayed_prefetch_ignored_after_context_changes(window, source, tmp_path, monkeypatch):
    win = window
    real = win.bridge.submit
    pending = []

    def defer(action, callback, **kwargs):
        if action == "prefetch":
            pending.append((callback, kwargs))
            return
        real(action, callback, **kwargs)

    def take(target):
        until(lambda: pending)
        callback, request = pending.pop()
        assert request["index"] == target
        pending.clear()
        data = dict(win.canvas.data, index=target, stale=True)

        def publish_late():
            before = list(win.cache)
            callback(data)
            assert before == list(win.cache)
            assert not any(item.get("stale") for item in win.cache.values())
            assert_bound(win)

        return publish_late

    monkeypatch.setattr(win.bridge, "submit", defer)
    path = tmp_path / "directions.pdf"
    make_pdf(path, 21)

    def open_for_prefetch(document):
        win.open_file(document)
        until(lambda: win.path == document)
        displayed(win, 0)
        if win.zoom * win.devicePixelRatioF() > 2:
            # Neighbour preloading is disabled above the tile threshold.
            win.zoom = 2 / win.devicePixelRatioF()
            win.render()
            displayed(win, 0)

    open_for_prefetch(path)
    old = take(1)
    # Another file starts at the same revision, page, zoom and display scale.
    open_for_prefetch(source)
    old()
    old = take(1)
    open_for_prefetch(path)
    old()
    old = take(1)
    win.scale(1)
    displayed(win, 0)
    old()
    old = take(1)
    win.goto(15)
    displayed(win, 15)
    old()
    old = take(16)
    win.goto(10)
    displayed(win, 10)
    old()
    old = take(9)
    win.search.setText("ID000004")
    win.find(1)
    displayed(win, 3)
    old()
    assert win.canvas.hits
    old = take(2)
    win.toggle_editor()
    win.edit("rotate", angle=90)
    displayed(win, 3)
    old()
    assert win.canvas.data["rotation"] == 90 and not win.canvas.hits
    assert all(key[0] == win.state["revision"] for key in win.cache)


def test_byte_budget_evicts_old_pages_without_losing_current(window, tmp_path):
    win = window
    path = tmp_path / "pressure.pdf"
    make_pdf(path, 20)
    win.open_file(path)
    displayed(win, 0)
    # Eight of these page-sized RGB images exceed 48 MiB, independently of DPI.
    win.zoom = 2.4 / win.devicePixelRatioF()
    win.render()
    displayed(win, 0)
    assert 8 * win.canvas.data["image"].sizeInBytes() > 48 * 1024**2
    until(lambda: any(key[1] == 1 and key[2] == win.zoom for key in win.cache))
    win.goto(1)
    assert win.ready
    for page in (2, 3, 4, 5, 6, 7, 8, 9, 10, 5, 17, 19):
        win.goto(page)
        displayed(win, page)
        assert_bound(win)
        assert f"ID{page + 1:06d}" in [word[4] for word in win.canvas.data["words"]]
    until(lambda: any(key[1] == 18 for key in win.cache))
    assert_bound(win)
    assert len(win.cache) < 8 and all(key[1] for key in win.cache)
    page_cache_count = len(win.cache)
    win.scale(30)
    displayed(win, 19)
    samples = []
    for fraction in (0.0, 0.42, 1.0, 0.32, 0.72):
        for bar in (win.paper.verticalScrollBar(), win.paper.horizontalScrollBar()):
            bar.setValue(round(fraction * bar.maximum()))
        samples.append(await_tiles(win))
        assert len(win.cache) <= page_cache_count
    assert max(samples) > 36 * 1024**2
    win.resize(900, 550)
    QTest.qWait(20)
    await_tiles(win)
    win.fit()
    displayed(win, 19)
    assert not win.canvas.tiles and not win.canvas.data["detail"]


def test_late_real_tile_after_scroll_zoom_page_revision_and_file(
    window, source, tmp_path, monkeypatch
):
    win = window
    path = tmp_path / "tiles.pdf"
    make_pdf(path, 10)
    real = win.bridge.submit
    delayed = []

    def hold(action, callback, **kwargs):
        if action == "tile":
            return real(action, lambda data: delayed.append((callback, data)), **kwargs)
        return real(action, callback, **kwargs)

    def late():
        until(lambda: delayed)
        callback, tile = delayed.pop()
        delayed.clear()

        def trigger():
            before = tuple(win.canvas.tiles)
            callback(tile)
            assert tuple(win.canvas.tiles) == before

        return trigger

    win.open_file(path)
    displayed(win, 0)
    monkeypatch.setattr(win.bridge, "submit", hold)
    win.scale(30)
    displayed(win, 0)
    old = late()
    for bar in (win.paper.verticalScrollBar(), win.paper.horizontalScrollBar()):
        bar.setValue(bar.maximum())
    old()
    old = late()
    win.scale(-1)
    displayed(win, 0)
    old()
    old = late()
    win.goto(1)
    displayed(win, 1)
    old()
    old = late()
    win.toggle_editor()
    win.edit("rotate", angle=90)
    displayed(win, 1)
    old()
    old = late()
    win.edit("undo")
    displayed(win, 1)
    old()
    old = late()
    monkeypatch.setattr(win.bridge, "submit", real)
    win.open_file(source)
    displayed(win, 0)
    old()
    win.scale(30)
    displayed(win, 0)
    await_tiles(win)
    assert "library" in {word[4] for word in win.canvas.data["words"]}


def test_mixed_scan_editor_revision_and_reopen(window, tmp_path):
    win = window
    source = tmp_path / "maintenance.pdf"
    expected = generate(source)
    raw = source.read_bytes()
    before = inspect_copy(source)
    win.open_file(source)
    displayed(win, 0)
    win.goto(2)
    displayed(win, 2)
    assert not win.canvas.data["words"]
    unmarked = signature(win)
    win.toggle_editor()
    win.edit("ocr", language="eng")
    displayed(win, 2)
    assert signature(win) == unmarked
    assert win.canvas.data["reviewable"]
    win.goto(1)
    displayed(win, 1)
    win.search.setText("Invoice number 8203")
    win.find(1)
    displayed(win, 2)
    assert win.canvas.hits
    win.toggle_editor()
    word = next(w for w in win.canvas.data["words"] if w[4] == "8203")
    QTest.mouseClick(win.canvas, Qt.MouseButton.LeftButton, pos=center(word, win.zoom))
    assert win.canvas.text() == "8203"
    win.mark()
    displayed(win, 2)
    marked = signature(win)
    assert marked != unmarked and win.canvas.text() == "8203"
    win.toggle_editor()
    assert win.canvas.text() == "8203"
    until(lambda: 2 in win.model.cache)
    capture(win, "highlight")
    win.edit("rotate", angle=90)
    displayed(win, 2)
    rotated = signature(win)
    assert win.canvas.data["rotation"] == 180
    win.goto(4)
    displayed(win, 4)
    win.edit("undo")
    displayed(win, 4)
    win.goto(2)
    displayed(win, 2)
    assert win.canvas.data["rotation"] == 90 and signature(win) == marked
    win.edit("redo")
    displayed(win, 2)
    assert signature(win) == rotated and not win.canvas.hits
    out = tmp_path / "reviewed.pdf"
    win.save(out)
    until(lambda: not win.busy and out.exists())
    result = inspect_copy(out)
    assert all(result[n] == before[n] for n in before if n != 3)
    assert result[3][1] == expected[3] and result[3][0] != before[3][0]
    checked = PdfReader(out, strict=True).pages[2]
    assert checked.rotation == 180
    assert checked["/Annots"][0].get_object()["/Subtype"] == "/Highlight"
    assert " ".join(checked.extract_text().split()) == expected[3]
    assert source.read_bytes() == raw
    win.open_file(out)
    displayed(win, 0)
    win.goto(2)
    displayed(win, 2)
    assert signature(win) == rotated and not win.canvas.data["reviewable"]


def test_cancel_queued_print_then_search_and_print_again(printer_thread, window, source, tmp_path):
    win = window
    win.open_file(source)
    displayed(win, 0)
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setResolution(144)
    cancelled = tmp_path / "cancelled.pdf"
    printer.setOutputFileName(str(cancelled))
    win.goto(2)
    win.scale(1)
    job = PrintJob(win, printer, range(1, 3))
    job.start()
    assert win.busy and win.print_job is job
    win.cancel_job()
    until(lambda: not win.busy and win.print_job is None)
    assert job.cancelled and job.position == 0 and not cancelled.exists()
    win.search.setText("report 2")
    win.find(1)
    displayed(win, 1)
    assert win.canvas.hits
    output = tmp_path / "complete.pdf"
    printer.setOutputFileName(str(output))
    job = PrintJob(win, printer, [2, 1])
    job.start()
    until(lambda: not win.busy and win.print_job is None)
    assert job.position == 2 and not job.cancelled
    with pdfium.PdfDocument(output) as doc:
        assert len(doc) == 2
        for index in (0, 1):
            image = doc[index].render().to_pil().convert("RGB")
            green = sum(
                n
                for n, (r, g, b) in image.getcolors(image.width * image.height)
                if g > 100 and max(r, b) < 30
            )
            assert green > 10000 if index else green == 0


@pytest.mark.parametrize("visible", [True, False])
def test_search_yields_only_to_visible_pages_and_cancel_reaches_next_slice(bridge, visible):
    seen = []

    def resume(data):
        bridge.submit("find", seen.append, query="last", offset=32)

    bridge.submit("find", resume, query="last", offset=0)
    bridge.submit("thumb", seen.append, index=2)
    bridge.submit(
        "prefetch", VisibleFrame(seen.append) if visible else seen.append, index=3, zoom=1
    )
    bridge.receive({"data": {"resume": 32}})
    if visible:
        assert bridge.active == "prefetch" and not bridge.cancel.is_set()
        bridge.interrupt()
        assert not bridge.cancel.is_set()
        bridge.receive({"data": {"page": 3}})
        bridge.pump()
        assert bridge.cancel.is_set() and seen == [{"page": 3}]
    assert bridge.active == "find" and bridge.request["offset"] == 32


def test_search_render_precedes_visible_neighbour(bridge):
    def resume(data):
        bridge.submit("find", lambda _: None, query="end", offset=40)

    bridge.submit("find", resume, query="end", offset=0)
    bridge.submit("prefetch", VisibleFrame(lambda _: None), index=2, zoom=1)
    bridge.submit("render", VisibleFrame(lambda _: None), index=4, zoom=1)
    bridge.receive({"data": {"resume": 40}})
    assert bridge.active == "render" and bridge.request["index"] == 4
    bridge.receive({"data": {}})
    bridge.pump()
    assert bridge.active == "find" and bridge.request["offset"] == 40
