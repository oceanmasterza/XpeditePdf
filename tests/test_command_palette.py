"""Active-tab command discovery, dispatch and cancellation on synthetic pages."""

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt, QTimer
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QPushButton
from shiboken6 import isValid

from apps.command_palette import Palette, start
from apps.workspace import Workspace
from tests.test_ink_notice import _page
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app

CTRL = Qt.KeyboardModifier.ControlModifier
KEY = Qt.Key


def show(win):
    shell = win.workspace
    shell.hide()
    shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
    shell.show()
    shell.activateWindow()
    QTest.qWait(45)


def open_from(source):
    source.setFocus()
    QTest.keyClick(source, KEY.Key_K, CTRL)
    QTest.qWait(30)
    d = QApplication.activeModalWidget()
    assert isinstance(d, Palette) and d.query.hasFocus()
    return d


def query(dialog, text):
    dialog.query.clear()
    QTest.keyClicks(dialog.query, text)
    return dialog.current()


def execute(dialog):
    QTest.keyClick(dialog.query, KEY.Key_Return)
    QTest.qWait(15)


@pytest.fixture
def host(reader):
    shell, w, reply = reader
    reply(w, 0)(_page(0, size=(620, 820)))
    show(w)
    yield shell, w, reply
    active = QApplication.activeModalWidget()
    if isinstance(active, Palette):
        active.reject()
    QTest.qWait(5)


def test_welcome(app):
    w = Workspace()
    doc = w.current()
    try:
        show(doc)
        d = open_from(doc.open_button)
        assert d.current().button is doc.open_button and d.run.isEnabled()
        assert query(d, "create").button is doc.welcome_create
        assert query(d, "OCR").reason(doc) == "Open a PDF"
        assert not d.run.isEnabled()
        execute(d)
        assert d.isVisible()
        QTest.keyClick(d.query, KEY.Key_Escape)
        QTest.qWait(20)
        assert doc.open_button.hasFocus()
    finally:
        w.close()
        w.deleteLater()
        QTest.qWait(5)


def test_adaptive_and_aliases(host):
    shell, w, _ = host
    d = open_from(w.canvas)
    assert d.current().name == "Find text"
    names = [c.name for c in d.model.all]
    assert len(names) == len(set(names))
    assert not any(name.startswith("Find command") for name in names)
    assert query(d, "reflow").reason(w) == "Switch to Editor"
    assert query(d, "excel").name == "XLSX"
    assert query(d, "split").name == "Split into files…"
    d.query.setText("Split into files…")
    assert d.current().name == "Split into files…"
    assert query(d, "merge").name == "Append PDF…"
    assert query(d, "move shape").name == "Edit vector path…"
    assert query(d, "shifted pages").name == "Compare PDFs with shifted pages…"
    assert query(d, "workspace").button is w.documents_menu
    assert query(d, "sideBaR").name == "Show or hide pages"
    assert query(d, "outline").button is w.bookmarks
    assert query(d, "ctrl+f").name == "Find text"
    assert query(d, "select match").reason(w) == "Open Find"
    assert query(d, "next").button is w.next
    assert query(d, "zoom selection").reason(w) == "Select words"
    assert not query(d, "command does not exist") and not d.run.isEnabled()
    execute(d)
    assert d.isVisible()
    query(d, "Edit")
    assert d.current().button is w.switch
    execute(d)
    assert w.editor and w.canvas.hasFocus()
    w.toggle_theme()
    d = open_from(w.canvas)
    assert d.current().name == "Pages"
    assert w.dark
    assert query(d, "reflow").reason(w) == "Select words"
    query(d, "rotate")
    assert d.current().name == "Rotate clockwise"
    QTest.keyClick(d.query, KEY.Key_Down)
    assert d.current().name == "Rotate anticlockwise"
    QTest.keyClick(d.query, KEY.Key_Escape)
    QTest.qWait(15)
    assert w.canvas.hasFocus()


def test_keyboard_and_current_focus(host):
    _, w, _ = host
    d = open_from(w.canvas)
    QTest.keyClick(d.query, KEY.Key_End, CTRL)
    assert d.table.currentIndex().row() == len(d.model.rows) - 1
    QTest.keyClick(d.query, KEY.Key_Home, CTRL)
    assert d.table.currentIndex().row() == 0
    assert (
        QAccessible.queryAccessibleInterface(d.query).text(QAccessible.Text.Name)
        == "Find a command"
    )
    assert query(d, "find text").key == "Ctrl+F"
    execute(d)
    assert w.search_row.isVisible() and w.search.hasFocus()
    w.search.setText("Pier")
    w.search.selectAll()
    d = open_from(w.search)
    assert not d.query.text() and d.current().name == "Find pages"
    QTest.keyClick(d.query, KEY.Key_Escape)
    QTest.qWait(15)
    assert w.search.hasFocus() and w.search.selectedText() == "Pier"


