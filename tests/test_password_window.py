"""Exercise real prompted opens with locally generated fixtures and in-memory input."""

import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from apps import password
from apps.bridge import Bridge
from apps.password import PasswordDialog
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_password_worker import specimen
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def answer(monkeypatch, callback):
    """Supply input only to our dialog. Don't retain the response or print any input."""
    start = PasswordDialog.exec
    seen = []

    def run(dialog):
        seen.append(dialog.parent())
        QTimer.singleShot(0, dialog, lambda: callback(dialog))
        QTimer.singleShot(2500, dialog, dialog.reject)
        return start(dialog)

    monkeypatch.setattr(PasswordDialog, "exec", run)
    return seen


@pytest.mark.parametrize("role", ["user", "owner"])
def test_read_search_turn_present_and_cancel(shell, tmp_path, role, monkeypatch):
    path, value, _ = specimen(tmp_path, role)
    before = path.read_bytes()
    doc = shell.current()
    if role == "owner":
        doc.toggle_editor()
        doc.toggle_theme()

    def enter(dialog):
        if folder := os.getenv("PDF_TEST_PASSWORD_VIEW"):
            # Only the empty prompt is captured.
            dialog.grab().save(str(Path(folder) / f"open-{role}.png"))
        dialog.field.setText(value)
        QTest.keyClick(dialog.field, Qt.Key.Key_Return)

    asked = answer(monkeypatch, enter)
    shell.open_paths(path)
    ready(doc)
    assert asked == [doc] and doc.password_path is None
    assert doc.state["reason"] and doc.path == path
    assert not doc.state["can_copy"] and not doc.state["can_print"]
    assert doc.canvas.data["words"] == []
    assert not doc.edit_tools.isVisible()
    assert not doc.edit_tools.isEnabled() and not doc.form_fields.isVisible()
    assert not doc.narrate.isVisible()
    assert not any(
        button.isEnabled()
        for button in (
            doc.switch,
            doc.save_button,
            doc.print_button,
            doc.translate,
            doc.comments,
            doc.highlight,
        )
    )
    doc.show_find()
    doc.search.setText("Ledger")
    doc.find(1)
    wait(lambda: doc.ready and not doc.busy and bool(doc.canvas.hits))
    assert not doc.select_result.isEnabled()
    doc.select_match()
    assert not doc.canvas.selected
    doc.turn(1)
    ready(doc)
    assert doc.index == 1 and not doc.canvas.data["words"]
    doc.show_slides()
    wait(lambda: doc.presentation is not None and doc.presentation.image is not None)
    doc.presentation.reject()
    assert doc.index == 1 and doc.state["reason"]
    monkeypatch.setattr(password, "ask", lambda *_: None)
    second = shell.second_view()
    wait(lambda: not second.current().busy and "cancelled" in second.current().note.text())
    assert second.current().path is None and second.current().password_path is None
    assert second.close()
    assert shell.close()
    assert path.read_bytes() == before
    assert not list(tmp_path.rglob("*.dpapi"))
    with path.open("r+b"):
        pass


@pytest.mark.parametrize("accept", [False, True])
def test_replace_during_uncached_jump(shell, tmp_path, source, monkeypatch, accept):
    path, value, _ = specimen(tmp_path)
    prior = source.read_bytes()
    (doc,) = shell.open_paths(source)
    ready(doc)
    monkeypatch.setattr(password, "ask", lambda *_: value if accept else None)
    doc.goto(2)
    assert not doc.ready
    doc.open_file(path)
    ready(doc)
    assert doc.path == (path if accept else source)
    assert doc.index == doc.canvas.data["index"] == (0 if accept else 2)
    assert bool(doc.canvas.data["words"]) is not accept
    assert doc.password_path is None and not doc.bridge.dead
    assert source.read_bytes() == prior


def test_cancel_preserves_dirty_page(shell, tmp_path, source, monkeypatch):
    path, _, _ = specimen(tmp_path)
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.edit("rotate", angle=90)
    ready(doc)
    assert doc.state["dirty"] and doc.canvas.data["rotation"] == 90
    checkpoint = next(tmp_path.rglob("*.dpapi"))
    before = checkpoint.read_bytes()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    asked = answer(monkeypatch, lambda dialog: QTest.keyClick(dialog.field, Qt.Key.Key_Escape))
    doc.open_file(path)
    wait(lambda: bool(asked) and doc.ready and not doc.busy)
    assert doc.password_path is None and doc.path == source and doc.state["dirty"]
    assert doc.canvas.data["rotation"] == 90 and checkpoint.read_bytes() == before
    doc.edit("undo")
    ready(doc)
    assert not doc.state["dirty"] and not checkpoint.exists()


@pytest.mark.parametrize("finish", ["switch", "close", "replace", "cancel", "fatal"])
def test_delayed_prompt_never_submits_to_a_different_tab(shell, monkeypatch, tmp_path, finish):
    first, other = shell.current(), shell._add(False)
    opening = []
    replies = []
    monkeypatch.setattr(Bridge, "submit", lambda self, action, cb, **kw: opening.append(cb))
    monkeypatch.setattr(Bridge, "authenticate", lambda *args: replies.append(True))
    path = tmp_path / "contract.pdf"
    shell.open_paths(path)
    shell.tabs.setCurrentWidget(other)
    opening.pop()(dict(password_required=True, challenge=1, retry=False))
    assert first in shell._dialogs and first.password_path == path
    assert first.path is None and not first.busy
    assert shell.tabs.tabText(shell.tabs.indexOf(first)).endswith(path.name)

    def end(dialog):
        if finish == "switch":
            shell.tabs.setCurrentWidget(other)
        elif finish == "fatal":
            first.bridge.dead = True
            first.bridge.fatal.emit("Operation cancelled")
        else:
            dialog.reject()

    seen = answer(monkeypatch, end)
    if finish == "close":
        assert shell.close_tab(shell.tabs.indexOf(first))
    else:
        if finish == "replace":
            first.open_file(tmp_path / "new.pdf")
            assert len(opening) == 1
            first.busy = False
        shell.tabs.setCurrentWidget(first)
        wait(lambda: first not in shell._dialogs)
        assert first.password_path is None
    QTest.qWait(25)
    assert seen == ([] if finish in ("close", "replace") else [first])
    assert not replies
