import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest

from apps.page_resize import PAPER, Resize
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("apply", [True, False])
def test_resize_worker(shell, source, tmp_path, monkeypatch, apply):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    before = source.read_bytes()
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.switch.click()
    wait(lambda: doc.canvas.data and doc.canvas.data.get("image") is not None)
    size = doc.canvas.data["size"]
    seen = []
    original = Resize.exec

    def review(dialog):
        def choose():
            seen.append(dialog.go.isEnabled())
            dialog.preset.setCurrentText("A4")
            seen.append(dialog.view.paper)
            for unit in [1, 2, 0]:
                dialog.units.setCurrentIndex(unit)
                seen.append(dialog.view.paper)
            dialog.swap()
            seen.append(dialog.view.paper)
            dialog.horizontal.setText("2e4")
            seen.append(dialog.go.isEnabled())
            dialog.units.setCurrentIndex(2)
            dialog.horizontal.setText("10,5")
            dialog.vertical.setText("7")
            seen.append(dialog.view.paper)
            QTest.qWait(55)
            if folder := os.getenv("ASTRA_RESIZE_CAPTURE"):
                dialog.grab().save(str(Path(folder) / "resize.png"))
            if apply and dialog.go.isEnabled():
                QTest.keyClick(dialog.vertical, Qt.Key.Key_Return)
            else:
                dialog.reject()

        QTimer.singleShot(20, dialog, choose)
        return original(dialog)

    monkeypatch.setattr(Resize, "exec", review)
    doc.resize_page()
    ready(doc)
    assert seen == [False, *([PAPER["A4"]] * 4), PAPER["A4"][::-1], False, (75600, 50400)]
    assert doc.state["dirty"] == apply
    if apply:
        wait(lambda: doc.canvas.data and doc.canvas.data["size"] == [756, 504])
        doc.edit("undo")
        ready(doc)
        wait(lambda: doc.canvas.data and doc.canvas.data["size"] == size)
    assert source.read_bytes() == before
