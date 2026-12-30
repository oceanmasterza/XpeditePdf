"""Synthetic worker replies only. No live PDF, desktop file picker or writes."""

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
from tests.test_form_dialog import field
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_radio_choices import MAIN, WEST
from tests.test_text_choice import app as app
from tests.test_text_choice import wait

REQUEST = ("inspect_checkboxes", dict(include_choices=True, include_dropdowns=True))
FIRST, SECOND = "Survey tripod", "Range pole"
UPDATE = dict(name="equipment", before=FIRST, selected=SECOND)


def dropdown(**override):
    data = dict(
        index=2,
        rect=[12, 48, 330, 74],
        name="equipment",
        label="Equipment type",
        required=True,
        selected=FIRST,
        options=[FIRST, SECOND, "Field case"],
    )
    data.update(override)
    return data


def reply(*menus):
    return dict(boxes=[], groups=[], dropdowns=list(menus))


def fields(parent, *kinds, readonly=False):
    locate(parent)
    assert parent.calls == [("form_fields", {})]
    rows = [
        field(name=f"field{i}", kind=kind, read_only=readonly and kind == "Dropdown")
        for i, kind in enumerate(kinds)
    ]
    parent.answer(dict(fields=rows, warnings=[]))
    dialog = parent.findChild(FormFields)
    wait(dialog.query.hasFocus)
    return dialog


def open_review(parent, data):
    assert parent.calls[-1] == REQUEST
    parent.answer(data)
    dialog = parent.findChild(Review)
    wait(dialog.table.hasFocus)
    assert dialog.windowTitle() == "Review form choices"
    assert "Static text elsewhere" in dialog.guidance.text()
    assert dialog.save.text() == "Save form copy"
    return dialog


@pytest.mark.parametrize("radio", [False, True])
def test_unchecked_mixed_review_preserves_original_inspect_and_save(parent, radio):
    kind = "Radio button" if radio else "Checkbox"
    dlg = fields(parent, "Dropdown", "Text box", kind)
    assert dlg.include_dropdowns.isVisible() and not dlg.include_dropdowns.isChecked()
    assert dlg.include_dropdowns.text() == "Include dropdowns"
    assert dlg.review.text() == ("Review form choices" if radio else "Review checkboxes")
    dlg.include_dropdowns.setFocus()
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        QTest.keyClick(dlg.include_dropdowns, key)
        assert dlg.include_dropdowns.isChecked() == (key == Qt.Key.Key_Return)
        assert dlg.isVisible() and len(parent.calls) == 1
    dlg.review.click()
    assert parent.calls[-1] == ("inspect_checkboxes", {"include_choices": True} if radio else {})
    parent.answer(dict(boxes=[], groups=[group()]) if radio else dict(boxes=[row()]))
    review = parent.findChild(Review)
    wait(review.table.hasFocus)
    assert "Static text" not in review.guidance.text()
    if radio:
        QTest.keyClick(review.combo, Qt.Key.Key_Down)
        payload = dict(changes=[], selections=[dict(name="desk", before=WEST, selected=MAIN)])
    else:
        review.check.click()
        payload = dict(changes=[dict(name="Returned", before=False, checked=True)])
    review.save.click()
    assert parent.calls[-1] == ("save_checkboxes", dict(path="Checked.pdf", **payload))
    parent.answer(dict(changed=1))


