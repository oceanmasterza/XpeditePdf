"""Single-line fields through two real windows, worker processes and PDFium."""

import os
from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Event

import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QMessageBox
from reportlab.pdfbase.pdfdoc import PDFString
from reportlab.pdfgen.canvas import Canvas

from apps.checkboxes import Review
from apps.form_fields import FormFields
from apps.theme import style
from apps.window import Window
from benchmarks.equipment import sheet
from core import checkboxes as cb
from core.engine import Session
from tests.frozen_checkboxes import verify_copy
from tests.test_checkboxes import pixels
from tests.test_dropdown_flow import field_states
from tests.test_form_text_fields import equipment
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_radio_choices import MAIN, radio_states
from tests.test_text_choice import app as app
from tests.test_text_choice import wait


@pytest.mark.parametrize(
    "before,after", [("Sam Rivera", "Sam Rivera "), ("Sam Rivera ", "Sam Rivera")]
)
def test_trailing_spaces_only_refused_before_staging(tmp_path, before, after):
    source = tmp_path / "Loan.pdf"
    dest = tmp_path / "Changed.pdf"
    original = equipment(before)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        with pytest.raises(ValueError, match="trailing spaces"):
            cb.save(
                session,
                Event(),
                None,
                path=dest,
                changes=[],
                selections=[],
                texts=[dict(name="borrower", before=before, value=after)],
            )
    assert not dest.exists() and source.read_bytes() == original


