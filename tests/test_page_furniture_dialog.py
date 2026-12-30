"""Exercise headers and footers through the same Pages dispatcher as page numbers."""

import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest

from apps.page_furniture import PageFurniture, start
from apps.theme import style
from tests.test_desktop import wait
from tests.test_extract_choice import app as app
from tests.test_extract_choice import ensure_visible
from tests.test_number_pages_dialog import editor as editor
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("width,height", [(672, 442), (594, 306), (356, 470)])
@pytest.mark.parametrize("dark", [False, True])
def test_layout_preview_and_accessibility(editor, app, width, height, dark):
    editor.dark = dark
    style(editor, dark)
    dialog = PageFurniture(editor, 100000, 4)
    dialog.resize(width, height)
    dialog.show()
    try:
        app.processEvents()
        assert dialog.width() <= width and dialog.height() <= height
        assert not dialog.scroll.horizontalScrollBar().maximum()
        if width == 672:
            assert not dialog.scroll.verticalScrollBar().maximum()
        assert dialog.template.hasFocus()
        assert dialog.template.selectedText() == "Page {page} of {pages}"
        assert dialog.first_label.text() == "Page 1 of 100000"
        assert dialog.last_label.text() == "Page 100000 of 100000"
        assert dialog.diagram.position == "top-left"
        assert "Undo" in dialog.warning.text() and "before saving" in dialog.warning.text()
        assert "{page}" in dialog.hint.text() and "{pages}" in dialog.hint.text()
        for widget, name in (
            (dialog.template, "Header or footer text"),
            (dialog.first, "First page"),
            (dialog.last, "Last page"),
            (dialog.position, "Position"),
            (dialog.first_label, "First label"),
            (dialog.last_label, "Last label"),
            (dialog.go, "Add text"),
            (dialog.cancel, "Cancel"),
        ):
            accessible = QAccessible.queryAccessibleInterface(widget)
            assert accessible.text(QAccessible.Text.Name) == name
            assert widget.focusPolicy() & Qt.FocusPolicy.TabFocus
            assert widget.height() >= widget.sizeHint().height()
        for widget in (dialog.warning, dialog.status, dialog.go, dialog.cancel):
            ensure_visible(widget)
    finally:
        dialog.reject()


def test_keyboard_range_uses_physical_numbers_and_preserves_literal_text(editor, app):
    dialog = PageFurniture(editor, 15, 4)
    dialog.show()
    app.processEvents()
    for field, value in (
        (dialog.template, " <b>A&B {page}/{pages} "),
        (dialog.first, "3"),
        (dialog.last, "11"),
    ):
        assert field.hasFocus()
        field.selectAll()
        QTest.keyClicks(field, value)
        QTest.keyClick(field, Qt.Key.Key_Tab)
    assert dialog.position.hasFocus()
    assert dialog.first_label.text() == " <b>A&B 3/15 "
    assert dialog.last_label.text() == " <b>A&B 11/15 "
    assert "&lt;b&gt;" in dialog.first_label.toolTip()
    assert dialog.status.text() == "9 pages selected"
    positions = set()
    QTest.keyClick(dialog.position, Qt.Key.Key_Home)
    for _ in range(6):
        positions.add(dialog.diagram.position)
        assert dialog.settings()["position"] == dialog.diagram.position
        QTest.keyClick(dialog.position, Qt.Key.Key_Down)
    assert positions == {
        f"{edge}-{align}" for edge in ("top", "bottom") for align in ("left", "center", "right")
    }
    dialog.template.setText("W" * 56)
    assert dialog.go.isEnabled() and "Home or End" in dialog.status.text()
    for field in (dialog.first_label, dialog.last_label):
        assert field.isReadOnly() and field.text() == "W" * 56
    QTest.keyClick(dialog.template, Qt.Key.Key_Return)
    assert dialog.selection == dict(first=2, last=11, template="W" * 56, position="top-right")


@pytest.mark.parametrize(
    "invalid",
    ["", " ", "{number}", "}", "{", "{PAGE}", "A" * 57, "Café", "a\tb", "a\nb"],
)
def test_invalid_template_cannot_retain_preview_or_commit(editor, invalid):
    dialog = PageFurniture(editor, 15, 4)
    assert dialog.first_label.text()
    dialog.template.setText(invalid)
    dialog.accept()
    assert not dialog.first_label.text() and not dialog.last_label.text()
    assert not dialog.go.isEnabled() and dialog.status.text()
    assert dialog.selection is None
    dialog.reject()


@pytest.mark.parametrize("outcome", ["accepted", "cancelled", "changed"])
def test_dispatch_only_with_consent_and_same_document(editor, monkeypatch, outcome):
    original = PageFurniture.exec

    def drive(dialog):
        dialog.first.setText("4")
        dialog.last.setText("3")
        assert not dialog.go.isEnabled()
        dialog.last.setText("9")
        dialog.template.setText("Project {page} / {pages}")
        dialog.position.setCurrentIndex(dialog.position.findData("bottom-right"))
        if outcome == "changed":
            editor.state["revision"] += 1
        QTimer.singleShot(
            0, dialog, dialog.cancel.click if outcome == "cancelled" else dialog.go.click
        )
        return original(dialog)

    monkeypatch.setattr(PageFurniture, "exec", drive)
    start(editor)
    args = dict(first=3, last=9, template="Project {page} / {pages}", position="bottom-right")
    assert editor.edits == ([("number_pages", args)] if outcome == "accepted" else [])
    assert bool(editor.notices) == (outcome == "changed")


def test_pages_menu_applies_both_edges_then_undo_redo_and_save(
    shell, source, tmp_path, monkeypatch
):
    original = source.read_bytes()
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    win.goto(1)
    ready(win)
    execute = PageFurniture.exec

    def add(position, template):
        def drive(dialog):
            dialog.first.setText("2")
            dialog.template.setText(template)
            dialog.position.setCurrentIndex(dialog.position.findData(position))
            QTimer.singleShot(0, dialog, dialog.go.click)
            return execute(dialog)

        monkeypatch.setattr(PageFurniture, "exec", drive)
        menu = win.build_pages_menu()
        try:
            actions = {action.text(): action for action in menu.actions()}
            assert (
                list(actions).index("Headers and footers…")
                == list(actions).index("Page numbers…") + 1
            )
            assert actions["Page numbers…"].isEnabled()
            assert actions["Headers and footers…"].isEnabled()
            if win.state.get("numbered"):
                assert not actions["Delete page"].isEnabled()
            actions["Headers and footers…"].trigger()
        finally:
            menu.deleteLater()
        ready(win)

    def words():
        return [word[4] for word in win.canvas.data["words"]]

    add("top-left", "Fieldwork")
    assert "Fieldwork" in words() and win.state["numbered"]
    add("bottom-right", "Sheet-{page}/{pages}")
    assert "Fieldwork" in words() and "Sheet-2/3" in words()
    win.undo.click()
    ready(win)
    assert "Fieldwork" in words() and "Sheet-2/3" not in words()
    win.redo.click()
    ready(win)
    target = tmp_path / "Running text.pdf"
    win.save(target)
    wait(lambda: target.exists() and not win.busy)
    assert source.read_bytes() == original
    with PdfReader(target, strict=True) as reader:
        first, second, third = [page.extract_text() for page in reader.pages]
    assert "Fieldwork" not in first and "Sheet-" not in first
    assert "Fieldwork" in second and "Sheet-2/3" in second
    assert "Fieldwork" in third and "Sheet-3/3" in third
