"""In-process help stays independent of PDF content and the document worker."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps import offline_help
from tests.test_desktop import wait
from tests.test_workspace import key, ready
from tests.test_workspace import shell as shell


def guide():
    wait(lambda: isinstance(QApplication.activeModalWidget(), offline_help.Guide))
    return QApplication.activeModalWidget()


def test_welcome_f1_search_topics_and_close(shell):
    doc = shell.current()
    key(doc, Qt.Key.Key_F1, Qt.KeyboardModifier.NoModifier)
    dialog = guide()
    assert doc.bridge.worker is None and dialog.query.hasFocus()
    assert dialog.topics.count() == 8
    assert "Ctrl+W" in dialog.body.toPlainText()
    dialog.query.setText("recovery")
    QTest.keyClick(dialog.query, Qt.Key.Key_Return)
    assert dialog.body.textCursor().selectedText().lower() == "recovery"
    first = dialog.body.textCursor().position()
    QTest.keyClick(dialog.query, Qt.Key.Key_Return)
    assert first != dialog.body.textCursor().position()
    dialog.query.setText("absent phrase 9841")
    QTest.keyClick(dialog.query, Qt.Key.Key_Return)
    assert "No match" in dialog.status.text()
    dialog.topics.activated.emit(7)
    assert dialog.body.textCursor().block().text() == "Keyboard shortcuts"
    key(dialog.body, Qt.Key.Key_F)
    assert dialog.query.hasFocus() and dialog.query.hasSelectedText()
    QTest.keyClick(dialog.query, Qt.Key.Key_Escape)
    wait(lambda: not QApplication.activeModalWidget())
    assert doc.bridge.worker is None


def test_editor_menu_preserves_unsaved_edit(shell, source):
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.switch.click()
    doc.rotate.click()
    wait(lambda: doc.ready and doc.state["dirty"])
    before = (doc.bridge.worker, doc.index, doc.zoom, doc.model.epoch)
    menu = doc.build_documents_menu()
    next(a for a in menu.actions() if a.text() == "Offline help…\tF1").trigger()
    dialog = guide()
    assert "Ctrl+Shift+K" in dialog.body.toPlainText()
    dialog.reject()
    assert doc.state["dirty"] and before == (
        doc.bridge.worker,
        doc.index,
        doc.zoom,
        doc.model.epoch,
    )


@pytest.mark.parametrize("data", [None, b"", b"\xff", b"x" * 524289, b"<![BROKEN[...]]>"])
def test_broken_guide_is_recoverable(shell, tmp_path, monkeypatch, data):
    path = tmp_path / "HELP.html"
    if data is not None:
        path.write_bytes(data)
    monkeypatch.setattr(offline_help, "guide_path", lambda: path)
    dialog = shell.current().offline_help()
    assert "Restore" in dialog.body.toPlainText()
    assert not dialog.query.isEnabled()
    dialog.reject()


def test_help_from_command_palette(shell):
    doc = shell.current()
    palette = doc.find_command()
    palette.query.setText("Offline help")
    assert palette.current().name == "Offline help…"
    QTest.keyClick(palette.query, Qt.Key.Key_Return)
    dialog = guide()
    assert "Press F1" in dialog.body.toPlainText()
    assert doc.offline_help() is None
    dialog.reject()


@pytest.mark.parametrize("app", ["Reader.exe", "Editor.exe"])
def test_packaged_guide_uses_executable_folder(tmp_path, monkeypatch, app):
    install = tmp_path / "Test installé"
    install.mkdir()
    (install / "HELP.html").write_text("<section><h2>Local guide</h2></section>")
    monkeypatch.setattr(offline_help.sys, "frozen", True, raising=False)
    monkeypatch.setattr(offline_help.sys, "executable", str(install / app))
    monkeypatch.chdir(tmp_path)
    assert offline_help.content() == "<h2>Local guide</h2>"


def test_space_after_heading_does_not_join_table_or_change_inline_text(tmp_path, monkeypatch):
    path = tmp_path / "HELP.html"
    path.write_bytes(
        b"<section><h2>Keys</h2>\r\n <table><tr><td><strong>Next</strong> "
        b"<code>F3</code></td></tr></table></section>"
    )
    monkeypatch.setattr(offline_help, "guide_path", lambda: path)
    html = offline_help.content()
    assert "</h2><table" in html
    assert "</strong> <code>" in html


def test_resource_references_never_reach_qt(tmp_path, monkeypatch):
    path = tmp_path / "HELP.html"
    path.write_text(
        '<section><h2>Topic</h2><img src="file:///x"><a href="https://example.invalid">'
        "Words &amp; text</a></section>",
        encoding="utf8",
    )
    monkeypatch.setattr(offline_help, "guide_path", lambda: path)
    assert offline_help.content() == "<h2>Topic</h2>Words &amp; text"