@pytest.mark.parametrize("mixed", [True, False])
@pytest.mark.parametrize("editor", [True, False])
def test_text_copy_roundtrip(tmp_path, app, monkeypatch, mixed, editor):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source = tmp_path / "Loan.pdf"
    original = sheet()
    source.write_bytes(original)
    dest = tmp_path / "Loan - filled.pdf"
    taken = tmp_path / "Taken.pdf"
    taken.write_bytes(b"untouched")
    picks = iter(["", str(taken), str(dest)])
    window = Window(editor=editor)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    style(window, editor)
    window.dark = editor
    errors = []
    monkeypatch.setattr(window, "show_error", errors.append)

    def dialog(parent, title, name, *args, **kwargs):
        assert isinstance(parent, Review) and title == "Save form copy"
        assert Path(name) == dest
        return next(picks), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", dialog)

    def settle():
        wait(lambda: window.bridge.dead or errors or (window.ready and not window.busy))
        assert not errors and not window.bridge.dead, errors

    def capture(widget, stage):
        if folder := os.environ.get("TEXT_FIELD_CAPTURE"):
            QTest.qWait(40)
            assert widget.grab().save(str(Path(folder) / f"{stage}-{mixed}-{editor}.png"))

    try:
        window.show()
        window.open_file(source)
        settle()
        window.form_fields.click()
        settle()
        fields = window.findChild(FormFields)
        assert fields and fields.include_text.isVisible()
        assert not fields.include_text.isChecked()
        assert not fields.include_dropdowns.isChecked()
        if mixed:
            fields.include_dropdowns.click()
        fields.include_text.setFocus()
        QTest.keyClick(fields.include_text, Qt.Key.Key_Space)
        assert fields.include_text.isChecked() and fields.review.text() == "Review form fields"
        capture(fields, "locator")
        fields.review.click()
        settle()
        review = window.findChild(Review)
        assert review and review.isVisible(), window.note.toolTip()
        assert review.include_text and review.dropdowns == mixed
        assert review.model.rowCount() == (6 if mixed else 5)
        assert "HW-0018" not in repr(review.model.rows)
        if mixed:
            review.check.click()
            review.table.selectRow(3)
            QTest.keyClick(review.combo, Qt.Key.Key_Down)
            assert review.combo.currentText() == MAIN
            review.table.selectRow(4)
            QTest.keyClick(review.combo, Qt.Key.Key_Down)
            assert review.combo.currentText() == "Range pole"
        row = review.model.rowCount() - 1
        review.table.selectRow(row)
        review.table.setFocus()
        QTest.keyClick(review.table, Qt.Key.Key_Space)
        assert review.entry.isVisible() and review.entry.selectedText() == "Sam Rivera"
        QTest.keyClick(review.entry, Qt.Key.Key_Backspace)
        assert not review.save.isEnabled() and not review.entry.text()
        assert "required" in review.status.text().lower()
        QTest.keyClicks(review.entry, "Morgan Lee")
        assert review.entry.text() == "Morgan Lee" and review.counter.text() == "10 / 28"
        expected = {0, 3, 4, 5} if mixed else {4}
        assert review.model.changed == expected
        capture(review, "draft")
        bar = window.paper.verticalScrollBar()
        bar.setValue(80)

        def position():
            return window.bridge, window.state, window.index, window.zoom, bar.value()

        initial = position()
        review.handoff.click()
        app.processEvents()
        assert position() == initial and window.editor != editor
        assert not review.isVisible() and window.form_review is review
        assert window.has_changes and not window.state["dirty"]
        assert window.switch.isEnabled() and not window.save_button.isEnabled()
        assert window.edit_tools.isHidden() and window.form_fields.text() == "Resume form"
        prompts = []

        def cancel(*args):
            prompts.append(args)
            return QMessageBox.StandardButton.Cancel

        monkeypatch.setattr(QMessageBox, "question", cancel)
        assert not window.close()
        window.open_file(taken)
        assert len(prompts) == 2 and window.path == source
        assert all(args[-1] == QMessageBox.StandardButton.Cancel for args in prompts)
        bar.setValue(0)
        window.switch.click()
        assert window.editor == editor
        window.form_fields.click()
        assert review.isVisible() and review.table.currentIndex().row() == row
        assert review.model.changed == expected and review.entry.text() == "Morgan Lee"
        for attempt in range(2):
            review.save.click()
            settle()
            assert review.entry.text() == "Morgan Lee" and review.save.isEnabled()
            assert review.problem.isVisible() == bool(attempt)
            assert review.model.changed == expected and not dest.exists()
            assert taken.read_bytes() == b"untouched"
        capture(review, "retry")
        review.save.click()
        settle()
        assert dest.is_file(), window.note.toolTip()
        assert not window.has_changes and window.form_review is None
        assert window.form_fields.text() == "Form fields"
        data = dest.read_bytes()
        if mixed:
            verify_copy(original, data, radio=True, dropdown=True, text=True)
        else:
            reference = equipment("Morgan Lee", default="Sam Rivera")
            assert field_states(data) == field_states(reference)
            assert pixels(data) == pixels(reference)
        assert radio_states(data) == [not mixed, mixed]
        with closing(PdfReader(BytesIO(data), strict=True)) as reader:
            fields = reader.get_fields()
            assert fields["borrower"]["/V"] == "Morgan Lee"
            assert fields["borrower"]["/DV"] == "Sam Rivera"
            assert fields["record"]["/V"] == "HW-0018" and fields["record"]["/Ff"] == 1
            assert fields["equipment"]["/DV"] == "Survey tripod"
        assert Path(window.path) == source and not window.state["dirty"]
        assert not window.save_button.isEnabled() and not window.switch.isEnabled()
        assert source.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))
        assert not list(tmp_path.rglob(".pdf-work-*"))
    finally:
        window.bridge.stop(discard=True)
        window.hide()
        window.deleteLater()
        app.processEvents()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"include_text": True},
        {"include_choices": True, "include_text": 1},
        {"include_choices": False, "include_text": "false"},
        {"include_choices": True, "include_text": None},
    ],
)
def test_opt_in_types_only(tmp_path, kwargs):
    source = tmp_path / "Loan.pdf"
    source.write_bytes(sheet())
    with closing(Session(source)) as session:
        with pytest.raises(ValueError):
            cb.inspect(session, Event(), None, **kwargs)


