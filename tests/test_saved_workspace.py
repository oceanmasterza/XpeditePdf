"""Save and restore reading locations without replacing any open tab."""

import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from apps import saved_workspace as saved
from apps.view_position import capture
from apps.workspace import Workspace
from core.workspace_store import exclusive
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.fixture
def prompts(monkeypatch):
    received = []

    def confirm(*args):
        received.append(args[1:])
        return True

    monkeypatch.setattr(saved, "_confirm", confirm)
    return received


def new_shell(before):
    created = [shell for shell in Workspace._shown if shell not in before]
    assert len(created) == 1
    return created[0]


def slot_files(folder):
    return list((folder / "PDFToRuleThemAll" / "Workspace").glob("*"))


def read_saved():
    with exclusive() as slot:
        return slot.restore()


@pytest.mark.parametrize("flow", [False, True])
def test_explicit_roundtrip_preserves_edit_and_undo(shell, source, tmp_path, prompts, flow):
    before = source.read_bytes()
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.goto(1)
    ready(doc)
    if flow:
        doc.toggle_flow()
        ready(doc)
    doc.zoom_to(250)
    ready(doc)
    QTest.qWait(100)
    doc.paper.horizontalScrollBar().setValue(140)
    if flow:
        doc.flow.arrange(doc.flow.geometry_map.top(doc.index) + 500, 140)
    else:
        doc.paper.verticalScrollBar().setValue(500)
    QTest.qWait(75)
    assert doc.index == 1 and capture(doc)
    assert not slot_files(tmp_path)
    doc.workspace_action("Save")
    assert "Saved 1 view" in doc.note.text() and prompts[-1][-1] == "Save"
    view = read_saved()["windows"][0]["tabs"][0]
    assert view["flow"] is flow and view["index"] == 1 and view["anchor"] == capture(doc)
    # A different instance of this original can have its own live edits.
    doc.switch.click()
    doc.edit("rotate", angle=90)
    ready(doc)
    state = doc.state.copy()
    journal = {p: p.read_bytes() for p in tmp_path.rglob("*.dpapi")}
    assert journal and state["dirty"]
    previous = set(Workspace._shown)
    doc.workspace_action("Restore")
    reopened = new_shell(previous).current()
    ready(reopened)
    QTest.qWait(80)
    assert reopened.index == 1 and reopened.zoom == 250 / 75 and (reopened.flow is not None) == flow
    assert not reopened.editor and reopened.path == source and not reopened.state["dirty"]
    for (v, _), (old, _) in zip(capture(reopened), view["anchor"], strict=True):
        assert abs(v - old) < 0.01
    assert doc.state == state
    reopened.workspace_action("Forget")
    assert not slot_files(tmp_path)
    assert {p: p.read_bytes() for p in tmp_path.rglob("*.dpapi")} == journal
    doc.edit("undo")
    ready(doc)
    assert not doc.state["dirty"] and source.read_bytes() == before and reopened.ready


def test_lazy_duplicate_tabs_and_changed_files(shell, tmp_path, source, prompts):
    other = tmp_path / "Second.pdf"
    other.write_bytes(source.read_bytes())
    left, right, third = shell.open_paths([source, other, source])
    ready(left)
    for index, win in enumerate([left, right, third]):
        shell.tabs.setCurrentWidget(win)
        ready(win)
        win.goto(index)
        ready(win)
    shell.tabs.tabBar().moveTab(0, 1)
    assert shell.current() is third
    third.workspace_action("Save")
    group = read_saved()["windows"][0]
    assert group["tab"] == 2
    assert [tab["index"] for tab in group["tabs"]] == [1, 0, 2]
    shell.close_tab(0)
    previous = set(Workspace._shown)
    third.workspace_action("Restore")
    opened = new_shell(previous)
    a, b, c = opened.documents()
    ready(c)
    assert c is opened.current() and c.index == 2
    assert a.bridge.worker is b.bridge.worker is None
    other.write_bytes(b"Substituted")
    opened.tabs.setCurrentWidget(a)
    wait(lambda: not a.busy)
    assert not a.path and not a.ready and "Skipped" in a.note.text()
    assert other.read_bytes() == b"Substituted"
    opened.tabs.setCurrentWidget(b)
    ready(b)
    assert b.path == c.path == source and b.index == 0
    assert b.bridge.proc.pid != c.bridge.proc.pid
    assert left.ready and third.index == 2


