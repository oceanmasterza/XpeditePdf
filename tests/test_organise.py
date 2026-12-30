import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest

from apps.organise import Organise
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("mode", ["move", "copy", "cancel"])
def test_selection_and_drag(shell, source, tmp_path, monkeypatch, mode):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.switch.click()
    seen = []
    original = Organise.exec

    def review(dialog):
        view = dialog.pages

        def choose():
            def center(index):
                return view.visualRect(view.model().index(index, 0)).center()

            left = Qt.MouseButton.LeftButton
            target = view.viewport()
            seen.append(dialog.go.isEnabled())
            QTest.mouseClick(target, left, Qt.KeyboardModifier.ControlModifier, center(2))
            seen.append(dialog.indices)
            if mode == "copy":
                dialog.mode.setCurrentIndex(1)
                dialog.position.setText("0")
                seen.append(dialog.go.isEnabled())
                dialog.side.setCurrentIndex(3)
            else:
                point = center(2)
                point.setY(point.y() + 10)
                QTest.mousePress(target, left, pos=center(0))
                QTest.mouseMove(target, point)
                QTest.mouseRelease(target, left, pos=point)
            seen.append(dialog.options)
            QTest.qWait(60)
            if folder := os.getenv("ASTRA_ORGANISE_CAPTURE"):
                dialog.grab().save(str(Path(folder) / (mode + ".png")))
            if mode == "cancel" or not dialog.go.isEnabled():
                dialog.reject()
            else:
                QTest.keyClick(dialog.go, Qt.Key.Key_Return)

        QTimer.singleShot(250, dialog, choose)
        return original(dialog)

    monkeypatch.setattr(Organise, "exec", review)
    doc.organise_pages()
    ready(doc)
    assert seen[:2] == [False, [0, 2]]
    assert seen[-1] == dict(
        base_count=3, selected=[0, 2], at=3 if mode == "copy" else 1, copy=mode == "copy"
    )
    if mode == "copy":
        assert not seen[2]
    if mode == "cancel":
        assert not doc.state["dirty"] and doc.index == 0
        return
    assert doc.index == seen[-1]["at"] and doc.state["dirty"]
    assert doc.state["count"] == (5 if mode == "copy" else 3)
    doc.edit("undo")
    ready(doc)
    assert not doc.state["dirty"] and doc.state["count"] == 3
    doc.edit("redo")
    wait(lambda: not doc.busy)
    ready(doc)
    assert doc.state["dirty"]


def test_preview_order():
    from apps.organise import preview

    for count in range(1, 8):
        for mask in range(1, 1 << count):
            selected = [i for i in range(count) if (mask >> i) & 1]
            for copy in (False, True):
                rest = [i for i in range(count) if copy or i not in selected]
                for at in range(len(rest) + 1):
                    if len(rest) + len(selected) > 9:
                        continue
                    expected = rest[:at] + selected + rest[at:]
                    assert preview(selected, copy, count, at) == " \u2192 ".join(
                        str(i + 1) for i in expected
                    )
    assert (
        preview([0, 50000, 99999], False, 100000, 99997)
        == "\u2026 \u2192 99998 \u2192 99999 \u2192 1 \u2192 50001 \u2192 100000"
    )


def test_keyboard_selection(shell, source):
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.switch.click()
    dialog = Organise(doc)
    try:
        dialog.show()
        assert QTest.qWaitForWindowExposed(dialog)
        view = dialog.pages
        QTest.keyClick(view, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
        assert dialog.indices == [0, 1]
        QTest.keyClick(dialog.side, Qt.Key.Key_End)
        assert dialog.options["at"] == 1
        assert dialog.preview.text().endswith("3 \u2192 1 \u2192 2")
        QTest.keyClick(view, Qt.Key.Key_Escape)
        assert not dialog.isVisible() and not doc.state["dirty"]
    finally:
        dialog.close()
        dialog.deleteLater()


def test_long_organiser_only_requests_visible_rows(app):
    from PySide6.QtWidgets import QWidget

    from apps.theme import style
    from apps.view import Thumbnails

    class Capture:
        def __init__(self):
            self.rows = set()

        def submit(self, action, done, *, index, zoom):
            assert action == "thumb"
            self.rows.add(index)

    owner = QWidget()
    style(owner, True)
    owner.index = 99999
    owner.state = {"count": 100000}
    bridge = Capture()
    owner.model = Thumbnails(bridge)
    owner.model.refresh(100000)
    dialog = Organise(owner)
    try:
        dialog.show()
        assert QTest.qWaitForWindowExposed(dialog)
        dialog.position.setText("5")
        QTest.qWait(75)
        assert dialog.indices == [99999] and dialog.options["at"] == 4
        assert 99999 in bridge.rows and len(bridge.rows) < 20
        assert (
            dialog.pages.viewport()
            .rect()
            .intersects(dialog.pages.visualRect(dialog.pages.currentIndex()))
        )
        if folder := os.getenv("ASTRA_ORGANISE_CAPTURE"):
            dialog.grab().save(str(Path(folder) / "dark.png"))
    finally:
        dialog.close()
        owner.deleteLater()


def test_move_resized_page(shell, tmp_path, monkeypatch):
    from tests.frozen_management import generate

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path, _ = generate(tmp_path)
    (doc,) = shell.open_paths(path)
    ready(doc)
    doc.switch.click()
    doc.edit("resize_page", width=43400, height=35800)
    ready(doc)
    revision = doc.state["revision"]
    original = Organise.exec

    def review(dialog):
        def choose():
            dialog.position.setText("3")
            dialog.go.click()

        QTimer.singleShot(100, dialog, choose)
        return original(dialog)

    monkeypatch.setattr(Organise, "exec", review)
    doc.organise_pages()
    ready(doc)
    assert doc.state["revision"] > revision and doc.index == 1
    wait(lambda: doc.canvas.data and doc.canvas.data["index"] == 1)
    assert tuple(doc.canvas.data["size"]) == (434, 358)