def manifest(ports, borrower="Taylor", choice=0):
    """Author ground truth with defaults different from the requested entries."""
    buf = BytesIO()
    canvas = Canvas(buf, pagesize=(460, 240), invariant=True)
    canvas.drawString(22, 194, "Dispatch")
    form = canvas.acroForm
    style = dict(x=22, width=350, height=32, fontSize=13, borderWidth=1)
    form.textfield(name="borrower", y=131, maxlen=29, value=borrower, **style)
    canvas._doc.idToObject[form.fields[-1].name]["DV"] = PDFString("Reset value")
    form.choice(name="port", y=60, fieldFlags="combo", options=ports, value=ports[choice], **style)
    canvas._doc.idToObject[form.fields[-1].name]["DV"] = PDFString(ports[0])
    canvas.showPage()
    canvas.save()
    return buf.getvalue()


@pytest.mark.parametrize("mixed", [True, False])
def test_unrelated_reset_and_opt_in_boundaries(tmp_path, mixed):
    ports = ["01012", "Dock-3, No. 4 / West_2", "A.a"] if mixed else ["Youth & adult", "O'Brien"]
    original = manifest(ports)
    name = "O'Brien & Co >"
    source = tmp_path / "Dispatch.pdf"
    dest = tmp_path / "Changed.pdf"
    source.write_bytes(original)
    with closing(Session(source)) as session:
        payload = cb.inspect(session, Event(), None, include_choices=True, include_text=True)
        assert "dropdowns" not in payload
        assert all(v not in repr(payload) for v in [*ports, "Reset value"])
        dropdowns = [dict(name="port", before=ports[0], selected=ports[1])] if mixed else None
        assert cb.save(
            session,
            Event(),
            None,
            path=dest,
            changes=[],
            selections=[],
            dropdowns=dropdowns,
            texts=[dict(name="borrower", before="Taylor", value=name)],
        ) == {"changed": 1 + int(mixed)}
    saved = dest.read_bytes()
    assert source.read_bytes() == original
    assert pixels(saved) == pixels(manifest(ports, name, int(mixed))) != pixels(original)
    with closing(PdfReader(BytesIO(saved), strict=True)) as reader:
        text_field, port = (
            ref.get_object() for ref in reader.trailer["/Root"]["/AcroForm"]["/Fields"]
        )
        assert text_field["/DV"] == "Reset value" and text_field["/V"] == name
        assert port["/DV"] == ports[0] and port["/V"] == ports[int(mixed)]
        assert port["/I"] == [int(mixed)] and port["/Opt"] == ports


UPDATE = dict(name="borrower", before="Sam Rivera", value="Morgan Lee")


@pytest.mark.parametrize(
    "overrides",
    [
        dict(selections=None),
        dict(texts=(UPDATE,)),
        dict(texts=[UPDATE, UPDATE]),
        dict(texts=[dict(UPDATE, value=None)]),
        dict(texts=[dict(UPDATE, before=True)]),
        dict(texts=[dict(UPDATE, selected="Main workshop")]),
        dict(texts=[dict(UPDATE, name="record", before="HW-0018")]),
        dict(selections=[dict(name="borrower", before="Sam Rivera", selected="Morgan Lee")]),
        dict(changes=[dict(name="borrower", before=True, checked=False)]),
        dict(dropdowns=[dict(name="borrower", before="Sam Rivera", selected="Morgan Lee")]),
    ],
)
def test_reject_misrouted_changes(tmp_path, overrides):
    source = tmp_path / "Loan.pdf"
    dest = tmp_path / "Changed.pdf"
    original = sheet()
    source.write_bytes(original)
    plan = dict(changes=[], selections=[], texts=[UPDATE])
    plan.update(overrides)
    with closing(Session(source)) as session:
        with pytest.raises(ValueError):
            cb.save(session, Event(), None, path=dest, **plan)
    assert not dest.exists() and source.read_bytes() == original
