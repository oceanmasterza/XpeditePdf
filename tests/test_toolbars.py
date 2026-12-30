"""Toolbar preferences never grant access to restricted commands."""

import json
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps import toolbars
from apps.window import Window
from tests.test_command_palette import execute, open_from, query
from tests.test_command_palette import host as host
from tests.test_desktop import wait
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def capture(widget, name):
    if folder := os.environ.get("ASTRA_TOOLBAR_CAPTURE"):
        QTest.qWait(30)
        assert widget.grab().save(str(Path(folder) / (name + ".png")))


def order(win, group):
    bar = getattr(win, group).layout()
    keys = {getattr(win, k): k for k in toolbars.GROUPS[group]}
    return [keys[item] for i in range(bar.count()) if (item := bar.itemAt(i).widget()) in keys]


def test_keyboard_reorder_hide_and_reset(host, tmp_path, app):
    shell, win, _ = host
    original = win.bridge, win.path, win.zoom, win.index, win.state.copy()
    other = shell._add(True)
    d = open_from(win.canvas)
    assert query(d, "customize").name.startswith("Customise toolbars")
    execute(d)
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, toolbars.Customise)
    box = dialog.lists["tools"]
    capture(dialog, "light")
    box.setCurrentRow(2)
    QTest.keyClick(box, Qt.Key.Key_Space)
    QTest.keyClick(box, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
    assert dialog.selected() == 1 and not dialog.settings()["tools"][1][1]
    dialog.tabs.setCurrentIndex(1)
    other_box = dialog.lists["edit_tools"]
    other_box.setCurrentRow(7)
    dialog.up.click()
    assert dialog.settings()["edit_tools"][6] == ["export_button", True]
    other_box.setCurrentRow(0)
    QTest.keyClick(other_box, Qt.Key.Key_Space)
    dialog.apply.click()
    QTest.qWait(30)
    data = toolbars.load()
    assert data != toolbars.defaults() and data == win.toolbar_layout == other.toolbar_layout
    assert not win.find_button.isVisible() and other.find_button.isHidden()
    assert win.rotate.isHidden()
    for group in toolbars.GROUPS:
        assert order(win, group) == [key for key, _ in data[group]]
    assert (win.bridge, win.path, win.zoom, win.index, win.state) == original
    assert b"Dispatch" not in toolbars.location().read_bytes()
    assert toolbars.location().is_relative_to(tmp_path)
    fresh = Window(editor=True)
    try:
        assert fresh.toolbar_layout == data and fresh.rotate.isHidden()
        win.toggle_theme()
        win.switch.click()
        assert win.editor and not win.rotate.isVisible()
        capture(shell, "editor")
        dialog = win.customise_toolbars()
        dialog.tabs.setCurrentIndex(1)
        capture(dialog, "dark")
        dialog.reset.click()
        dialog.cancel.click()
        assert toolbars.load() == data
        dialog = win.customise_toolbars()
        dialog.reset.click()
        dialog.apply.click()
        app.processEvents()
        assert win.find_button.isVisible() and win.rotate.isVisible()
        assert (
            toolbars.load() == toolbars.defaults() == other.toolbar_layout == fresh.toolbar_layout
        )
        for group in toolbars.GROUPS:
            assert order(win, group) == list(toolbars.GROUPS[group])
    finally:
        fresh.close()
        fresh.deleteLater()


def test_palette_uses_hidden_controls_but_respects_mode_and_permissions(host):
    _, win, _ = host
    data = toolbars.defaults()
    for rows in data.values():
        for pair in rows:
            if pair[0] in ("find_button", "translate", "rotate", "pages_button"):
                pair[1] = False
    toolbars.arrange(win, data)
    d = open_from(win.canvas)
    assert query(d, "rotate").reason(win) == "Switch to Editor"
    assert query(d, "find text").button is win.find_button
    execute(d)
    assert win.search_row.isVisible() and win.search.hasFocus()
    win.switch.click()
    d = open_from(win.canvas)
    assert not query(d, "rotate").reason(win)
    assert not query(d, "duplicate page").reason(win)
    d.reject()
    QTest.qWait(30)
    win.state.update(reason="Read only", can_copy=False)
    win.mode()
    d = open_from(win.canvas)
    assert query(d, "rotate").reason(win) == "Read-only PDF"
    assert query(d, "translate").reason(win) == "Copying restricted"
    execute(d)
    assert d.isVisible()
    d.reject()


def test_empty_group_and_write_failure_keep_previous_layout(host, monkeypatch):
    _, win, _ = host
    dialog = win.customise_toolbars()
    box = dialog.lists["tools"]
    for i in range(box.count()):
        box.item(i).setCheckState(Qt.CheckState.Unchecked)
    assert not dialog.apply.isEnabled()
    dialog.accept()
    assert dialog.isVisible() and not toolbars.location().exists()
    box.item(0).setCheckState(Qt.CheckState.Checked)
    assert dialog.apply.isEnabled()

    def fail(data):
        raise OSError

    monkeypatch.setattr(toolbars, "save", fail)
    dialog.apply.click()
    assert dialog.isVisible() and "Could not save" in dialog.status.text()
    assert win.toolbar_layout == toolbars.defaults()
    dialog.reject()


@pytest.mark.parametrize(
    "issue", ["missing", "unknown", "duplicate", "not_bool", "oversize", "invalid"]
)
def test_invalid_settings_are_ignored_without_overwriting(tmp_path, monkeypatch, issue):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    data = toolbars.defaults()
    rows = data["tools"]
    if issue == "missing":
        rows.pop()
    elif issue == "unknown":
        rows[0][0] = "close"
    elif issue == "duplicate":
        rows[0] = rows[1]
    elif issue == "not_bool":
        rows[0][1] = 1
    raw = json.dumps(data).encode()
    if issue == "oversize":
        raw += b" " * 4097
    elif issue == "invalid":
        raw = b"["
    path = toolbars.location()
    path.parent.mkdir()
    path.write_bytes(raw)
    assert toolbars.load() == toolbars.defaults() and path.read_bytes() == raw


def test_real_tabs_keep_undo_and_shared_shortcuts(shell, source, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    before = source.read_bytes()
    a, b = shell.open_paths([source, source])
    ready(a)
    a.switch.click()
    a.rotate.click()
    ready(a)
    assert a.state["dirty"] and a.undo.isEnabled()
    revision = a.state["revision"]
    draft = a.customise_toolbars()
    wait(draft.isActiveWindow)
    box = draft.lists["tools"]
    box.setCurrentRow(3)
    QTest.keyClick(box, Qt.Key.Key_Space)
    box.setCurrentRow(5)
    for _ in range(3):
        draft.up.click()
    draft.apply.click()
    wait(shell.isActiveWindow)
    assert a.undo.isHidden() and b.undo.isHidden()
    assert a.state["revision"] == revision and a.state["dirty"]
    a.translate.setFocus()
    assert a.translate.hasFocus()
    QTest.keyClick(a.translate, Qt.Key.Key_Tab)
    assert a.find_button.hasFocus()
    a.canvas.setFocus()
    QTest.keyClick(a.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    wait(lambda: not a.state["dirty"] and not a.busy)
    assert a.state["redo"]
    shell.tabs.setCurrentWidget(b)
    ready(b)
    assert not b.editor and not b.state["dirty"] and not b.state["redo"]
    assert source.read_bytes() == before


def test_default_reader_does_not_load_toolbar_json(tmp_path, monkeypatch):
    import subprocess
    import sys

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    script = """
import builtins
from apps.workspace import Workspace, QApplication
app = QApplication([])
original = builtins.__import__
def watch(name, globals=None, *args, **kwargs):
    if name == 'json' and globals and globals.get('__name__') == 'apps.toolbars':
        raise AssertionError('Empty profile should use toolbar defaults directly')
    return original(name, globals, *args, **kwargs)
builtins.__import__ = watch
win = Workspace(False)
win.close()
"""
    subprocess.run(
        [sys.executable, "-B", "-W", "error", "-c", script],
        check=True,
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def test_new_process_reads_saved_layout(tmp_path, monkeypatch):
    import subprocess
    import sys

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    data = toolbars.defaults()
    data["edit_tools"].reverse()
    data["tools"][0][1] = False
    toolbars.save(data)
    script = """
from PySide6.QtWidgets import QApplication
from apps.window import Window
app=QApplication([])
win=Window(editor=True)
assert win.highlight.isHidden()
assert win.edit_tools.layout().itemAt(0).widget() is win.export_button
win.close()
"""
    subprocess.run(
        [sys.executable, "-B", "-W", "error", "-c", script],
        check=True,
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
