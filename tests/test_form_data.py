"""Round-trip and refusal checks for explicit local form value transfer."""

import json

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from apps import form_data
from apps.checkboxes import choices, start
from tests.test_checkbox_dialog import group, row
from tests.test_checkbox_dialog import parent as parent
from tests.test_dropdown_dialog import FIRST, SECOND, dropdown
from tests.test_form_text_dialog import NEW, ORIGINAL, entry, respond
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_radio_choices import MAIN, WEST
from tests.test_text_choice import app as app

VALUES = [True, MAIN, SECOND, NEW]
INITIAL = [False, WEST, FIRST, ORIGINAL]
BUTTON = QMessageBox.StandardButton


def fields():
    return choices(
        dict(boxes=[row(name="Étage")], groups=[group()], dropdowns=[dropdown()], texts=[entry()]),
        3,
        dropdowns=True,
        text=True,
    )


def test_json_round_trip_across_field_order_and_current_radio_value():
    rows = fields()
    raw = form_data.encode(rows, 3, VALUES)
    assert "Étage" in raw.decode() and ORIGINAL.encode() not in raw
    rows[1] = rows[1]._replace(field=rows[1].options[MAIN], before=MAIN)
    assert form_data.decode(raw, rows[::-1], 3) == VALUES[::-1]
    with pytest.raises(ValueError):
        form_data.decode(raw, rows, 4)
    with pytest.raises(ValueError):
        form_data.encode(rows + rows, 3, VALUES * 2)
    rows[0] = rows[0]._replace(field=rows[0].field._replace(page=0))
    with pytest.raises(ValueError):
        form_data.decode(raw, rows, 3)


@pytest.mark.parametrize(
    "name,value",
    [
        ("Étage", 1),
        ("desk", "Off"),
        ("equipment", "unknown"),
        ("borrower", " "),
        ("borrower", ""),
        ("borrower", ORIGINAL.rstrip()),
        ("borrower", "é"),
        ("borrower", "x" * 29),
        ("borrower", None),
        ("desk", []),
        ("unknown", False),
    ],
)
def test_incompatible_value_refused(name, value):
    rows = fields()
    data = json.loads(form_data.encode(rows, 3, VALUES))
    data["fields"][name] = value
    with pytest.raises(ValueError):
        form_data.decode(json.dumps(data).encode(), rows, 3)


@pytest.mark.parametrize(
    "raw",
    [
        b"[]",
        b"\xff",
        b'{"format":1,"format":2}',
        b"[" * 2000 + b"]" * 2000,
        b" " * (form_data.LIMIT + 1),
    ],
)
def test_invalid_json_refused(raw):
    with pytest.raises(ValueError):
        form_data.decode(raw, fields(), 3)


def test_export_preserves_existing_destination_and_failed_publication(tmp_path):
    target = tmp_path / "Réponses.json"
    rows = fields()

    def refuse():
        raise ValueError("View changed")

    with pytest.raises(ValueError, match="View changed"):
        form_data.save(target, rows, 3, VALUES, refuse)
    assert not list(tmp_path.iterdir())
    form_data.save(target, rows, 3, VALUES, lambda: None)
    original = target.read_bytes()
    with pytest.raises(FileExistsError):
        form_data.save(target, rows, 3, INITIAL, lambda: None)
    assert target.read_bytes() == original
    with pytest.raises(ValueError):
        form_data.save(target.with_suffix(".pdf"), rows, 3, INITIAL, lambda: None)


def test_import_and_export_require_review_and_never_save_pdf(parent, tmp_path, monkeypatch):
    from PySide6.QtGui import QAccessible

    start(parent, dropdowns=True, text=True)
    dlg = respond(parent, entry(), boxes=[row(name="Étage")], groups=[group()], menus=[dropdown()])
    data = tmp_path / "Field data.json"
    data.write_bytes(form_data.encode(fields(), 3, VALUES))
    target = tmp_path / "Copy.json"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(data), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(target), ""))
    replies = iter([BUTTON.Cancel, BUTTON.Yes, BUTTON.Cancel, BUTTON.Yes])

    def confirm(*args):
        assert args[-1] == BUTTON.Cancel
        assert ("printed questions" if "Replace" in args[1] else "plain text") in args[2]
        return next(replies)

    monkeypatch.setattr(QMessageBox, "question", confirm)
    dlg.import_data.trigger()
    assert dlg.model.values == INITIAL
    dlg.problem.setPlainText("Old save failure")
    dlg.problem.show()
    dlg.import_data.trigger()
    assert dlg.problem.isHidden() and not dlg.problem.toPlainText()
    status = QAccessible.queryAccessibleInterface(dlg.status)
    assert status.text(QAccessible.Text.Name) == dlg.status.text()
    assert "Imported form data" in dlg.status.text()
    assert dlg.model.values == VALUES and dlg.model.changed == {0, 1, 2, 3}
    assert dlg.check.isChecked() and dlg.save.isEnabled()
    dlg.table.selectRow(3)
    assert dlg.entry.text() == NEW
    dlg.export_data.trigger()
    assert not target.exists()
    dlg.export_data.trigger()
    assert target.read_bytes() == data.read_bytes()
    assert status.text(QAccessible.Text.Name) == dlg.status.text()
    assert "Exported form data" in dlg.status.text()
    assert len(parent.calls) == 1
    data.write_bytes(data.read_bytes().replace(b'"desk":', b'"desk":"bad","desk":'))
    dlg.import_data.trigger()
    assert "Cannot import" in dlg.status.text() and dlg.model.values == VALUES
    assert status.text(QAccessible.Text.Name) == dlg.status.text()
    dlg.save.click()
    command, payload = parent.calls[-1]
    assert command == "save_checkboxes"
    assert payload["changes"] == [dict(name="Étage", before=False, checked=True)]
    assert payload["texts"] == [dict(name="borrower", before=ORIGINAL, value=NEW)]
    assert payload["selections"] == [dict(name="desk", before=WEST, selected=MAIN)]
    assert payload["dropdowns"] == [dict(name="equipment", before=FIRST, selected=SECOND)]


