"""Drive compression from the Editor menu in a real document worker."""

from PySide6.QtWidgets import QFileDialog, QMessageBox

from apps.command_palette import commands, release
from apps.compress_pdf import _summary
from benchmarks.compact import compare, generate
from tests.test_desktop import click, wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def test_editor_smaller_and_already_packed(shell, tmp_path, monkeypatch):
    src = generate(tmp_path)
    result = tmp_path / "Compressed.pdf"
    original = src.read_bytes()
    (win,) = shell.open_paths(src)
    ready(win)
    menus = []
    [action] = [entry for entry in commands(win, menus) if entry.match("smaller") is not None]
    assert action.reason(win) == "Switch to Editor"
    release(menus)
    click(win.switch)
    menus = []
    [action] = [entry for entry in commands(win, menus) if entry.match("smaller") is not None]
    assert not action.reason(win) and action.group == "Pages"
    before = win.state.copy()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(result), ""))
    action.action.trigger()
    release(menus)
    wait(lambda: not win.busy and result.exists())
    assert win.state == before and not win.state["dirty"]
    report = win.note.accessibleName()
    assert "Compressed copy saved" in report and "%" in report
    assert "MiB" in report and "KiB" in report
    compare(src, result)
    assert src.read_bytes() == original
    (other,) = shell.open_paths(result)
    ready(other)
    if not other.editor:
        click(other.switch)
    target = tmp_path / "Second copy.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(target), ""))
    other.compress_pdf()
    wait(lambda: not other.busy)
    assert "No smaller file" in other.note.toolTip()
    assert not target.exists() and not other.state["dirty"]


def test_keep_pending_edits_and_ignore_stale_picker(shell, source, tmp_path, monkeypatch):
    (win,) = shell.open_paths(source)
    ready(win)
    click(win.switch)
    monkeypatch.setattr(win, "output_path", lambda *_: "")
    win.compress_pdf()
    assert not win.busy

    def stale(*_):
        win.model.epoch += 1
        return str(tmp_path / "Stale.pdf")

    monkeypatch.setattr(win, "output_path", stale)
    win.compress_pdf()
    assert not win.busy and "changed" in win.note.toolTip()
    click(win.rotate)
    wait(lambda: win.ready and not win.busy and win.state["dirty"])
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: messages.append(args[2]))
    win.compress_pdf()
    assert messages and "save a copy" in messages[0]
    assert not win.busy and win.state["dirty"] and not (tmp_path / "Stale.pdf").exists()
    click(win.undo)
    wait(lambda: win.ready and not win.busy and not win.state["dirty"])


def test_status_for_small_savings():
    assert _summary(dict(original=1999, written=1998)).endswith("1 byte")
    assert "100.0%" not in _summary(dict(original=100000, written=15))
    assert "No smaller" in _summary(dict(original=999, written=0))
