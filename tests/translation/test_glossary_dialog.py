"""Modal authoring, isolation and local file transactions for one language direction."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QInputDialog, QLabel, QMessageBox, QPushButton

from apps import review_translation
from apps.glossary import GlossaryDialog, start
from apps.theme import style
from core.translation.glossary import read_file, write_file
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import Host, wait
from tests.test_text_choice import app as app
from tests.translation.test_illustrated_window import reader as reader

NAME = dict(source="HELIO", target="HELIO")
PHRASE = dict(source="File it.", target="Archívelo.")
REVERSE = dict(source="Archívelo.", target="File it.")


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    win = Host()
    win.glossaries = {"es-en": [REVERSE.copy()]}
    win.state["can_copy"] = True
    win.navigation = SimpleNamespace(active=lambda: True)
    win.show()
    try:
        yield win
    finally:
        for dlg in win.findChildren(GlossaryDialog):
            if dlg.prompt:
                dlg.prompt.reject()
            dlg.done(0)
        win.close()
        win.deleteLater()
        app.processEvents()


def open_dialog(window, dark=False, direction="en-es"):
    window.dark = dark
    style(window, dark)
    dlg = start(window, direction)
    assert isinstance(dlg, GlossaryDialog)
    wait(lambda: dlg.isVisible() and dlg.source.hasFocus())
    return dlg


def choose(dlg, name):
    box = dlg.prompt
    assert isinstance(box, QMessageBox)
    assert box.defaultButton().text() == "Cancel"
    next(button for button in box.buttons() if button.text() == name).click()
    assert dlg.prompt is None


def add(dlg, entry):
    dlg.source.setText(entry["source"])
    dlg.target.setText(entry["target"])
    assert dlg.commit.isEnabled()
    dlg.commit.click()
    assert not dlg.dirty and dlg.apply.isEnabled()


def test_enter_add_keep_original_toggle_and_apply_detached(window):
    dlg = open_dialog(window)
    assert dlg.empty.isVisible() and not dlg.save.isEnabled()
    assert dlg.source.accessibleName() == "English term or phrase"
    assert dlg.target.accessibleName() == "Spanish translation"
    assert QAccessible.queryAccessibleInterface(dlg.table).role() == QAccessible.Role.Table
    assert dlg.model.languages == ("English", "Spanish")
    QTest.keyClicks(dlg.source, "File it.")
    QTest.keyClick(dlg.source, Qt.Key.Key_Return)
    assert dlg.target.hasFocus()
    dlg.target.setText("Archívelo.")
    QTest.keyClick(dlg.target, Qt.Key.Key_Tab)
    assert dlg.keep.hasFocus()
    QTest.keyClick(dlg.keep, Qt.Key.Key_Space)
    assert dlg.target.isReadOnly() and dlg.target.text() == "File it."
    QTest.keyClick(dlg.keep, Qt.Key.Key_Space)
    assert dlg.target.text() == "Archívelo." and not dlg.target.isReadOnly()
    dlg.target.setFocus()
    QTest.keyClick(dlg.target, Qt.Key.Key_Return)
    assert dlg.model.entries == [PHRASE] and dlg.source.hasFocus() and not dlg.prompt
    dlg.keep.click()
    QTest.keyClicks(dlg.source, "HELIO")
    assert dlg.target.text() == "HELIO"
    QTest.keyClick(dlg.source, Qt.Key.Key_Return)
    assert dlg.model.entries == [PHRASE, NAME]
    assert window.glossaries == {"es-en": [REVERSE]}
    QTest.keyClick(dlg.source, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert not dlg.isVisible()
    assert window.glossaries == {"es-en": [REVERSE], "en-es": [PHRASE, NAME]}
    assert "2 entries" in window.notices[-1]
    dlg.model.entries[0]["source"] = "Later edit"
    assert window.glossaries["en-es"][0] == PHRASE
    assert not window.calls and not window.edits


def test_update_delete_and_draft_loss_protection(window):
    window.glossaries["en-es"] = [NAME.copy(), PHRASE.copy()]
    dlg = open_dialog(window)
    dlg.table.setFocus()
    dlg.table.setCurrentIndex(dlg.model.index(0, 0))
    assert dlg.keep.isChecked()
    QTest.keyClick(dlg.table, Qt.Key.Key_Down)
    assert dlg.target.text() == PHRASE["target"] and not dlg.keep.isChecked()
    QTest.keyClick(dlg.table, Qt.Key.Key_Tab)
    assert dlg.source.hasFocus()
    dlg.target.setText("Tramítalo.")
    assert dlg.commit.text() == "Update"
    for button in (dlg.table, dlg.new, dlg.delete, dlg.load, dlg.save, dlg.apply):
        assert not button.isEnabled()
    dlg.table.setCurrentIndex(dlg.model.index(0, 0))
    assert dlg.row == 1 and dlg.target.text() == "Tramítalo."
    QTest.keyClick(dlg.source, Qt.Key.Key_Escape)
    choose(dlg, "Cancel")
    assert dlg.target.text() == "Tramítalo."
    dlg.revert.click()
    assert dlg.target.text() == PHRASE["target"] and not dlg.dirty
    dlg.target.setText("Tramítalo.")
    dlg.commit.click()
    assert dlg.model.entries[1]["target"] == "Tramítalo."
    assert window.glossaries["en-es"] == [NAME, PHRASE]
    dlg.delete.click()
    choose(dlg, "Cancel")
    assert dlg.model.rowCount() == 2
    dlg.table.setFocus()
    QTest.keyClick(dlg.table, Qt.Key.Key_Delete)
    choose(dlg, "Delete")
    assert dlg.model.entries == [NAME]
    dlg.close()
    choose(dlg, "Cancel")
    assert dlg.isVisible() and dlg.model.entries == [NAME]
    dlg.cancel.click()
    choose(dlg, "Discard changes")
    assert not dlg.isVisible() and window.glossaries["en-es"] == [NAME, PHRASE]


def test_keep_original_cannot_hide_and_lose_an_unfinished_translation(window):
    dlg = open_dialog(window)
    dlg.target.setText("Árbol")
    dlg.keep.click()
    assert not dlg.target.text() and dlg.dirty
    dlg.cancel.click()
    choose(dlg, "Cancel")
    dlg.keep.click()
    assert dlg.target.text() == "Árbol"


def test_validation_case_sensitive_duplicate_units_and_no_silent_truncation(window):
    window.glossaries["en-es"] = [NAME.copy()]
    dlg = open_dialog(window)
    for original, translated, problem in [
        ("HELIO", "Sol", "already"),
        ("Dose 10 mg", "Dosis 10 g", "units"),
        (" Keep", "Guardar", "spaces"),
        ("Hi  there", "Hola", "spaces"),
        ("Hi\tthere", "Hola", "spaces"),
    ]:
        dlg.source.setText(original)
        dlg.target.setText(translated)
        dlg.commit.click()
        assert problem in dlg.status.text() and dlg.model.entries == [NAME]
        assert dlg.source.text() == original and not dlg.apply.isEnabled()
    dlg.revert.click()
    add(dlg, dict(source="Helio", target="Sol"))
    long = "<b>" + "a" * 33_000 + "</b>"
    add(dlg, dict(source=long, target="<b>Café</b>"))
    assert dlg.model.index(2, 0).data() == long
    assert dlg.model.index(2, 1).data(Qt.ItemDataRole.AccessibleTextRole) == "<b>Café</b>"
    dlg.apply.click()
    assert window.glossaries["en-es"][2]["source"] == long


def test_json_requires_explicit_import_no_overwrite_and_apply(window, tmp_path, monkeypatch):
    dlg = open_dialog(window)
    add(dlg, NAME)
    target = tmp_path / "Local terms.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(target), ""))
    dlg.save.click()
    original = target.read_bytes()
    assert read_file(target, "en-es") == [NAME]
    add(dlg, PHRASE)
    dlg.save.click()
    assert target.read_bytes() == original and "Saved" not in dlg.status.text()
    other = tmp_path / "Inverso.json"
    write_file(other, "es-en", [REVERSE])
    for path in (other, target):
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
        dlg.load.click()
        if path == other:
            assert not dlg.prompt and "direction" in dlg.status.text()
        else:
            choose(dlg, "Cancel")
        assert dlg.model.entries == [NAME, PHRASE]
    dlg.load.click()
    choose(dlg, "Replace list")
    assert dlg.model.entries == [NAME] and "en-es" not in window.glossaries
    dlg.apply.click()
    assert window.glossaries == {"en-es": [NAME], "es-en": [REVERSE]}
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_import_and_save_recheck_after_nested_dialog(window, tmp_path, monkeypatch):
    dialog = open_dialog(window)
    add(dialog, NAME)
    imported = tmp_path / "alternative.json"
    write_file(imported, "en-es", [PHRASE])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(imported), ""))
    dialog.load.click()
    window.model.epoch += 1
    choose(dialog, "Replace list")
    assert dialog.expired and dialog.model.entries == [NAME]
    dialog.reject()
    choose(dialog, "Discard changes")
    dialog = open_dialog(window)
    add(dialog, PHRASE)
    output = tmp_path / "output.json"

    def save(*args, **kwargs):
        window.bridge.fatal.emit("Worker unavailable")
        return str(output), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    dialog.save.click()
    assert dialog.expired and not output.exists() and "en-es" not in window.glossaries


@pytest.mark.parametrize(
    "change", ["epoch", "path", "revision", "permission", "tab", "fatal", "conflict"]
)
def test_stale_or_inactive_document_cannot_apply(window, change):
    dlg = open_dialog(window, direction="es-en")
    assert dlg.model.languages == ("Spanish", "English")
    add(dlg, NAME)
    if change == "epoch":
        window.model.epoch += 1
    elif change == "path":
        window.path = "other.pdf"
    elif change == "revision":
        window.state["revision"] += 1
    elif change == "permission":
        window.state["can_copy"] = False
    elif change == "tab":
        window.navigation.active = lambda: False
    elif change == "fatal":
        window.bridge.fatal.emit("Worker unavailable")
    else:
        window.glossaries["es-en"] = []
    dlg.accept()
    assert dlg.expired and not dlg.apply.isEnabled()
    assert window.glossaries["es-en"] == ([] if change == "conflict" else [REVERSE])
    assert not window.edits and not window.notices
    dlg.reject()
    choose(dlg, "Discard changes")


@pytest.mark.parametrize("dark", [False, True])
def test_compact_layout_and_keyboard_focus(window, dark):
    window.glossaries["en-es"] = [NAME.copy(), PHRASE.copy()]
    dlg = open_dialog(window, dark)
    add(dlg, dict(source="Reading room", target="Sala de lectura"))
    dlg.resize(488, 390)
    dlg.table.setCurrentIndex(dlg.model.index(1, 0))
    dlg.table.setFocus()
    QTest.qWait(45)
    if os.environ.get("PDFSUITE_GLOSSARY_CAPTURE"):
        folder = Path("build/glossary-preview")
        folder.mkdir(exist_ok=True, parents=True)
        filename = f"{'dark' if dark else 'light'}-{round(dlg.devicePixelRatioF() * 100)}.png"
        assert dlg.grab().save(str(folder / filename))
    assert dlg.width() <= 488 and dlg.height() <= 390
    for button in dlg.findChildren(QPushButton):
        assert button.width() >= button.sizeHint().width(), button.text()
    for widget in (dlg.table, dlg.source, dlg.target, dlg.keep, dlg.commit, dlg.apply):
        assert widget.isVisible() and dlg.rect().contains(widget.geometry())
    for field in dlg.findChildren(QLabel):
        if field.isVisible() and field.wordWrap():
            assert field.height() >= field.heightForWidth(field.width()), field.text()
    QTest.keyClick(dlg.table, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
    assert dlg.source.hasFocus() and dlg.row < 0


def test_reader_fourth_scope_active_count_direction_and_actual_translation(reader, monkeypatch):
    win, settle = reader
    prompts, reviews = [], []
    answers = iter((0, 3, 1, 3, 0, 0))

    def reply(_window, _title, message, choices, *_):
        prompts.append((message, choices))
        return choices[next(answers)], True

    monkeypatch.setattr(QInputDialog, "getItem", reply)
    monkeypatch.setattr(review_translation, "show", lambda _w, data, *_: reviews.append(data))
    win.translate.click()
    assert prompts[-1][1][3] == "Glossary for this document…"
    assert "active" not in prompts[-1][0]
    dialog = next(d for d in win.findChildren(GlossaryDialog) if d.isVisible())
    add(dialog, NAME)
    add(dialog, dict(source="library", target="Hemeroteca"))
    dialog.apply.click()
    assert "2 entries" in win.note.toolTip() and not win.state["dirty"]
    win.translate.click()
    assert "active" not in prompts[-1][0]
    reverse = next(d for d in win.findChildren(GlossaryDialog) if d.isVisible())
    assert reverse.pair == "es-en" and reverse.model.rowCount() == 0
    reverse.reject()
    win.canvas.selected = [w for w in win.canvas.data["words"] if w[4] == "library"]
    assert win.canvas.text() == "library"
    win.translate.click()
    assert "English to Spanish glossary in this tab · 2 active" in prompts[-1][0]
    settle()
    assert reviews[0]["translation"] == "Hemeroteca"
    assert any("Applied 1 glossary match." in warning for warning in reviews[0]["warnings"])
    assert win.glossaries["en-es"] and not win.state["dirty"]
    win.open_file(win.path)
    settle()
    assert not win.glossaries


def test_selected_glossary_cell_controls_edit_and_delete(window):
    window.glossaries["en-es"] = [NAME.copy(), PHRASE.copy()]
    dlg = open_dialog(window)
    dlg.table.selectRow(0)
    selection = dlg.table.selectionModel()
    choose_one = QItemSelectionModel.SelectionFlag.ClearAndSelect
    selection.select(dlg.model.index(1, 1), choose_one)
    assert dlg.row == 1 and dlg.source.text() == PHRASE["source"]
    selection.clearSelection()
    assert not dlg.delete.isEnabled() and dlg.row == -1
    dlg.ask_delete()
    assert dlg.prompt is None
    selection.select(dlg.model.index(1, 1), choose_one)
    dlg.delete.click()
    assert "entry 2" in dlg.prompt.text()
    choose(dlg, "Delete")
    assert dlg.model.entries == [NAME] and window.glossaries["en-es"] == [NAME, PHRASE]
