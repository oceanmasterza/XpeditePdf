"""Run the form list through the document process and the real Windows UI classes."""

import time
from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.form_fields import FormFields
from apps.window import Window
from benchmarks.equipment import sheet
from core.engine import Session
from core.form_fields import read


@pytest.fixture
def loan(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Equipment loan.pdf"
    data = sheet()
    path.write_bytes(data)
    yield path
    assert path.read_bytes() == data
    assert not list(tmp_path.rglob("*.dpapi"))


def test_equipment_widgets_against_independent_parser(loan, tmp_path):
    with closing(PdfReader(BytesIO(loan.read_bytes()), strict=True)) as original:
        assert len(original.pages) == 2 and len(original.get_fields()) == 7
        locations = []
        for n, page in enumerate(original.pages):
            h = float(page.mediabox.height)
            for ref in page["/Annots"]:
                widget = ref.get_object()
                left, bottom, right, top = map(float, widget["/Rect"])
                field = widget["/Parent"] if "/Parent" in widget else widget
                locations.append((n, field["/T"], [left, h - top, right, h - bottom]))
    assert len(locations) == 8
    with closing(Session(loan)) as session:
        state = session.state()
        assert state["has_forms"] and state["can_copy"]
        assert "not been verified" in state["reason"]
        result = read(session, Event(), None)
        assert [(f["index"], f["name"], f["rect"]) for f in result["fields"]] == locations
        assert "Sam Rivera" not in str(result) and "HW-0018" not in str(result)
        assert not result["warnings"] and session.state() == state
        output = tmp_path / "unintended.pdf"
        with pytest.raises(ValueError, match="Read only"):
            session.edit("rotate", 0, Event(), None, angle=90)
        with pytest.raises(ValueError, match="Read only"):
            session.save(output, Event())
        assert not output.exists() and not session.past


@pytest.mark.parametrize("editor", [False, True])
def test_locate_fields_in_worker_preserves_read_only_controls(editor, loan, source, monkeypatch):
    app = QApplication.instance() or QApplication([])
    win = Window(editor=editor)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)

    def settle():
        deadline = time.monotonic() + 15
        while win.busy or not win.ready:
            QTest.qWait(12)
            assert not win.bridge.dead and not errors, errors
            assert time.monotonic() < deadline, win.note.toolTip()
        assert not errors, errors

    try:
        win.show()
        win.open_file(loan)
        settle()
        assert win.state["has_forms"]
        assert win.form_fields.isVisible() and win.form_fields.isEnabled()
        assert not win.switch.isEnabled() and not win.save_button.isEnabled()
        assert not win.print_button.isEnabled() and not win.highlight.isEnabled()
        win.form_fields.click()
        settle()
        dialog = next(d for d in win.findChildren(FormFields) if d.isVisible())
        assert dialog.model.rowCount() == 8 and "not been verified" in dialog.notice.text()
        dialog.query.setText("HW-0018")
        assert dialog.model.rowCount() == 0
        dialog.query.setText("desk")
        assert dialog.model.rowCount() == 2
        dialog.query.setText("returned")
        assert dialog.model.rowCount() == 1
        dialog.go.click()
        settle()
        assert win.index == 1 and win.canvas.hits == [[34, 317, 52, 335]]
        assert not win.canvas.selected and not win.select_result.isEnabled()
        win.escape()
        assert not win.canvas.hits
        assert not win.state["dirty"] and not win.save_button.isEnabled()
        win.open_file(source)
        settle()
        assert not win.state["has_forms"] and not win.form_fields.isVisible()
        assert win.save_button.isEnabled()
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()


def test_last_field_after_two_full_batches_in_real_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "Field inventory.pdf"
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page(width=1200, height=1500)
        owner = page.xref
        refs = []
        for n in range(1025):
            ref = doc.get_new_xref()
            x = 10 + 40 * (n % 28)
            y = 40 + 35 * (n // 28)
            doc.update_object(
                ref,
                f"<</Type/Annot/Subtype/Widget/FT/Tx/P {owner} 0 R"
                f"/T (Record {n:04d})/Rect [{x} {y} {x + 26} {y + 18}]>>",
            )
            refs.append(f"{ref} 0 R")
        array = "[" + " ".join(refs) + "]"
        doc.xref_set_key(owner, "Annots", array)
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"<</Fields {array}>>")
        data = doc.tobytes()
    path.write_bytes(data)
    win = Window(editor=False)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)

    def settle():
        deadline = time.monotonic() + 20
        while win.busy or not win.ready:
            QTest.qWait(15)
            assert not win.bridge.dead and not errors, errors
            assert time.monotonic() < deadline, win.note.toolTip()
        assert not errors, errors

    try:
        win.show()
        win.open_file(path)
        settle()
        win.form_fields.click()
        settle()
        dialog = next(d for d in win.findChildren(FormFields) if d.isVisible())
        assert dialog.model.rowCount() == 1025
        dialog.query.setText("record 1024")
        assert dialog.model.rowCount() == 1
        dialog.go.click()
        settle()
        assert win.index == 1 and win.canvas.hits == [[x, 1500 - y - 18, x + 26, 1500 - y]]
        assert not win.state["dirty"] and not win.save_button.isEnabled()
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()
    assert path.read_bytes() == data
