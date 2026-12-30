"""Real Qt controls and a deliberately changeable session, without file or worker access."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from apps.number_pages import NumberPages, start
from tests.test_extract_choice import app as app
from tests.test_extract_choice import ensure_visible, parent


@pytest.fixture
def editor(app):
    window = parent(count=15, index=4)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.editor = window.ready = True
    window.print_job = window.workspace = None
    window.bridge.stopping = False
    window.navigation = SimpleNamespace(active=lambda: True)
    window.state.update(can_copy=True, reason="", dirty=True, undo=True)
    window.open_generation = 3
    window.notices, window.edits = [], []
    window.notify = window.notices.append
    window.edit = lambda kind, **settings: window.edits.append((kind, settings))
    window.show()
    app.processEvents()
    try:
        yield window
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("size", [(672, 382), (594, 306), (356, 470)])
def test_layout_scales_and_preserves_warning_and_accessible_labels(app, dark, size):
    owner = parent(count=100000, dark=dark, index=9)
    dialog = NumberPages(owner, 100000, 9)
    dialog.resize(*size)
    dialog.show()
    try:
        app.processEvents()
        assert dialog.first.hasFocus() and dialog.first.selectedText() == "1"
        assert dialog.status.text() == "100,000 pages selected"
        assert dialog.first_label.text() == "1" and dialog.last_label.text() == "100000"
        assert dialog.diagram.position == "bottom-center"
        assert dialog.position.currentText() == "Bottom center"
        assert "11 pt Helvetica" in dialog.metrics.text()
        assert "white margin" in dialog.warning.text() and "stay fixed" in dialog.warning.text()
        assert dialog.width() <= size[0] and dialog.height() <= size[1]
        assert not dialog.scroll.horizontalScrollBar().maximum()
        if size[0] >= 594:
            assert not dialog.scroll.verticalScrollBar().maximum()
        for widget, title in (
            (dialog.first, "First page"),
            (dialog.last, "Last page"),
            (dialog.start, "Start at"),
            (dialog.digits, "Minimum digits"),
            (dialog.prefix, "Prefix"),
            (dialog.suffix, "Suffix"),
            (dialog.position, "Position"),
            (dialog.first_label, "First label"),
            (dialog.last_label, "Last label"),
            (dialog.go, "Add numbers"),
            (dialog.cancel, "Cancel"),
        ):
            assert widget.height() >= widget.sizeHint().height()
            accessible = QAccessible.queryAccessibleInterface(widget)
            assert accessible.text(QAccessible.Text.Name) == title
            assert widget.focusPolicy() & Qt.FocusPolicy.TabFocus
        dialog.first.setText("12")
        dialog.start.setText("7")
        dialog.digits.setText("4")
        dialog.prefix.setText("REV-")
        dialog.suffix.setText(" / A")
        dialog.position.setCurrentIndex(dialog.position.findData("top-right"))
        app.processEvents()
        assert dialog.first_label.text() == "REV-0007 / A"
        assert dialog.last_label.text() == "REV-99995 / A"
        assert dialog.diagram.accessibleDescription() == "Top right"
        assert "32 pt from top" in dialog.metrics.text()
        if folder := os.getenv("PDF_TEST_NUMBER_PAGES"):
            path = Path(folder) / f"number-{size[0]}-{'dark' if dark else 'light'}.png"
            assert dialog.grab().save(str(path))
        dialog.start.setText("999999999")
        app.processEvents()
        assert not dialog.go.isEnabled()
        for widget in (dialog.status, dialog.warning, dialog.cancel, dialog.go):
            ensure_visible(widget)
    finally:
        dialog.reject()
        owner.close()


def test_keyboard_sequence_literal_labels_and_half_open_range(editor, app):
    dialog = NumberPages(editor, 15, 4)
    dialog.show()
    app.processEvents()
    for field, text in (
        (dialog.first, "2"),
        (dialog.last, "12"),
        (dialog.start, "0"),
        (dialog.digits, "2"),
        (dialog.prefix, " <b>R& "),
        (dialog.suffix, " / 10 "),
    ):
        assert field.hasFocus()
        field.selectAll()
        QTest.keyClicks(field, text)
        QTest.keyClick(field, Qt.Key.Key_Tab)
    assert dialog.position.hasFocus()
    assert dialog.first_label.text() == " <b>R& 00 / 10 "
    assert dialog.last_label.text() == " <b>R& 10 / 10 "
    assert "&lt;b&gt;" in dialog.first_label.toolTip()
    assert dialog.position.count() == 6
    positions = set()
    QTest.keyClick(dialog.position, Qt.Key.Key_Home)
    for _ in range(6):
        positions.add(dialog.diagram.position)
        assert dialog.settings()["position"] == dialog.diagram.position
        QTest.keyClick(dialog.position, Qt.Key.Key_Down)
    assert positions == {
        f"{side}-{align}" for side in ("top", "bottom") for align in ("left", "center", "right")
    }
    QTest.keyClick(dialog.suffix, Qt.Key.Key_Return)
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selection == dict(
        first=1,
        last=12,
        start=0,
        digits=2,
        prefix=" <b>R& ",
        suffix=" / 10 ",
        position=dialog.position.currentData(),
    )
    assert not editor.edits


def test_single_sheet_long_literal_values_and_no_rollover(editor, app):
    dialog = NumberPages(editor, 1, 0)
    dialog.resize(594, 306)
    dialog.show()
    app.processEvents()
    dialog.start.setText("999999999")
    dialog.digits.setText("1")
    dialog.prefix.setText("W" * 24)
    dialog.suffix.setText(" " * 24)
    assert dialog.go.isEnabled() and dialog.status.text().startswith("1 page selected")
    assert "Home or End" in dialog.status.text()
    expected = "W" * 24 + "999999999" + " " * 24
    for name in (dialog.first_label, dialog.last_label):
        assert name.text() == expected and name.isReadOnly()
        QTest.keyClick(name, Qt.Key.Key_Home)
        assert name.cursorPosition() == 0
        QTest.keyClick(name, Qt.Key.Key_End)
        assert name.cursorPosition() == len(expected)
    assert dialog.settings()["last"] == 1
    dialog.prefix.clear()
    dialog.suffix.clear()
    assert dialog.status.text() == "1 page selected"
    dialog.reject()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("first", ""),
        ("first", "0"),
        ("first", "25"),
        ("first", "３"),
        ("last", "2"),
        ("last", "16"),
        ("start", "999999999"),
        ("start", "-1"),
        ("start", "1.0"),
        ("digits", "0"),
        ("digits", "10"),
        ("prefix", "A" * 25),
        ("prefix", "Résumé"),
        ("suffix", "\tA"),
        ("suffix", "1\n2"),
    ],
)
def test_invalid_settings_clear_stale_preview_and_refuse_consent(editor, name, value):
    dialog = NumberPages(editor, 15, 4)
    dialog.first.setText("3")
    assert dialog.go.isEnabled() and dialog.first_label.text()
    getattr(dialog, name).setText(value)
    dialog.accept()
    assert not dialog.go.isEnabled() and dialog.selection is None
    assert dialog.status.text() and not dialog.first_label.text() and not dialog.last_label.text()
    assert not editor.edits
    dialog.reject()


@pytest.mark.parametrize("cancel", [False, True])
def test_start_sends_exactly_one_edit_only_on_consent(editor, monkeypatch, cancel):
    execute = NumberPages.exec
    opened = []

    def drive(dialog):
        opened.append(dialog.windowTitle())
        dialog.first.setText("4")
        dialog.last.setText("9")
        dialog.start.setText("100")
        dialog.prefix.setText("Case ")
        QTimer.singleShot(0, dialog, dialog.cancel.click if cancel else dialog.go.click)
        return execute(dialog)

    monkeypatch.setattr(NumberPages, "exec", drive)
    start(editor)
    assert opened == ["Page numbers"]
    expected = dict(
        first=3, last=9, start=100, digits=1, prefix="Case ", suffix="", position="bottom-center"
    )
    assert editor.edits == ([] if cancel else [("number_pages", expected)])
    assert editor.index == 4 and editor.state["revision"] == 2 and not editor.notices


@pytest.mark.parametrize(
    "change",
    [
        lambda w: setattr(w, "editor", False),
        lambda w: setattr(w, "index", 3),
        lambda w: setattr(w, "path", "different.pdf"),
        lambda w: setattr(w, "open_generation", 9),
        lambda w: setattr(w.model, "epoch", 0),
        lambda w: w.state.update(revision=7),
        lambda w: w.state.update(count=99),
        lambda w: w.state.update(reason="Protected PDF"),
        lambda w: w.state.update(can_copy=False),
        lambda w: setattr(w, "busy", True),
        lambda w: setattr(w, "print_job", object()),
        lambda w: setattr(w, "bridge", SimpleNamespace(dead=False, stopping=False)),
        lambda w: setattr(w.bridge, "dead", True),
        lambda w: setattr(w.bridge, "stopping", True),
        lambda w: setattr(w.navigation, "active", lambda: False),
        lambda w: setattr(w, "workspace", SimpleNamespace(current=lambda: object())),
    ],
)
def test_dialog_cannot_apply_to_a_changed_session(editor, monkeypatch, change):
    def consent(dialog):
        dialog.accept()
        change(editor)
        return dialog.result()

    monkeypatch.setattr(NumberPages, "exec", consent)
    start(editor)
    assert not editor.edits
    assert editor.notices == ["The document changed. Choose the pages again."]