@pytest.mark.parametrize("dark", [False, True])
def test_mixed_opt_in_keyboard_changes_and_retry(parent, dark, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    parent.dark = dark
    style(parent, dark)
    dlg = fields(parent, "Checkbox", "Radio button", "Dropdown", "Text box")
    dlg.resize(462, 410)
    QTest.qWait(20)
    assert dlg.width() <= 462 and dlg.height() <= 410
    assert "Left" in dlg.details.toPlainText()
    for item in (dlg.include_dropdowns, dlg.review, dlg.go, dlg.close_button):
        assert item.isVisible() and item.width() >= item.sizeHint().width()
        assert dlg.rect().contains(item.geometry())
    for item in (dlg.query, dlg.table):
        QTest.keyClick(item, Qt.Key.Key_Tab)
    assert dlg.include_text.hasFocus() and not dlg.include_text.isChecked()
    QTest.keyClick(dlg.include_text, Qt.Key.Key_Tab)
    assert dlg.include_dropdowns.hasFocus()
    QTest.keyClick(dlg.include_dropdowns, Qt.Key.Key_Space)
    QTest.keyClick(dlg.include_dropdowns, Qt.Key.Key_Tab)
    assert dlg.review.hasFocus()
    QTest.keyClick(dlg.review, Qt.Key.Key_Return)
    review = open_review(parent, dict(boxes=[row()], groups=[group()], dropdowns=[dropdown()]))
    review.resize(590, 420)
    QTest.keyClick(review.table, Qt.Key.Key_Space)
    for kind in ("Radio button", "Dropdown"):
        review.table.setFocus()
        QTest.keyClick(review.table, Qt.Key.Key_Down)
        assert kind in review.details.toPlainText()
        assert kind in review.combo.accessibleDescription()
        QTest.keyClick(review.table, Qt.Key.Key_Tab)
        assert review.combo.hasFocus()
        QTest.keyClick(review.combo, Qt.Key.Key_Down)
    assert review.model.selections() == [dict(name="desk", before=WEST, selected=MAIN)]
    assert review.model.index(2, 1).data() == "3"
    assert review.model.index(2, 2).data() == FIRST
    assert review.model.index(2, 3).data() == SECOND
    assert "Required" in review.details.toPlainText()
    assert review.count.text() == "3 of 3 changed"
    QTest.keyClick(review.combo, Qt.Key.Key_Tab)
    assert review.save.hasFocus()
    QTest.keyClick(review.save, Qt.Key.Key_Return)
    expected = (
        "save_checkboxes",
        dict(
            path="Checked.pdf",
            changes=[dict(name="Returned", before=False, checked=True)],
            selections=[dict(name="desk", before=WEST, selected=MAIN)],
            dropdowns=[UPDATE],
        ),
    )
    assert parent.calls[-1] == expected
    review.pick(0)
    parent.answer(dict(problem="Choose another destination."))
    QTest.qWait(20)
    assert review.save.isEnabled() and review.model.changed == {0, 1, 2}
    assert review.combo.currentText() == SECOND
    assert review.width() <= 590 and review.height() <= 420
    stack = (
        review.guidance,
        review.table,
        review.details,
        review.combo,
        review.status,
        review.problem,
        review.save,
    )
    for above, below in zip(stack, stack[1:]):
        assert above.geometry().bottom() < below.y()
    selection = review.table.visualRect(review.table.currentIndex())
    assert review.table.viewport().rect().contains(selection)
    assert review.guidance.height() >= review.guidance.heightForWidth(review.guidance.width())
    for item in (review.combo, review.problem, review.guidance, review.save, review.cancel):
        assert item.isVisible() and review.rect().contains(item.geometry())
    review.save.click()
    assert parent.calls[-1] == expected
    parent.answer(dict(changed=3))
    assert not review.isVisible() and parent.notices[-1].startswith("Saved 3 form changes.")
    assert not parent.edits


@pytest.mark.parametrize("others", [(), ("Text box",)])
def test_dropdown_only_preserves_location_and_sends_empty_button_lists(parent, others):
    dlg = fields(parent, "Dropdown", *others)
    assert not dlg.include_dropdowns.isVisible()
    assert dlg.review.isVisible() and dlg.review.text() == "Review form choices"
    assert dlg.location.isVisible()
    dlg.review.click()
    menu = dropdown()
    review = open_review(parent, reply(menu))
    menu["options"][1] = "Changed after inspection"
    menu["rect"][0] = 0
    QTest.keyClick(review.table, Qt.Key.Key_Space)
    assert review.combo.view().isVisible()
    QTest.keyClick(review.combo.view(), Qt.Key.Key_Escape)
    assert not review.model.changed
    QTest.keyClick(review.combo, Qt.Key.Key_Down)
    assert "12.0 pt" in review.details.toPlainText()
    assert review.combo.currentText() == SECOND
    QTest.keyClick(review.combo, Qt.Key.Key_Up)
    assert not review.save.isEnabled()
    QTest.keyClick(review.combo, Qt.Key.Key_Down)
    review.save.click()
    assert parent.calls[-1] == (
        "save_checkboxes",
        dict(path="Checked.pdf", changes=[], selections=[], dropdowns=[UPDATE]),
    )
    parent.answer(dict(changed=1))


@pytest.mark.parametrize("readonly,other", [(True, "Text box"), (False, "Signature")])
def test_no_review_of_read_only_or_unsupported_forms(parent, readonly, other):
    dlg = fields(parent, "Dropdown", other, readonly=readonly)
    assert not dlg.review.isVisible() and not dlg.include_dropdowns.isVisible()
    dlg.inspect()
    assert len(parent.calls) == 1


def test_opt_in_box_only_change_and_stale_picker(parent, monkeypatch):
    start(parent, dropdowns=True)
    review = open_review(parent, dict(boxes=[row()], groups=[], dropdowns=[dropdown()]))
    review.check.click()
    review.save.click()
    assert parent.calls[-1] == (
        "save_checkboxes",
        dict(
            path="Checked.pdf",
            selections=[],
            dropdowns=[],
            changes=[dict(name="Returned", before=False, checked=True)],
        ),
    )
    parent.answer(dict(problem="Save cancelled."))

    def picker(*args, **kwargs):
        parent.model.epoch += 1
        return "Other.pdf", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    review.save.click()
    assert review.expired and len(parent.calls) == 2


@pytest.mark.parametrize(
    "change",
    [
        {"selected": "survey tripod"},
        {"selected": None},
        {"selected": []},
        {"index": 3},
        {"name": " bad"},
        {"label": None},
        {"required": 1},
        {"rect": [10, 8, 1, 20]},
        {"extra": "unexpected"},
        {"options": "string"},
        {"options": [FIRST]},
        {"options": [FIRST] + [str(i) for i in range(128)]},
        *[
            {"options": [FIRST, value]}
            for value in (
                "",
                "A" * 65,
                " é",
                "été",
                " A",
                "A ",
                "A\tB",
                "A\x7f",
                None,
                [],
                FIRST,
                FIRST.upper(),
            )
        ],
    ],
)
def test_invalid_menu_refused_even_with_valid_controls(change):
    with pytest.raises(ValueError):
        choices(
            dict(boxes=[row()], groups=[group()], dropdowns=[dropdown(**change)]), 3, dropdowns=True
        )


def test_strict_envelope_names_and_cumulative_option_limit():
    data = reply(dropdown())
    for bad in (
        dict(boxes=[]),
        dict(boxes=[], groups=[]),
        reply(),
        dict(data, dropdowns=None),
        dict(data, boxes=[row(name="equipment")]),
        dict(data, groups=[group("equipment")]),
        reply(dropdown(), dropdown()),
    ):
        with pytest.raises(ValueError):
            choices(bad, 3, dropdowns=True)
    with pytest.raises(ValueError):
        choices(data, 3, radio=True)
    names = ["Off", "X" * 64] + [str(i) for i in range(126)]
    batch = reply(*(dropdown(name=str(i), options=names, selected="Off") for i in range(128)))
    assert len(choices(batch, 3, dropdowns=True)) == 128
    batch["dropdowns"][0]["options"] = names[:-1]
    batch["dropdowns"].append(dropdown(options=[FIRST, SECOND]))
    with pytest.raises(ValueError):
        choices(batch, 3, dropdowns=True)
