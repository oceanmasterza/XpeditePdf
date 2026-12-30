"""Actual document processes via the opted-in Reader and Editor form panels."""

import os
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from apps.checkboxes import Review
from apps.form_fields import FormFields
from apps.theme import style
from apps.window import Window
from benchmarks.equipment import sheet
from tests.test_checkboxes import pixels
from tests.test_dropdown_fields import field, shipping
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_radio_choices import MAIN, radio_states
from tests.test_text_choice import app as app
from tests.test_text_choice import wait


def field_states(data):
    with closing(PdfReader(BytesIO(data), strict=True)) as reader:
        return {name: obj["/V"] for name, obj in reader.get_fields().items()}


@pytest.mark.parametrize("mixed", [True, False])
@pytest.mark.parametrize("editor", [False, True])
def test_real_choice_copy_preserves_draft_and_static_fields(
    app, monkeypatch, tmp_path, mixed, editor
):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    src = tmp_path / "Loan.pdf"
    original = sheet() if mixed else shipping(angle=270)
    src.write_bytes(original)
    target = tmp_path / "Loan - filled.pdf"
    conflict = tmp_path / "Taken.pdf"
    conflict.write_bytes(b"keep me")
    answers = iter(["", str(conflict), str(target)])
    win = Window(editor=editor)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    style(win, editor)
    win.dark = editor
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)

    def dialog(parent, title, name, *args, **kwargs):
        assert isinstance(parent, Review) and title == "Save form copy"
        assert Path(name) == target
        return next(answers), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", dialog)

    def settle():
        wait(lambda: win.bridge.dead or errors or (not win.busy and win.ready))
        assert not errors and not win.bridge.dead, errors

    def capture(widget, stage):
        if folder := os.environ.get("DROPDOWN_CAPTURE"):
            QTest.qWait(40)
            assert widget.grab().save(str(Path(folder) / f"{stage}-{mixed}-{editor}.png"))

    try:
        win.show()
        win.open_file(src)
        settle()
        win.form_fields.click()
        settle()
        fields = win.findChild(FormFields)
        assert fields and fields.review.isVisible()
        assert fields.include_dropdowns.isVisible() == mixed
        if mixed:
            assert not fields.include_dropdowns.isChecked()
            fields.include_dropdowns.setFocus()
            QTest.keyClick(fields.include_dropdowns, Qt.Key.Key_Space)
            assert fields.include_dropdowns.isChecked()
        capture(fields, "fields")
        fields.review.click()
        settle()
        review = win.findChild(Review)
        assert review and review.isVisible() and review.dropdowns, win.note.toolTip()
        assert review.model.rowCount() == (5 if mixed else 1)
        if mixed:
            review.check.click()
            review.table.selectRow(3)
            QTest.keyClick(review.combo, Qt.Key.Key_Down)
            assert review.combo.currentText() == MAIN
            review.table.selectRow(4)
        assert review.combo.isVisible()
        assert review.combo.currentText() == ("Survey tripod" if mixed else "West pier")
        assert "Dropdown" in review.details.toPlainText()
        review.combo.setFocus()
        QTest.keyClick(review.combo, Qt.Key.Key_Down if mixed else Qt.Key.Key_End)
        assert review.combo.currentText() == ("Range pole" if mixed else "Dock A")
        expected = {0, 3, 4} if mixed else {0}
        capture(review, "review")
        for attempt in range(2):
            review.save.click()
            settle()
            assert (
                review.isVisible() and review.model.changed == expected and review.save.isEnabled()
            )
            assert conflict.read_bytes() == b"keep me" and not target.exists()
            assert review.problem.isVisible() == bool(attempt)
        review.save.click()
        settle()
        assert target.is_file(), win.note.toolTip()
        latest = target.read_bytes()
        if mixed:
            before, after = field_states(original), field_states(latest)
            assert before["equipment"] == "Survey tripod" and after["equipment"] == "Range pole"
            assert after["desk"] == "/" + MAIN and before["desk"] != after["desk"]
            assert {k for k in before if before[k] != after[k]} == {
                "desk",
                "equipment",
                "case_included",
            }
            assert radio_states(latest) == [False, True]
        else:
            assert field(latest, "Dock A", True) == field(original, "West pier", True)
            assert pixels(latest) == pixels(shipping("Dock A", angle=270))
        assert Path(win.path) == src and not win.state["dirty"]
        assert not win.switch.isEnabled() and not win.save_button.isEnabled()
        assert src.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()


@pytest.mark.parametrize("unit", ["8", "0.04"])
@pytest.mark.parametrize("turn", [0, 90])
def test_limit_rendered_dropdown_size_before_sampling(tmp_path, monkeypatch, unit, turn):
    from threading import Event

    from core import checkboxes
    from core.engine import Session
    from tests.test_dropdown_fields import PORT, inspect, save

    def scale(doc, ref, normal):
        doc.xref_set_key(doc.page_xref(0), "UserUnit", unit)

    source = tmp_path / "Scaled.pdf"
    original = shipping(angle=turn, fault=scale)
    source.write_bytes(original)
    monkeypatch.setattr(checkboxes, "_pixels", lambda *_: pytest.fail("Unexpected raster request"))
    with closing(Session(source)) as session:
        with pytest.raises(ValueError):
            inspect(session)
        with pytest.raises(ValueError):
            save(session, tmp_path / "Changed.pdf", PORT, cancel=Event())
    assert source.read_bytes() == original and not (tmp_path / "Changed.pdf").exists()
