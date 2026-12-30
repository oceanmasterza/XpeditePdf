import os
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog

from apps.insert_choice import InsertChoice
from tests.test_append import additional
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("apply", [True, False])
def test_real_insert(shell, source, tmp_path, monkeypatch, apply):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    extra = tmp_path / "Survey notes.pdf"
    additional(extra, "markup")
    originals = source.read_bytes(), extra.read_bytes()
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.switch.click()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(extra), ""))
    original = InsertChoice.exec
    seen = []

    def review(dialog):
        def choose():
            seen.append(dialog.selection)
            dialog.first.setText("2")
            dialog.last.setText("1")
            seen.append(dialog.go.isEnabled())
            dialog.last.setText("2")
            dialog.position.setText("4")
            seen.append(dialog.go.isEnabled())
            for mode in (2, 3, 1, 0):
                dialog.position.setText("2")
                dialog.side.setCurrentIndex(mode)
                seen.append(dialog.selection["at"])
            if folder := os.getenv("ASTRA_INSERT_CAPTURE"):
                dialog.grab().save(str(Path(folder) / "insert.png"))
            if apply:
                dialog.go.click()
            else:
                dialog.reject()

        QTimer.singleShot(0, dialog, choose)
        return original(dialog)

    monkeypatch.setattr(InsertChoice, "exec", review)
    doc.insert_pages()
    wait(lambda: seen and not doc.busy)
    ready(doc)
    assert seen == [dict(first=0, last=2, at=1, base_count=3), False, False, 0, 3, 1, 2]
    assert doc.state["dirty"] == apply
    assert doc.state["count"] == 3 + apply
    if apply:
        assert doc.index == 2
        doc.edit("undo")
        ready(doc)
        assert doc.state["count"] == 3
        doc.edit("redo")
        ready(doc)
        assert doc.state["count"] == 4
    assert (source.read_bytes(), extra.read_bytes()) == originals


def test_keyboard_interval(app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    host.state = {"count": 12}
    host.index = 4
    dialog = InsertChoice(host, Path("Survey notes.pdf"), 8)
    try:
        dialog.show()
        assert QTest.qWaitForWindowExposed(dialog)
        QTest.keyClicks(dialog.first, "9")
        QTest.keyClick(dialog.first, Qt.Key.Key_Return)
        assert dialog.isVisible() and not dialog.go.isEnabled()
        dialog.first.selectAll()
        QTest.keyClicks(dialog.first, "3")
        QTest.keyClick(dialog.side, Qt.Key.Key_Down)
        assert dialog.selection == dict(first=2, last=8, at=4, base_count=12)
        QTest.keyClick(dialog.position, Qt.Key.Key_Return)
        assert dialog.result() == dialog.DialogCode.Accepted
    finally:
        dialog.close()
        host.close()
        host.deleteLater()


@pytest.mark.parametrize("stage", ["picker", "inspection", "preview", "invalid"])
def test_stale_or_invalid_review(shell, source, tmp_path, monkeypatch, stage):
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.switch.click()
    calls = []

    def picker(*args):
        calls.append("picker")
        if stage == "picker":
            doc.index += 1
        return str(tmp_path / "extra.pdf"), ""

    def inspect(action, callback, title, **kwargs):
        calls.append(action)
        if stage == "inspection":
            doc.state["revision"] += 1
        callback(dict(source_count=2, stamp=[0, 1, 2, True if stage == "invalid" else 3]))

    def accept(dialog):
        calls.append("preview")
        doc.index += 1
        return dialog.DialogCode.Accepted

    monkeypatch.setattr(QFileDialog, "getOpenFileName", picker)
    monkeypatch.setattr(doc, "job", inspect)
    monkeypatch.setattr(InsertChoice, "exec", accept)
    monkeypatch.setattr(doc, "edit", lambda *args, **kwargs: calls.append("edit"))
    doc.insert_pages()
    assert calls == ["picker"] + ([] if stage == "picker" else ["insert_info"]) + (
        ["preview"] if stage == "preview" else []
    )
    assert not doc.state["dirty"]