def test_decline_does_not_probe_saved_paths(shell, source, monkeypatch, prompts, tmp_path):
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.workspace_action("Save")
    (record,) = slot_files(tmp_path)
    previous = record.read_bytes()
    monkeypatch.setattr(saved, "_confirm", lambda *_: False)
    doc.workspace_action("Save")
    monkeypatch.setattr(
        saved, "_available", lambda *_: pytest.fail("Filesystem check before consent")
    )
    before = set(Workspace._shown)
    doc.workspace_action("Restore")
    doc.workspace_action("Forget")
    assert set(Workspace._shown) == before and record.read_bytes() == previous


def test_no_partial_replace_if_selection_changes(shell, source, monkeypatch, prompts):
    first, second = shell.open_paths([source, source])
    ready(first)
    first.workspace_action("Save")
    assert "Skipped 1" in prompts[-1][2]
    old = read_saved()
    assert len(old["windows"][0]["tabs"]) == 1 and second.bridge.worker is None
    first.goto(1)
    ready(first)

    def intervene(*_):
        first.goto(2)
        return True

    monkeypatch.setattr(saved, "_confirm", intervene)
    first.workspace_action("Save")
    assert old == read_saved()
    ready(first)
    first.switch.click()
    first.edit("duplicate")
    ready(first)
    first.save(str(source.with_name("Other copy.pdf")))
    ready(first)
    assert not first.state["dirty"]
    first.workspace_action("Save")
    assert "unedited" in first.note.text() and old == read_saved()


def test_open_menu_and_press_escape_without_writing(shell, source, tmp_path, monkeypatch):
    (doc,) = shell.open_paths(source)
    ready(doc)
    from PySide6.QtWidgets import QDialog

    original = QDialog.exec
    seen = []

    def confirm(box):
        seen.append(box.windowTitle())
        if folder := os.environ.get("PDF_TEST_WORKSPACE"):
            QTimer.singleShot(40, box, lambda: box.grab().save(str(Path(folder) / "save.png")))
        QTimer.singleShot(85, box, lambda: QTest.keyClick(box, Qt.Key.Key_Escape))
        return original(box)

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    doc.documents_menu.click()
    wait(lambda: isinstance(QApplication.activePopupWidget(), QMenu))
    menu = QApplication.activePopupWidget()
    actions = {action.text(): action for action in menu.actions()}
    assert {"Save workspace…", "Restore workspace…", "Forget workspace…"} <= set(actions)
    assert not (tmp_path / "PDFToRuleThemAll" / "Workspace").exists()
    if folder := os.getenv("PDF_TEST_WORKSPACE"):
        menu.grab().save(str(Path(folder) / "menu.png"))
    actions["Save workspace…"].trigger()
    wait(lambda: bool(seen))
    assert seen == ["Save workspace"] and not slot_files(tmp_path)
    assert doc.ready


def test_restore_missing_active_file_and_window_order(shell, source, tmp_path, prompts):
    other = tmp_path / "Extras.pdf"
    other.write_bytes(source.read_bytes())
    left, right = shell.open_paths([source, other])
    ready(left)
    sibling = shell.new_window()
    (separate,) = sibling.open_paths(source)
    ready(separate)
    separate.goto(2)
    ready(separate)
    shell.tabs.setCurrentWidget(right)
    ready(right)
    right.workspace_action("Save")
    assert read_saved()["window"] == 0
    assert shell.close_tab(1)
    other.rename(tmp_path / "Moved.pdf")
    original = set(Workspace._shown)
    left.workspace_action("Restore")
    added = [w for w in Workspace._shown if w not in original]
    assert len(added) == 2 and all(w.tabs.count() == 1 for w in added)
    first, second = [w.current() for w in added]
    ready(first, second)
    assert first.index == 0 and second.index == 2 and "Skipped 1" in left.note.text()


def test_user_open_in_window_awaiting_restored_tab(shell, source, tmp_path, prompts):
    delayed = tmp_path / "Delayed.pdf"
    choice = tmp_path / "Chosen.pdf"
    for path in (delayed, choice):
        path.write_bytes(source.read_bytes())
    (active,) = shell.open_paths(source)
    ready(active)
    sibling = shell.new_window()
    (other,) = sibling.open_paths(delayed)
    ready(other)
    active.workspace_action("Save")
    previous = set(Workspace._shown)
    active.workspace_action("Restore")
    first, second = [w for w in Workspace._shown if w not in previous]
    awaiting = second.current()
    assert awaiting in second._saved_views
    (selected,) = second.open_paths(choice)
    assert selected is not awaiting and second.current() is selected
    ready(selected, first.current())
    assert selected.path == choice
    assert awaiting.bridge.worker is None and awaiting in second._pending
    second.tabs.setCurrentWidget(awaiting)
    ready(awaiting)
    assert awaiting.path == delayed and selected.path == choice
    assert not second._saved_views