def test_cancel_with_return_and_page_number_focus(host):
    _, w, _ = host
    d = open_from(w.page)
    assert query(d, "Switch to Editor").button is w.switch
    QTest.keyClick(d.query, KEY.Key_Tab)
    assert d.table.hasFocus()
    QTest.keyClick(d.table, KEY.Key_Tab)
    assert d.run.hasFocus()
    QTest.keyClick(d.run, KEY.Key_Tab)
    cancel = QApplication.focusWidget()
    assert isinstance(cancel, QPushButton) and cancel.text() == "Cancel"
    QTest.keyClick(cancel, KEY.Key_Return)
    QTest.qWait(20)
    assert not w.editor and w.page.hasFocus()


def test_do_not_run_changed_find_query(host):
    _, w, _ = host
    w.show_find()
    w.search.setText("East")
    d = open_from(w.search)
    assert query(d, "Find pages").button is w.find_pages_button
    d.accept()
    w.search.setText("West")
    QTest.qWait(20)
    assert not w.busy and not w.last_query


def test_hidden_controls_and_disabled_actions(host):
    _, w, _ = host
    w.state.update(can_copy=False, can_print=False, reason="Protected PDF")
    w.controls()
    d = open_from(w.canvas)
    for text in ("print", "word", "Presentation", "read aloud", "rotate", "highlight", "translate"):
        c = query(d, text)
        assert c is not None
        if text == "Presentation":
            assert c.button is w.slides_button
            continue
        assert not d.run.isEnabled(), text
        execute(d)
        assert d.isVisible() and not w.busy
    assert query(d, "print").reason(w) == "Printing restricted"
    assert query(d, "select match").reason(w) == "Open Find"
    assert query(d, "word").reason(w) == "Read-only PDF"
    assert query(d, "read aloud").reason(w) == "Copying restricted"


def test_live_zoom_menu_action(host):
    _, w, reply = host
    d = open_from(w.canvas)
    assert query(d, "125%").action in w.percent.menu().actions()
    execute(d)
    assert w.zoom == 125 / 75 and not w.ready
    reply(w, 0)(_page(0, size=(620, 820)))
    d = open_from(w.canvas)
    assert query(d, "fit width").action is not None
    execute(d)
    reply(w, 0)(_page(0, size=(620, 820)))
    assert w.canvas.width() <= w.paper.viewport().width()


def test_selection_and_no_automatic_edit(host):
    _, w, _ = host
    w.toggle_editor()
    w.canvas.selected = [[5, 5, 10, 10, "Private"]]
    w.canvas.selection.emit()
    d = open_from(w.canvas)
    assert d.current().button is w.replace and d.run.isEnabled()
    assert "Private" not in str([entry.name for entry in d.model.all])
    assert query(d, "underline").button is w.mark_text_button
    w.canvas.reset()
    QTest.qWait(15)
    assert QApplication.activeModalWidget() is None and not w.busy


def test_bound_subcommands_and_menu_lifetime(host, monkeypatch):
    _, w, _ = host
    w.toggle_editor()
    calls = []
    monkeypatch.setattr(w, "edit", calls.append)
    monkeypatch.setattr(w, "export_as", calls.append)
    monkeypatch.setattr(w, "workspace_action", calls.append)
    monkeypatch.setattr(w, "find_marks", calls.append)
    for text, result in [
        ("duplicate page", "duplicate"),
        ("extract pages", "pdf"),
        ("png", "png"),
        ("jpeg", "jpeg"),
        ("webp", "webp"),
        ("tiff", "tiff"),
        ("txt", "txt"),
        ("json", "json"),
        ("word", "docx"),
        ("excel", "xlsx"),
        ("csv", "csv"),
        ("save workspace", "Save"),
        ("next page with comments", 1),
    ]:
        d = open_from(w.canvas)
        generated = list(d.menus)
        assert len(generated) == 4  # Pages, Export, Tabs and Comments
        chosen = query(d, text)
        assert chosen.action is not None and d.run.isEnabled()
        d.run.click()
        QTest.qWait(25)
        assert calls == [result]
        calls.clear()
        assert not any(isValid(menu) for menu in generated)
        assert isValid(w.percent.menu())


def test_view_history_from_palette(host):
    _, w, reply = host
    w.goto(1)
    reply(w, 1)(_page(1))
    d = open_from(w.canvas)
    assert query(d, "Alt+Left").name == "Back to previous view"
    assert d.run.isEnabled()
    execute(d)
    assert w.index == 0 and w.ready
    d = open_from(w.canvas)
    assert query(d, "Forward to next view").key == "Alt+Right"
    execute(d)
    assert w.index == 1 and w.ready


