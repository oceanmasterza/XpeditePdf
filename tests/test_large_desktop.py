"""Use the deterministic producer from the large-file benchmark."""

import hashlib
import time

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from apps.window import Window
from benchmarks.large import make_pdf


def wait_for(predicate):
    deadline = time.monotonic() + 15
    while not predicate():
        assert time.monotonic() < deadline
        QTest.qWait(5)


def test_back_forward_after_eviction_on_large_manual(tmp_path, monkeypatch):
    from apps.view_position import capture

    source = tmp_path / "manual.pdf"
    make_pdf(source, 100_000)

    def digest():
        with source.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").digest()

    before = digest()
    app = QApplication.instance() or QApplication([])
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    win = Window()
    try:
        win.show()
        win.open_file(source)
        wait_for(lambda: win.ready)
        win.toggle_flow()
        wait_for(lambda: win.ready)
        win.zoom_to(200)
        wait_for(lambda: win.ready)
        win.flow.arrange(400, 100)
        start = capture(win)
        assert start
        stops = [i * 9000 for i in range(1, 12)] + [99_999]
        for page in stops:
            win.goto(page)
            wait_for(lambda: win.ready)
            assert win.canvas.data["index"] == page
        assert 0 not in win.flow.pages and all(k[1] != 0 for k in win.cache)
        for forward, pages in ((False, reversed([0, *stops[:-1]])), (True, stops)):
            for page in pages:
                win.revisit(forward=forward)
                wait_for(lambda: win.ready and win.saved_position is None)
                assert win.canvas.data["index"] == page == win.index
                assert len(win.cache) <= 8
                if page == 0:
                    for axis, original in zip(capture(win), start, strict=True):
                        assert abs(axis[0] - original[0]) < 0.002
        assert not errors and not win.state["dirty"]
    finally:
        win.close()
        app.processEvents()
    assert digest() == before


def test_navigation_during_long_search_and_immediate_cancel(tmp_path, monkeypatch):
    source = tmp_path / "pages.pdf"
    make_pdf(source, 10000)
    app = QApplication.instance() or QApplication([])
    warnings = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: warnings.append(box.text()))
    win = Window()
    try:
        win.show()
        win.open_file(source)
        wait_for(lambda: win.ready)
        win.show_find()
        win.search.setText("absent phrase")
        win.find(1)
        assert win.busy
        win.goto(9900)
        wait_for(lambda: win.ready and win.canvas.data["index"] == 9900)
        assert win.busy
        QTest.mouseClick(win.cancel, Qt.MouseButton.LeftButton)
        wait_for(lambda: not win.busy)
        assert "cancel" in win.note.text().lower()
        assert win.index == 9900 and win.page.text() == "9901"
        win.search.setText("ID010000")
        win.find(1)
        wait_for(lambda: win.ready and not win.busy)
        assert win.index == 9999 and win.canvas.hits
        win.goto(0)
        wait_for(lambda: win.ready)
        assert win.canvas.data["index"] == 0
        assert len(win.cache) <= 8 and len(win.model.cache) <= 36
        assert not warnings
    finally:
        win.close()
        app.processEvents()
