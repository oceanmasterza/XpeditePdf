"""Focused regressions for transitions between the two page layouts."""

import os
from pathlib import Path
from time import monotonic

import pymupdf as pdf
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from apps.window import Window
from benchmarks.large import make_pdf
from benchmarks.plans import fixture


def wait(check):
    until = monotonic() + 8
    while not check():
        assert monotonic() < until
        QTest.qWait(5)


@pytest.fixture
def reader(monkeypatch):
    app = QApplication.instance() or QApplication([])
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: errors.append(self.text()))
    win = Window()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.show()
    try:
        yield win
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()
    assert not errors


def open_doc(win, path):
    win.open_file(path)
    wait(lambda: win.ready and not win.busy and win.path == path)


def show_flow(win):
    assert win.flow is None
    win.scroll_mode.click()
    wait(lambda: win.ready and win.flow is not None)
    assert win.scroll_mode.isChecked() and win.paper is win.flow


def test_continuous_preview_starts_before_next_fast_wheel_input(reader, tmp_path):
    path = tmp_path / "preview.pdf"
    make_pdf(path, 15)
    open_doc(reader, path)
    nav = reader.navigation
    assert nav.idle.interval() == 42
    show_flow(reader)
    reader.goto(10)
    wait(lambda: reader.ready and reader.index == 10)
    assert nav.distant and nav.idle.interval() == 42
    reader.goto(9)
    wait(lambda: reader.ready and reader.index == 9)
    assert not nav.distant and nav.direction == -1
    assert 0 < nav.idle.interval() < 8
    wait(lambda: reader.flow.key_for(8) in reader.cache)
    assert reader.index == 9 and reader.canvas.data["index"] == 9


def zoom_at(win, point):
    viewport = win.paper.viewport()
    event = QWheelEvent(
        QPointF(point),
        QPointF(viewport.mapToGlobal(point)),
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.ControlModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    old = win.zoom
    QApplication.sendEvent(viewport, event)
    wait(lambda: win.ready and win.zoom > old)


def test_selection_hits_and_vertical_anchor_survive_mode_changes(reader, source):
    win = reader
    open_doc(win, source)
    win.search.setText("library")
    win.find(1)
    wait(lambda: not win.busy and win.ready and win.canvas.hits)
    matches = win.canvas.hits.copy()
    show_flow(win)
    assert win.canvas.hits == matches
    win.toggle_flow()
    assert win.canvas.hits == matches
    x, y, r, b = matches[0]
    QTest.mouseClick(
        win.canvas,
        Qt.MouseButton.LeftButton,
        pos=QPoint(round((x + r) * win.zoom / 2), round((y + b) * win.zoom / 2)),
    )
    assert win.canvas.text() == "library"
    win.paper.verticalScrollBar().setValue(80)
    for _ in range(3):
        show_flow(win)
        assert win.flow.y == 80
        assert win.canvas.text() == "library" and not win.canvas.hits
        win.toggle_editor()
        win.toggle_flow()
        wait(lambda: win.ready and win.paper is win.single)
        assert win.paper.verticalScrollBar().value() == 80
        assert win.canvas.text() == "library" and not win.canvas.hits
        assert not win.scroll_mode.isChecked()
        QTest.qWait(20)


def test_zoom_at_secondary_page_and_open_new_revision(reader, source, tmp_path):
    win = reader
    open_doc(win, source)
    show_flow(win)
    flow = win.flow
    flow.scroll_by(540)
    wait(lambda: 1 in flow.pages and flow.pages[1].data)
    assert win.index == 0
    point = flow.pages[1].pos() + QPoint(374, 70)
    assert flow.viewport().rect().contains(point)
    zoom_at(win, point)
    assert win.index == 1
    assert (point.y() - win.canvas.y()) / win.zoom == pytest.approx(70 / (4 / 3), abs=1)
    for delta in (1, -1, 2, -1):
        win.scale(delta)
    path = fixture(tmp_path / "new.pdf")
    open_doc(win, path)
    assert win.index == 0 and win.flow is flow
    wait(lambda: win.canvas.tiles)
    assert "CEDAR" in {w[4] for w in win.canvas.data["words"]}
    assert all(p.data["size"] == [2400, 1680] for p in flow.pages.values() if p.data)


def test_very_tall_estimate_shrinks_under_scroll_thumb(reader, tmp_path):
    win = reader
    path = tmp_path / "short-substitution.pdf"
    with pdf.open() as doc:
        for i in range(10):
            page = doc.new_page(width=260, height=150 if i == 5 else 10000)
            page.insert_text((18, 42), f"FLOOR{i}")
            if i != 5:
                doc.xref_set_key(page.xref, "UserUnit", "10")
        doc.save(path)
    open_doc(win, path)
    show_flow(win)
    bar = win.flow.verticalScrollBar()
    bar.setValue(round(bar.maximum() * 0.55))
    wait(lambda: win.ready and win.index == 5)
    assert win.canvas.geometry().intersects(win.flow.viewport().rect())
    assert "FLOOR5" in {w[4] for w in win.canvas.data["words"]}


def test_detail_pan_and_sheet_boundary(reader, tmp_path):
    win = reader
    path = fixture(tmp_path / "Cedar Junction.pdf")
    open_doc(win, path)
    show_flow(win)
    flow = win.flow
    flow.pan(570, 720)
    wait(lambda: win.canvas.tiles)
    point = QPoint(245, 175)

    def location():
        local = win.canvas.mapFrom(flow.viewport(), point)
        return (local.x() / win.zoom, local.y() / win.zoom)

    original = location()
    zoom_at(win, point)
    wait(lambda: win.canvas.tiles)
    assert location() == pytest.approx(original, abs=1)
    win.fit()
    wait(lambda: win.ready)
    flow.scroll_by(win.canvas.height() // 3)
    wait(lambda: all(i in flow.pages and flow.pages[i].data for i in (0, 1)))
    if os.environ.get("PDFSUITE_NAV_CAPTURES"):
        wait(lambda: len(win.model.cache) == 3)
        home = Path("build/flow")
        home.mkdir(parents=True, exist_ok=True)
        assert win.grab().save(str(home / "junction.png"))
        win.toggle_theme()
        QTest.qWait(50)
        assert win.grab().save(str(home / "junction-dark.png"))
    win.toggle_flow()
    wait(lambda: win.ready)
    assert win.index == 0