def test_documents_entry_and_live_turn(host, monkeypatch):
    _, w, reply = host
    w.documents_menu.click()
    QTest.qWait(15)
    popup = QApplication.activePopupWidget()
    assert isinstance(popup, QMenu)
    (command,) = [action for action in popup.actions() if action.text() == "Find command…\tCtrl+K"]
    command.trigger()
    QTest.qWait(25)
    d = QApplication.activeModalWidget()
    assert isinstance(d, Palette) and d.query.hasFocus()
    assert not isValid(popup) and start(w) is None
    assert query(d, "Next page").button is w.next
    execute(d)
    assert w.index == 1 and not w.ready and start(w) is None
    reply(w, 1)(_page(1))
    d = open_from(w.canvas)
    assert query(d, "Ctrl+T").name == "Open in new tabs…"
    assert query(d, "Next page").reason(w) == ""
    monkeypatch.setattr(w, "show_error", lambda *_: None)
    w.bridge.fatal.emit("Synthetic interruption")
    QTest.qWait(10)
    assert QApplication.activeModalWidget() is None


def test_tab_action_has_no_second_unguarded_dispatch(host, monkeypatch):
    shell, w, _ = host
    calls = []
    monkeypatch.setattr(shell, "close_tab", lambda i: calls.append(i))
    d = open_from(w.canvas)
    assert query(d, "close tab").action
    d.accept()
    QTimer.singleShot(0, w, lambda: calls.append("next event"))
    QTest.qWait(40)
    assert calls == [0, "next event"]


def test_reject_and_disabled_subcommand(host, monkeypatch):
    _, w, _ = host
    w.toggle_editor()
    calls = []
    monkeypatch.setattr(w, "edit", calls.append)
    d = open_from(w.canvas)
    generated = list(d.menus)
    action = query(d, "duplicate page").action
    action.setEnabled(False)
    execute(d)
    assert d.isVisible() and not calls and not d.run.isEnabled()
    action.setEnabled(True)
    d.reject()
    QTest.qWait(20)
    assert not calls and not any(isValid(menu) for menu in generated)
    d = open_from(w.canvas)
    action = query(d, "duplicate page").action
    d.accept()
    action.setEnabled(False)
    QTest.qWait(20)
    assert not calls and not isValid(action)


@pytest.mark.parametrize(
    "cause", ["disable", "page", "epoch", "switch", "close", "reset", "busy", "mode"]
)
def test_deferred_guard(host, tmp_path, cause):
    shell, w, reply = host
    d = open_from(w.canvas)
    calls = []
    w.switch.clicked.connect(lambda: calls.append("switch"))
    assert query(d, "Switch to Editor").button is w.switch
    d.accept()
    if cause == "disable":
        w.switch.setEnabled(False)
    if cause == "page":
        w.goto(1)
        reply(w, 1)(_page(1))
    if cause == "epoch":
        w.open_file(tmp_path / "New tab.pdf")
        reply(w, 0)(_page(0))
    if cause in ("switch", "close"):
        (new,) = shell.open_paths(tmp_path / "Sibling.pdf")
        reply(new, 0)(_page(0))
        if cause == "close":
            shell.close_tab(0)
    if cause == "reset":
        w.revision(dict(w.state, revision=1), False)
        reply(w, 0)(_page(0))
    if cause == "busy":
        w.busy = True
    if cause == "mode":
        w.toggle_editor()
    QTest.qWait(15)
    assert not calls


def test_inactive_tab_never_claims_ctrl_k(host, tmp_path):
    shell, w, reply = host
    d = open_from(w.canvas)
    (other,) = shell.open_paths(tmp_path / "Other.pdf")
    reply(other, 0)(_page(0))
    QTest.qWait(15)
    assert QApplication.activeModalWidget() is None
    assert start(w) is None
    d = open_from(other.canvas)
    assert d.win is other
    query(d, "Switch to Editor")
    execute(d)
    assert other.editor and not w.editor


def test_run_selected_cell_even_when_keyboard_cursor_started_elsewhere(host):
    _, win, _ = host
    dialog = open_from(win.canvas)
    target = next(i for i, c in enumerate(dialog.model.rows) if c.button is win.switch)
    assert target != dialog.table.currentIndex().row()
    selection = dialog.table.selectionModel()
    choose = QItemSelectionModel.SelectionFlag.ClearAndSelect
    selection.select(dialog.model.index(target, 1), choose)
    assert dialog.current().button is win.switch
    assert dialog.table.currentIndex().row() == target
    selection.clearSelection()
    assert not dialog.run.isEnabled() and dialog.current() is None
    execute(dialog)
    assert dialog.isVisible() and not win.editor
    selection.select(dialog.model.index(target, 1), choose)
    execute(dialog)
    assert win.editor
