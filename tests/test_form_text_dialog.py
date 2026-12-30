"""Explicit single-line form review. Synthetic inventory and delayed fake replies only."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from apps.checkboxes import Review, choices, start
from apps.form_fields import FormFields
from apps.form_fields import start as locate
from apps.theme import style
from tests.test_checkbox_dialog import group, row
from tests.test_checkbox_dialog import parent as parent
from tests.test_dropdown_dialog import UPDATE, dropdown, fields
from tests.test_form_dialog import field
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_radio_choices import MAIN, WEST
from tests.test_text_choice import app as app
from tests.test_text_choice import wait

ORIGINAL = "  Sam Lee  "
NEW = "  A.  Stone  "
EDIT = dict(name="borrower", before=ORIGINAL, value=NEW)


def entry(**options):
    result = dict(
        index=2,
        rect=[25, 55, 140, 77],
        name="borrower",
        label="Borrower name",
        required=True,
        value=ORIGINAL,
        limit=28,
    )
    result.update(options)
    return result


def respond(parent, *texts, boxes=None, groups=None, menus=None):
    opts = dict(include_choices=True, include_text=True)
    data = dict(boxes=boxes or [], groups=groups or [], texts=list(texts))
    if menus is not None:
        opts["include_dropdowns"] = True
        data["dropdowns"] = menus
    assert parent.calls[-1] == ("inspect_checkboxes", opts)
    parent.answer(data)
    review = parent.findChild(Review)
    wait(review.table.hasFocus)
    assert review.windowTitle() == "Review form fields"
    assert review.table.accessibleName() == "Form fields to review"
    assert review.save.text() == "Save form copy"
    assert all(
        word in review.guidance.text() for word in ("printed text", "default values", "redaction")
    )
    return review


def test_text_only_requires_consent_and_retries_exact_keyboard_draft(parent):
    dialog = fields(parent, "Text box")
    assert dialog.include_text.isVisible() and not dialog.include_text.isChecked()
    assert dialog.include_text.text() == "Include text fields" and not dialog.review.isVisible()
    dialog.inspect()
    assert parent.calls == [("form_fields", {})]
    assert ORIGINAL not in dialog.details.toPlainText()
    QTest.keyClick(dialog.query, Qt.Key.Key_Tab)
    QTest.keyClick(dialog.table, Qt.Key.Key_Tab)
    assert dialog.include_text.hasFocus()
    QTest.keyClick(dialog.include_text, Qt.Key.Key_Space)
    assert dialog.review.isVisible() and dialog.review.text() == "Review form fields"
    QTest.keyClick(dialog.include_text, Qt.Key.Key_Tab)
    assert dialog.review.hasFocus()
    QTest.keyClick(dialog.review, Qt.Key.Key_Return)
    review = respond(parent, entry())
    assert review.entry.accessibleName() == "Text in new copy"
    assert "Required" in review.details.toPlainText()
    assert review.model.index(0, 2).data() == review.entry.text() == ORIGINAL
    assert not review.save.isEnabled()
    QTest.keyClick(review.table, Qt.Key.Key_Space)
    assert review.entry.hasFocus() and review.entry.selectedText() == ORIGINAL
    QTest.keyClicks(review.entry, NEW)
    assert review.entry.text() == review.model.index(0, 3).data() == NEW
    assert review.counter.text() == f"{len(NEW)} / 28"
    QTest.keyClick(review.entry, Qt.Key.Key_Return)
    assert review.table.hasFocus() and len(parent.calls) == 2
    QTest.keyClick(review.table, Qt.Key.Key_Tab)
    QTest.keyClick(review.entry, Qt.Key.Key_Tab)
    assert review.save.hasFocus()
    QTest.keyClick(review.save, Qt.Key.Key_Return)
    request = ("save_checkboxes", dict(path="Checked.pdf", changes=[], selections=[], texts=[EDIT]))
    assert parent.calls[-1] == request and not review.entry.isEnabled()
    parent.answer(dict(problem="The new text does not fit."))
    assert review.entry.text() == NEW and review.problem.isVisible() and review.save.isEnabled()
    review.save.click()
    assert parent.calls[-1] == request
    parent.answer(dict(changed=1))
    assert review.closed and not parent.edits
    assert all(NEW not in note and ORIGINAL not in note for note in parent.notices)


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("menus", [False, True])
def test_mixed_buttons_dropdowns_and_text_are_independent(parent, dark, menus):
    parent.dark = dark
    style(parent, dark)
    dlg = fields(parent, "Checkbox", "Text box", "Dropdown", "Radio button")
    dlg.resize(462, 410)
    assert not dlg.include_text.isChecked() and not dlg.include_dropdowns.isChecked()
    QTest.keyClick(dlg.query, Qt.Key.Key_Tab)
    QTest.keyClick(dlg.table, Qt.Key.Key_Tab)
    assert dlg.include_text.hasFocus()
    QTest.keyClick(dlg.include_text, Qt.Key.Key_Return)
    QTest.keyClick(dlg.include_text, Qt.Key.Key_Tab)
    assert dlg.include_dropdowns.hasFocus()
    if menus:
        QTest.keyClick(dlg.include_dropdowns, Qt.Key.Key_Space)
    QTest.qWait(15)
    assert dlg.width() <= 462 and dlg.height() <= 410
    for control in (dlg.include_dropdowns, dlg.include_text, dlg.review, dlg.go):
        assert control.isVisible() and control.width() >= control.sizeHint().width()
        assert dlg.rect().contains(control.geometry())
    assert dlg.include_text.geometry().right() < dlg.include_dropdowns.geometry().left()
    assert dlg.include_dropdowns.geometry().right() < dlg.review.geometry().left()
    QTest.keyClick(dlg.include_dropdowns, Qt.Key.Key_Tab)
    assert dlg.review.hasFocus() and dlg.review.text() == "Review form fields"
    QTest.keyClick(dlg.review, Qt.Key.Key_Return)
    review = respond(
        parent, entry(), boxes=[row()], groups=[group()], menus=[dropdown()] if menus else None
    )
    review.resize(590, 420)
    assert not review.entry.isVisible()
    review.check.click()
    review.table.selectRow(1)
    QTest.keyClick(review.combo, Qt.Key.Key_Down)
    if menus:
        review.table.selectRow(2)
        QTest.keyClick(review.combo, Qt.Key.Key_Down)
    review.table.selectRow(2 + int(menus))
    assert not review.check.isVisible() and not review.combo.isVisible()
    review.entry.setText(NEW)
    review.save.click()
    payload = dict(
        path="Checked.pdf",
        changes=[dict(name="Returned", before=False, checked=True)],
        selections=[dict(name="desk", before=WEST, selected=MAIN)],
        texts=[EDIT],
    )
    if menus:
        payload["dropdowns"] = [UPDATE]
    assert parent.calls[-1] == ("save_checkboxes", payload)
    parent.answer(dict(problem="Choose a new destination."))
    QTest.qWait(15)
    assert review.width() <= 590 and review.height() <= 420
    stack = (
        review.guidance,
        review.table,
        review.details,
        review.entry,
        review.status,
        review.problem,
        review.save,
    )
    for above, below in zip(stack, stack[1:]):
        assert above.geometry().bottom() < below.y()
    for control in (review.entry, review.counter, review.problem, review.save, review.cancel):
        assert control.isVisible() and review.rect().contains(control.geometry())
    assert review.guidance.height() >= review.guidance.heightForWidth(review.guidance.width())
    assert (
        review.table.viewport()
        .rect()
        .contains(review.table.visualRect(review.table.currentIndex()))
    )
    review.entry.setText(ORIGINAL)
    review.save.click()
    assert parent.calls[-1] == ("save_checkboxes", dict(payload, texts=[]))
    parent.answer(dict(changed=2 + int(menus)))
    assert review.closed


@pytest.mark.parametrize("menus", [False, True])
def test_dropdown_and_text_without_buttons_can_request_just_text(parent, menus):
    dlg = fields(parent, "Dropdown", "Text box")
    assert dlg.review.text() == "Review form choices"
    assert not dlg.include_dropdowns.isVisible()
    QTest.keyClick(dlg.query, Qt.Key.Key_T, Qt.KeyboardModifier.AltModifier)
    assert dlg.include_text.isChecked() and dlg.include_dropdowns.isVisible()
    assert not dlg.include_dropdowns.isChecked()
    dlg.include_dropdowns.setChecked(menus)
    dlg.review.click()
    respond(parent, entry(), menus=[dropdown()] if menus else None).reject()


@pytest.mark.parametrize(
    "value", ["", "  ", "(", ")", "\\", "A\nB", "\t", "\x7f", "é", "x" * 129, "A" * 32770]
)
def test_invalid_draft_blocks_all_rows_without_truncation(parent, value):
    start(parent, text=True)
    review = respond(parent, entry(limit=128), boxes=[row()])
    review.check.click()
    review.table.selectRow(1)
    review.entry.selectAll()
    if value:
        review.entry.insert(value)
    else:
        review.entry.clear()
    assert review.entry.text() == value and review.counter.text().endswith("/ 128")
    assert review.model.invalid[1] == review.status.text()
    review.table.selectRow(0)
    assert not review.save.isEnabled() and "row 2" in review.status.text()
    review.accept()
    assert len(parent.calls) == 1
    review.table.selectRow(1)
    assert review.entry.text() == value
    review.entry.setText("X" * 128)
    assert review.save.isEnabled() and not review.model.invalid


def test_prevent_only_trailing_space_changes_before_opening_the_picker(parent):
    start(parent, text=True)
    review = respond(parent, entry())
    for value in (ORIGINAL.rstrip(" "), ORIGINAL + " "):
        review.entry.setText(value)
        assert "trailing spaces" in review.status.text() and not review.save.isEnabled()
        review.accept()
        assert len(parent.calls) == 1
    review.entry.setText(ORIGINAL)
    assert not review.model.changed and not review.model.invalid
    review.entry.setText(ORIGINAL.lstrip(" "))
    assert review.save.isEnabled()


def test_required_initially_empty_optional_clear_and_stale_picker(parent, monkeypatch):
    start(parent, text=True)
    review = respond(parent, entry(value="", limit=1), entry(name="alt", required=False))
    assert "required" in review.status.text()
    review.table.selectRow(1)
    review.entry.clear()
    assert not review.save.isEnabled()
    review.table.selectRow(0)
    review.entry.setText("X")
    assert review.save.isEnabled()
    review.save.click()
    assert parent.calls[-1][1]["texts"] == [
        dict(name="borrower", before="", value="X"),
        dict(name="alt", before=ORIGINAL, value=""),
    ]
    parent.answer(dict(problem="Save cancelled."))

    def picker(*args, **kwargs):
        parent.model.epoch += 1
        return "Different.pdf", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    review.save.click()
    assert review.expired and not review.entry.isEnabled() and len(parent.calls) == 2


@pytest.mark.parametrize(
    "kind,readonly", [("Text box", True), ("Password", False), ("Signature", False)]
)
def test_no_text_opt_in_for_ineligible_fields(parent, kind, readonly):
    locate(parent)
    records = [field(kind=kind, read_only=readonly)]
    if kind != "Text box":
        records.append(field(name="safe", kind="Text box"))
    parent.answer(dict(fields=records, warnings=[]))
    dlg = parent.findChild(FormFields)
    wait(dlg.query.hasFocus)
    assert not dlg.include_text.isVisible() and not dlg.review.isVisible()


@pytest.mark.parametrize(
    "invalid",
    [
        dict(limit=0),
        dict(limit=True),
        dict(limit=129),
        dict(limit=3),
        dict(value=44),
        dict(value="    "),
        dict(value="a\tb"),
        dict(value="\x7f"),
        dict(value="\n"),
        dict(value="á"),
        dict(value="\\"),
        dict(value="()"),
        dict(default="private"),
        dict(index=4),
        dict(rect=[0, 0, 1, False]),
        dict(required=1),
    ],
)
def test_malformed_or_unsolicited_response(invalid):
    data = dict(boxes=[row()], groups=[], texts=[entry(**invalid)])
    with pytest.raises(ValueError):
        choices(data, 3, text=True)


def test_unrequested_fields_and_duplicate_identifiers_are_refused():
    valid = dict(boxes=[], groups=[], texts=[entry()])
    with pytest.raises(ValueError):
        choices(valid, 3, radio=True)
    for data in (
        dict(valid, boxes=[row(name="borrower")]),
        dict(valid, texts=None),
        dict(valid, texts=[entry(), entry()]),
        dict(boxes=[row()], groups=[]),
    ):
        with pytest.raises(ValueError):
            choices(data, 3, text=True)
