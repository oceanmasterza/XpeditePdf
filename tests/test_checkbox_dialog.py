"""Exercise checkbox copies through real forms, threads and the desktop UI."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAccessible, QAccessibleActionInterface
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from apps.checkboxes import Review, choices, start
from apps.form_fields import FormFields
from apps.theme import style
from apps.window import Window
from benchmarks.equipment import sheet
from tests.test_checkboxes import field_states, pixels
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_radio_choices import MAIN, WEST, radio_states, workshop
from tests.test_text_choice import Host, Signals, wait
from tests.test_text_choice import app as app


class Wire(Signals):
    progress = Signal(int, int)


@pytest.fixture
def parent(app, monkeypatch):
    win = Host()
    win.state.update(count=3, can_copy=True, has_forms=True, reason="Read only")
    win.bridge = Wire(win)
    win.active = True
    win.navigation = SimpleNamespace(active=lambda: win.active)
    win.flow = None
    win.key = (5, win.index, 1.2, 1)
    win.cancelling = False
    style(win, False)
    win.show()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: ("Checked.pdf", ""))
    yield win
    for dlg in win.findChildren(Review):
        dlg.pending = dlg.stopping = False
        dlg.model.changed.clear()
        dlg.reject()
    win.close()
    win.deleteLater()
    QTest.qWait(10)


def row(**changes):
    item = dict(
        name="Returned",
        label="Item returned",
        index=1,
        rect=[34, 317, 52, 335],
        checked=False,
        required=True,
    )
    item.update(changes)
    return item


def review(parent):
    start(parent)
    assert parent.calls == [("inspect_checkboxes", {})]
    parent.answer({"boxes": [row(), row(name="Box", label="Box available", checked=True)]})
    dlg = parent.findChild(Review)
    wait(lambda: dlg.isVisible() and dlg.table.hasFocus())
    return dlg


@pytest.mark.parametrize(
    "data",
    [
        None,
        {},
        {"boxes": []},
        {"boxes": [row(), row()]},
        {"boxes": [row(checked=1)]},
        {"boxes": [row(index=3)]},
        {"boxes": [row(required=0)]},
        {"boxes": [row(name="")]},
        {"boxes": [row(name=" Name")]},
        {"boxes": [row(value="private")]},
        {"boxes": [row(name="ab\x00cd")]},
        {"boxes": [row(rect=[5, 5, 0, 0])]},
        {"boxes": [row()], "other": 1},
    ],
)
def test_reject_ambiguous_or_malformed_review(data):
    with pytest.raises(ValueError):
        choices(data, 3)


@pytest.mark.parametrize(
    "change", ["cancelled", "stale", "inactive", "copy", "revision", "invalid"]
)
def test_delayed_review_never_targets_a_different_view(parent, change):
    start(parent)
    if change == "cancelled":
        parent.cancelling = True
    elif change == "stale":
        parent.model.epoch += 1
    elif change == "inactive":
        parent.active = False
    elif change == "copy":
        parent.state["can_copy"] = False
    elif change == "revision":
        parent.state["revision"] += 1
    parent.answer({"boxes": [row()]} if change != "invalid" else {})
    assert not parent.findChild(Review)


def test_accessible_toggle_matches_the_form_draft(parent):
    dlg = review(parent)
    action = QAccessible.queryAccessibleInterface(dlg.check).actionInterface()
    action.doAction(QAccessibleActionInterface.toggleAction())
    assert dlg.check.isChecked() and dlg.save.isEnabled()
    assert dlg.model.state(0) is True
    assert dlg.model.index(0, 3).data() == "Checked"
    action.doAction(QAccessibleActionInterface.toggleAction())
    assert not dlg.check.isChecked() and not dlg.model.changed
    assert not dlg.save.isEnabled()
    dlg.reject()


def test_temporary_choices_and_keyboard_discard(parent, monkeypatch):
    dlg = review(parent)
    assert not dlg.save.isEnabled() and not dlg.check.isChecked()
    assert "Required" in dlg.details.toPlainText()
    QTest.keyClick(dlg.table, Qt.Key.Key_Space)
    assert dlg.check.isChecked() and dlg.save.isEnabled()
    assert dlg.model.index(0, 2).data() == "Empty"
    assert dlg.model.index(0, 3).data() == "Checked"
    dlg.check.click()
    assert not dlg.check.isChecked() and not dlg.save.isEnabled()
    QTest.keyClick(dlg.table, Qt.Key.Key_Down)
    assert dlg.check.isChecked()
    dlg.check.click()
    assert dlg.model.changes() == [dict(name="Box", before=True, checked=False)]
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Cancel)
    dlg.close()
    assert dlg.isVisible() and dlg.save.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Discard)
    QTest.keyClick(dlg.table, Qt.Key.Key_Escape)
    assert not dlg.isVisible() and not parent.edits and len(parent.calls) == 1


@pytest.mark.parametrize("why", ["epoch", "tab", "permission", "cancel", "other", "onclose"])
def test_recheck_identity_after_file_picker(parent, monkeypatch, why):
    dlg = review(parent)
    dlg.check.click()

    def picker(*a, **kw):
        if why == "epoch":
            parent.model.epoch += 1
        if why == "tab":
            parent.active = False
        if why == "permission":
            parent.state["can_copy"] = False
        if why == "other":
            parent.path = "different.pdf"
        if why == "onclose":
            parent.bridge.fatal.emit("stopped")
        return ("" if why == "cancel" else "test.pdf", "")

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    dlg.save.click()
    assert len(parent.calls) == 1 and not parent.edits
    assert dlg.save.isEnabled() == (why == "cancel")


@pytest.mark.parametrize(
    "result",
    [
        "cancel",
        "late",
        "success",
        "unexpected",
        "bad_count",
        "wrong",
        "error",
        "fatal",
        "retry",
        "stale",
    ],
)
def test_save_progress_cancellation_and_terminal_reply(parent, result):
    dlg = review(parent)
    dlg.check.click()
    dlg.save.click()
    assert parent.calls[-1] == (
        "save_checkboxes",
        {"path": "Checked.pdf", "changes": [dict(name="Returned", before=False, checked=True)]},
    )
    assert dlg.pending and not dlg.save.isEnabled() and not dlg.table.isEnabled()
    parent.bridge.progress.emit(2, 5)
    assert "2 / 5" in dlg.status.text()
    dlg.toggle()
    dlg.accept()
    assert dlg.model.state(0) and len(parent.calls) == 2
    if result in ("cancel", "late"):
        dlg.close()
        dlg.reject()
        assert parent.cancelled == 1 and dlg.isVisible() and not dlg.cancel.isEnabled()
        if result == "cancel":
            parent.answer(dict(problem="Save cancelled."))
    if result == "fatal":
        parent.bridge.fatal.emit("stopped")
    if result == "error":
        parent.busy = False
        parent.bridge.failed.emit("interrupted")
    if result == "unexpected":
        parent.answer({})
    if result == "bad_count":
        parent.answer(dict(changed=2))
    if result == "wrong":
        parent.answer(dict(changed=True))
    if result == "stale":
        parent.model.epoch += 1
        parent.answer(dict(changed=1))
    if result == "retry":
        parent.answer(dict(problem="<b>Choose a new name</b>"))
        assert dlg.problem.isReadOnly()
        assert dlg.problem.toPlainText() == "<b>Choose a new name</b>"
        dlg.save.click()
    if result in ("retry", "success", "late"):
        parent.answer(dict(changed=1))
        assert parent.notices[-1].startswith("Saved 1 checkbox change.")
        assert not dlg.isVisible()
    else:
        assert dlg.isVisible() and dlg.check.isChecked() and not dlg.pending
        assert not any("Saved" in msg for msg in parent.notices)
        assert dlg.save.isEnabled() == (result in ("cancel", "error"))
    assert not parent.edits


@pytest.mark.parametrize("editor", [True, False])
@pytest.mark.parametrize("radio", [False, True])
def test_window_form_to_real_checked_copy(app, editor, radio, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source = tmp_path / "Checklist.pdf"
    owned = sheet(flat=not radio)
    source.write_bytes(owned)
    target = tmp_path / ("Checklist - filled.pdf" if radio else "Checklist - checked.pdf")
    existing = tmp_path / "Taken.pdf"
    existing.write_bytes(b"leave alone")
    destinations = iter((existing, target))
    win = Window(editor=editor)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)

    def picker(parent, title, filename, *args, **kwargs):
        assert isinstance(parent, Review) and title == (
            "Save form copy" if radio else "Save checked copy"
        )
        assert Path(filename) == target
        return str(next(destinations)), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)

    def settle():
        wait(lambda: win.bridge.dead or errors or (not win.busy and win.ready))
        assert not errors and not win.bridge.dead, errors

    try:
        win.show()
        win.open_file(source)
        settle()
        win.form_fields.click()
        settle()
        fields = win.findChild(FormFields)
        assert fields.review.isVisible()
        fields.review.click()
        settle()
        dlg = win.findChild(Review)
        assert dlg and dlg.isVisible() and dlg.model.rowCount() == 3 + int(radio), (
            win.note.toolTip()
        )
        dlg.check.click()
        if radio:
            dlg.table.selectRow(3)
            assert dlg.combo.isVisible() and not dlg.check.isVisible()
            assert dlg.combo.currentText() == WEST
            dlg.combo.setFocus()
            QTest.keyClick(dlg.combo, Qt.Key.Key_Down)
            assert dlg.combo.currentText() == MAIN
            assert dlg.model.selections() == [dict(name="desk", before=WEST, selected=MAIN)]
            assert dlg.model.index(3, 2).data() == WEST and dlg.model.index(3, 3).data() == MAIN
            assert "260.0 pt" in dlg.details.toPlainText()
        else:
            dlg.table.selectRow(2)
            dlg.check.click()
        changed = {0, 2 + int(radio)}
        assert dlg.model.changed == changed
        if directory := os.environ.get("CHECKBOX_CAPTURE"):
            QTest.qWait(50)
            assert dlg.grab().save(str(Path(directory) / f"checkbox-{editor}-{radio}.png"))
        dlg.save.click()
        settle()
        assert existing.read_bytes() == b"leave alone" and not target.exists()
        assert dlg.model.changed == changed and dlg.save.isEnabled(), dlg.status.text()
        dlg.save.click()
        settle()
        kind = "form" if radio else "checkbox"
        assert f"Saved 2 {kind} changes." in win.note.toolTip(), win.note.toolTip()
        assert target.exists() and Path(win.path) == source and not win.state["dirty"]
        assert not win.save_button.isEnabled() and not win.switch.isEnabled()
        if radio:
            assert pixels(target.read_bytes()) == pixels(workshop(case=False))
            assert radio_states(owned) == [True, False] and radio_states(target.read_bytes()) == [
                False,
                True,
            ]
        else:
            assert pixels(target.read_bytes()) == pixels(
                sheet(flat=True, case=False, returned=True)
            )
            assert field_states(target.read_bytes()) == field_states(
                sheet(flat=True, case=False, returned=True)
            )
        assert source.read_bytes() == owned and not list(tmp_path.rglob("*.dpapi"))
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_return_uses_only_the_focused_button_and_wraps_long_problems(parent, key):
    dlg = review(parent)
    QTest.keyClick(dlg.table, Qt.Key.Key_Space)
    QTest.keyClick(dlg.table, key)
    assert dlg.save.isEnabled() and len(parent.calls) == 1
    QTest.keyClick(dlg.table, Qt.Key.Key_Tab)
    assert dlg.check.hasFocus()
    QTest.keyClick(dlg.check, Qt.Key.Key_Tab)
    assert dlg.save.hasFocus()
    QTest.keyClick(dlg.save, key)
    assert parent.calls[-1][0] == "save_checkboxes" and dlg.pending
    width = dlg.width()
    parent.answer(dict(problem="x" * 700))
    wait(lambda: dlg.problem.isVisible())
    QTest.qWait(20)
    assert dlg.width() == width and dlg.problem.toPlainText() == "x" * 500
    assert dlg.rect().contains(dlg.save.geometry())
    dlg.save.click()
    assert not dlg.problem.isVisible()
    parent.answer(dict(changed=1))


def test_return_on_review_does_not_navigate(parent):
    from apps.form_fields import start as locate

    parent.moves = []
    parent.goto = lambda *a, **kw: parent.moves.append(a)
    parent.match_controls = lambda: None
    locate(parent)
    item = row()
    del item["checked"]
    parent.answer(dict(fields=[dict(item, kind="Checkbox", read_only=False)], warnings=[]))
    dlg = parent.findChild(FormFields)
    wait(dlg.query.hasFocus)
    QTest.keyClick(dlg.query, Qt.Key.Key_Tab)
    QTest.keyClick(dlg.table, Qt.Key.Key_Tab)
    assert dlg.review.hasFocus()
    QTest.keyClick(dlg.review, Qt.Key.Key_Return)
    assert not parent.moves and parent.calls[-1][0] == "inspect_checkboxes"
    parent.answer(dict(boxes=[row()]))
    assert parent.findChild(Review).isVisible()


@pytest.mark.parametrize("resolution", ["cancel", "discard", "reply", "success"])
def test_dismiss_only_after_grace_period_keeps_job_exclusive(parent, resolution):
    dlg = review(parent)
    dlg.check.click()
    dlg.save.click()
    dlg.cancel.click()
    assert dlg.grace.interval() == 10_000 and dlg.grace.isActive()
    assert not dlg.cancel.isEnabled()
    dlg.grace.start(10)
    wait(dlg.cancel.isEnabled)
    assert not dlg.save.isEnabled() and parent.busy

    dlg.cancel.click()
    prompt = dlg.dismissal
    wait(prompt.isVisible)
    b = QMessageBox.StandardButton
    assert prompt.defaultButton() == prompt.button(b.Cancel)
    if resolution == "reply":
        parent.answer(dict(problem="Cancelled"))
    elif resolution == "success":
        parent.answer(dict(changed=1))
    else:
        prompt.button(b.Cancel if resolution == "cancel" else b.Discard).click()
    assert dlg.dismissal is None
    if resolution == "success":
        assert dlg.closed and parent.notices[-1].startswith("Saved 1")
        QTest.qWait(25)
    elif resolution == "discard":
        assert not dlg.isVisible() and parent.busy
        QTest.qWait(12)
        parent.answer(dict(changed=1))
        assert "after dismissal" in parent.notices[-1]
    else:
        assert dlg.isVisible()
        if resolution == "cancel":
            assert parent.busy
            parent.answer(dict(problem="Cancelled"))
        assert dlg.save.isEnabled() and dlg.model.changed == {0}
    assert not parent.busy and not parent.edits and parent.cancelled == 1


def group(name="desk"):
    return dict(
        name=name,
        label="Return desk",
        required=True,
        selected=WEST,
        options=[
            dict(choice=WEST, index=0, rect=[12, 42, 33, 63]),
            dict(choice=MAIN, index=1, rect=[20, 42, 41, 63]),
        ],
    )


@pytest.mark.parametrize(
    "issue",
    [
        "bad",
        "empty",
        "duplicate",
        "case",
        "missing",
        "state",
        "bad_type",
        "page",
        "extra",
        "overlap",
        "invalid",
        "blank",
        "shared",
    ],
)
def test_ambiguous_group_reply_is_refused(issue):
    data = dict(boxes=[], groups=[group()])
    first = data["groups"][0]
    options = first["options"]
    if issue == "bad":
        data["groups"] = [None]
    if issue == "empty":
        first["options"] = []
    if issue == "duplicate":
        options[1]["choice"] = WEST
    if issue == "case":
        options[1]["choice"] = WEST.lower()
    if issue == "missing":
        del first["selected"]
    if issue == "state":
        first["selected"] = "unknown"
    if issue == "bad_type":
        first["required"] = 1
    if issue == "page":
        options[0]["index"] = 2
    if issue == "extra":
        options[0]["caption"] = "ignore"
    if issue == "overlap":
        data["boxes"] = [row(name="desk")]
    if issue == "invalid":
        options[1]["choice"] = "Off"
    if issue == "blank":
        options[1]["choice"] = ""
    if issue == "shared":
        data["groups"].append(group())
    with pytest.raises(ValueError):
        choices(data, 2, radio=True)


def test_choice_index_change_without_activation_updates_only_selected_row(parent):
    start(parent, radio=True)
    parent.answer(dict(boxes=[], groups=[group("Primary"), group("Secondary")]))
    dlg = parent.findChild(Review)
    wait(dlg.table.hasFocus)
    dlg.combo.setCurrentIndex(1)
    assert dlg.combo.currentText() == MAIN
    assert dlg.model.state(0) == MAIN and dlg.model.changed == {0}
    assert dlg.save.isEnabled()
    dlg.table.selectRow(1)
    assert dlg.combo.currentText() == WEST and dlg.model.changed == {0}
    dlg.table.selectRow(0)
    assert dlg.combo.currentText() == MAIN and dlg.model.changed == {0}
    dlg.combo.setCurrentIndex(0)
    assert not dlg.model.changed and not dlg.save.isEnabled()
    dlg.reject()


def test_repeated_group_labels_show_keys_and_track_distinct_choices(parent):
    start(parent, radio=True)
    assert parent.calls == [("inspect_checkboxes", dict(include_choices=True))]
    parent.answer(dict(boxes=[], groups=[group("Primary"), group("Secondary")]))
    dlg = parent.findChild(Review)
    wait(dlg.table.hasFocus)
    assert dlg.model.rowCount() == 2
    for index, key in enumerate(("Primary", "Secondary")):
        assert key in dlg.model.index(index, 0).data(Qt.ItemDataRole.AccessibleTextRole)
    dlg.table.selectRow(1)
    dlg.combo.setFocus()
    QTest.keyClick(dlg.combo, Qt.Key.Key_Down)
    assert dlg.model.changed == {1} and dlg.model.index(1, 1).data() == "2"
    assert dlg.model.state(0) == WEST
    dlg.table.selectRow(0)
    assert dlg.combo.currentText() == WEST
    dlg.table.selectRow(1)
    assert dlg.combo.currentText() == MAIN
    QTest.keyClick(dlg.combo, Qt.Key.Key_Up)
    assert not dlg.model.changed and not dlg.save.isEnabled()
    assert dlg.model.index(1, 1).data() == "1"
    dlg.reject()


@pytest.mark.parametrize("change", ["document", "revision", "path", "count"])
def test_suspended_review_never_rebinds_another_document(parent, change, monkeypatch):
    parent.form_review = None
    parent.form_fields = parent
    parent.controls = lambda: None
    parent.toggle_editor = lambda: None
    dlg = review(parent)
    dlg.check.click()
    dlg.handoff.click()
    assert parent.form_review is dlg and not dlg.isVisible()
    if change == "document":
        parent.state = dict(parent.state)
    elif change == "path":
        parent.path = "another.pdf"
    else:
        parent.state[change] += 1
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: pytest.fail("unexpected save"))
    start(parent)
    assert dlg.expired and dlg.isVisible()
    assert not dlg.save.isEnabled() and not dlg.handoff.isEnabled()
    dlg.accept()
    assert len(parent.calls) == 1