@pytest.mark.parametrize("editor", [False, True])
def test_imported_form_copy_matches_independent_pages(app, tmp_path, monkeypatch, editor):
    from PySide6.QtCore import Qt

    from apps.checkboxes import Review
    from apps.form_fields import FormFields
    from apps.window import Window
    from benchmarks.equipment import sheet
    from tests.frozen_checkboxes import verify_copy
    from tests.test_text_choice import wait

    source = tmp_path / "Equipment.pdf"
    original = sheet(flat=False)
    source.write_bytes(original)
    path = tmp_path / "Data.json"
    target = tmp_path / "Filled.pdf"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda _, title, *a, **kw: (str(path if title == "Export form data" else target), ""),
    )
    monkeypatch.setattr(QMessageBox, "question", lambda *_: BUTTON.Yes)
    win = Window(editor=editor)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)

    def settle():
        wait(lambda: win.bridge.dead or errors or (not win.busy and win.ready))
        assert not errors and not win.bridge.dead

    try:
        win.show()
        win.open_file(source)
        settle()
        win.form_fields.click()
        settle()
        locations = win.findChild(FormFields)
        locations.include_text.click()
        locations.include_dropdowns.click()
        locations.review.click()
        settle()
        dlg = win.findChild(Review)
        assert dlg and dlg.isVisible() and len(dlg.model.rows) == 6
        dlg.export_data.trigger()
        data = json.loads(path.read_bytes())
        names = [r.field.name for r in dlg.model.rows]
        for index, value in ((0, False), (3, MAIN), (4, SECOND), (5, "Morgan Lee")):
            data["fields"][names[index]] = value
        path.write_text(json.dumps(data), encoding="utf8")
        dlg.import_data.trigger()
        assert dlg.model.changed == {0, 3, 4, 5}
        assert not target.exists()
        dlg.save.click()
        settle()
        verify_copy(original, target.read_bytes(), radio=True, dropdown=True, text=True)
        assert source.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()


@pytest.mark.parametrize("change", ["draft", "permission", "revision", "inactive", "cancel"])
@pytest.mark.parametrize("exporting", [False, True])
def test_file_picker_cannot_retarget_a_draft(parent, tmp_path, monkeypatch, exporting, change):
    start(parent, dropdowns=True, text=True)
    dlg = respond(parent, entry(), boxes=[row(name="Étage")], groups=[group()], menus=[dropdown()])
    source = tmp_path / "fields.json"
    source.write_bytes(form_data.encode(fields(), 3, VALUES))
    target = tmp_path / "Export.json"

    def picker(*args, **kwargs):
        if change == "permission":
            parent.state["can_copy"] = False
        elif change == "revision":
            parent.state["revision"] += 1
        elif change == "inactive":
            parent.active = False
        elif change == "draft":
            dlg.check.click()
        elif change == "cancel":
            return "", ""
        return str(target if exporting else source), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", picker)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: BUTTON.Yes)
    dlg.exchange(exporting)
    assert not target.exists()
    assert dlg.model.values == ([True, *INITIAL[1:]] if change == "draft" else INITIAL)
    assert len(parent.calls) == 1


def test_import_does_not_replace_edits_during_confirmation(parent, tmp_path, monkeypatch):
    start(parent, dropdowns=True, text=True)
    dlg = respond(parent, entry(), boxes=[row(name="Étage")], groups=[group()], menus=[dropdown()])
    source = tmp_path / "fields.json"
    source.write_bytes(form_data.encode(fields(), 3, VALUES))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(source), ""))

    def confirm(*args):
        dlg.table.selectRow(3)
        dlg.entry.setText("Later draft")
        return BUTTON.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    dlg.exchange(False)
    assert dlg.model.values == [*INITIAL[:3], "Later draft"]
    assert dlg.model.changed == {3}


def test_linked_inputs_and_unprotected_staging_are_refused(tmp_path, monkeypatch):
    source = tmp_path / "private.json"
    source.write_bytes(form_data.encode(fields(), 3, VALUES))
    second = tmp_path / "alias.json"
    second.hardlink_to(source)
    with pytest.raises((OSError, ValueError)):
        form_data.load(second, fields(), 3)
    monkeypatch.setattr(form_data, "_protected_staging", lambda _: False)
    target = tmp_path / "new.json"
    with pytest.raises(ValueError):
        form_data.save(target, fields(), 3, VALUES, lambda: None)
    assert not target.exists()
    assert source.read_bytes() == second.read_bytes() == form_data.encode(fields(), 3, VALUES)
