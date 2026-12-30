"""Exercise the Reader command, PDF worker, offline subprocess and dialog."""

import time

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    QPushButton,
)

from apps.review_translation import TranslationReview
from apps.window import Window
from core.translation import available


@pytest.mark.skipif(not available(), reason="Install the optional en-es pack")
def test_offline_translation_command(monkeypatch, source, tmp_path):
    app = QApplication.instance() or QApplication([])
    original = source.read_bytes()
    window = Window()
    destination = tmp_path / "bilingual.html"
    errors, results = [], []
    window.bridge.failed.connect(errors.append)

    def wait_for(condition):
        deadline = time.monotonic() + 30
        while not condition():
            assert not errors, errors
            assert time.monotonic() < deadline, "Timed out during Reader translation"
            QTest.qWait(15)

    def inspect_modal():
        dialog = app.activeModalWidget()
        if isinstance(dialog, QMessageBox):
            errors.append(dialog.text())
            dialog.reject()
        elif isinstance(dialog, TranslationReview):
            results.append([dialog.source, dialog.translation])
            dialog.reject()

    timer = QTimer()
    timer.timeout.connect(inspect_modal)
    timer.start(20)
    selections = iter((0, 0, 0, 1, 0, 1))
    bounds = iter((2, 3, 1, 3))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][next(selections)], True))
    monkeypatch.setattr(QInputDialog, "getInt", lambda *_: (next(bounds), True))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(destination), "HTML"))
    try:
        window.show()
        window.open_file(source)
        wait_for(lambda: window.ready)
        button = next(b for b in window.findChildren(QPushButton) if b.text() == "Translate")
        assert button.isEnabled() and button.isVisible()

        def centre(token):
            x, y, r, b, *_ = next(w for w in window.canvas.data["words"] if w[4] == token)
            return QPoint(int((x + r) * window.zoom / 2), int((y + b) * window.zoom / 2))

        left = Qt.MouseButton.LeftButton
        QTest.mousePress(window.canvas, left, pos=centre("The"))
        QTest.mouseRelease(window.canvas, left, pos=centre("today."))
        assert window.canvas.text() == "The library is open today."
        QTest.mouseClick(button, left)
        wait_for(lambda: len(results) == 1)
        assert len(results[0]) == 2 and results[0][0] == window.canvas.text()
        assert "biblioteca" in results[0][1].casefold()

        QTest.mouseClick(button, left)
        wait_for(lambda: not window.busy and destination.is_file())
        html = destination.read_text(encoding="utf-8")
        assert "Page 1</h2>" not in html and "Page 2</h2>" in html
        assert html.count("<section>") == html.casefold().count("biblioteca") == 2

        destination = tmp_path / "cancelled.html"
        QTest.mouseClick(button, left)
        assert window.busy and window.cancel.isVisible()
        QTest.mouseClick(window.cancel, left)
        wait_for(lambda: not window.busy)
        assert not destination.exists()
        assert not list(tmp_path.glob(".pdf-work-*"))
        assert not window.state["dirty"] and source.read_bytes() == original
        assert all("cancel" in msg.lower() for msg in errors)
    finally:
        timer.stop()
        window.bridge.stop()
        window.hide()
        window.deleteLater()
