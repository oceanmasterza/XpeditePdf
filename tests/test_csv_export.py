"""PDF table preview, output verification and explicit CSV refusal."""

import csv
import os
from contextlib import closing
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QInputDialog

from apps.table_choice import TableChoice, target, verified
from apps.window import Window
from benchmarks.ledger import CREWS
from core import table_csv
from core.engine import Session
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_table_dialog import parent as parent
from tests.test_table_dialog import payload
from tests.test_table_export import choose, look
from tests.test_table_export import ledger as ledger
from tests.test_text_choice import app as app
from tests.test_text_choice import wait


@pytest.mark.parametrize("phase", [0, 1, 2, 3, 4])
def test_cancelled_csv_never_publishes(tmp_path, ledger, phase):
    dest = tmp_path / "cancel.csv"
    with closing(Session(ledger)) as session:
        token = look(session, fmt="csv")[0]["tables"][0]["token"]
        cancel = Event()
        if phase == 0:
            cancel.set()

        def step(n, total):
            assert total == 4
            if n == phase:
                cancel.set()

        with pytest.raises(InterruptedError):
            choose(session, dest, token, cancel, step, fmt="csv")
        assert not dest.exists() and not session.doc.is_dirty


@pytest.mark.parametrize("fmt,other", [("xlsx", "csv"), ("csv", "xlsx")])
def test_table_identity_includes_the_output_format(tmp_path, ledger, fmt, other):
    with closing(Session(ledger)) as session:
        token = look(session, fmt=fmt)[0]["tables"][0]["token"]
        dest = tmp_path / ("table." + other)
        with pytest.raises(ValueError, match="changed"):
            choose(session, dest, token, fmt=other)
        with pytest.raises(ValueError, match="filename"):
            choose(session, dest, token, fmt=fmt)
        assert not dest.exists()


def test_bypassing_preview_cannot_save_ambiguous_cell_or_modified_stage(
    ledger, tmp_path, monkeypatch
):
    dest = tmp_path / "review.csv"
    with closing(Session(ledger)) as session:
        clean, blocked = look(session, fmt="csv")[0]["tables"]
        assert clean["csv_issue"] == "" and blocked["csv_issue"] == "C2"
        with pytest.raises(ValueError, match="C2"):
            choose(session, dest, blocked["token"], fmt="csv")
        assert not dest.exists()
        original = table_csv.write

        def corrupt(stream, rows, cancel):
            original(stream, rows, cancel)
            stream.seek(4)
            stream.write(b"GreW")

        monkeypatch.setattr(table_csv, "write", corrupt)
        with pytest.raises(ValueError, match="verification"):
            choose(session, dest, clean["token"], fmt="csv")
        assert not dest.exists() and not session.doc.is_dirty


@pytest.mark.parametrize("value", [None, [], 0, "AA1", "a1", "B0", "B3", "A02", "A1 "])
def test_csv_preview_requires_real_cell_coordinates(parent, value):
    data = payload()
    first, second = data["tables"]
    initial = target(parent)
    with pytest.raises(ValueError):
        verified(data, initial, fmt="csv")
    first["csv_issue"] = value
    second["csv_issue"] = "A2"
    with pytest.raises(ValueError):
        verified(data, initial, fmt="csv")
    first["csv_issue"] = ""
    with pytest.raises(ValueError):
        verified(data, initial)
    _, result = verified(data, initial, fmt="csv")
    assert result[1].blocked == (1, 0)


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_short_screen_keeps_save_and_error_visible(parent, monkeypatch, fmt):
    data = payload()
    if fmt == "csv":
        data["tables"][0]["csv_issue"] = ""
        data["tables"][1]["csv_issue"] = "A2"
    else:
        data["tables"][0]["clip_cells"] = ["A2"]
    screen = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 640, 320))
    monkeypatch.setattr(parent, "screen", lambda: screen)
    initial = target(parent)
    image, tables = verified(data, initial, fmt=fmt)
    dlg = TableChoice(parent, initial, image, tables, fmt=fmt)
    dlg.open()
    QTest.qWait(20)
    assert dlg.height() <= 290 and dlg.width() <= 604
    assert not dlg.stack.isVisible() and dlg.warning.isVisible()
    assert dlg.source.viewport().height() > 35
    assert dlg.table.viewport().height() >= dlg.table.rowHeight(0)
    before = dlg.size()
    dlg.status.hide()
    dlg.problem.setPlainText("Occupied " + "A" * 300)
    dlg.problem.show()
    QTest.qWait(20)
    assert dlg.size() == before
    assert dlg.rect().contains(dlg.save.geometry())
    dlg.reject()


@pytest.mark.parametrize("dark", [False, True])
def test_table_review_uses_live_csv_worker(app, ledger, tmp_path, monkeypatch, dark):
    win = Window(editor=True)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    if dark:
        win.toggle_theme()
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)
    existing = tmp_path / "review.csv"
    existing.write_bytes(b"leave this file intact")
    output = tmp_path / "new.csv"
    answers = iter(["wrong.xlsx", str(existing), str(output.with_suffix(""))])
    names = []

    def picker(dlg, title, name, formats, **kwargs):
        assert title == "Save CSV" and "*.csv" in formats
        assert isinstance(dlg, TableChoice)
        names.append(Path(name).name)
        return next(answers), ""

    def select(owner, title, instructions, formats, *args):
        assert owner is win and title == "Export" and "CSV" in formats
        return "CSV", True

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    monkeypatch.setattr(QInputDialog, "getItem", select)

    def settle():
        wait(lambda: errors or win.bridge.dead or (win.ready and not win.busy))
        assert not errors and not win.bridge.dead, errors

    try:
        win.show()
        win.open_file(ledger)
        settle()
        state = win.state.copy()
        win.export_dialog()
        settle()
        dlg = win.findChild(TableChoice)
        assert dlg and dlg.isVisible() and dlg.save.isEnabled()
        assert dlg.warning.isVisible() and "as text" in dlg.warning.toPlainText()
        assert dlg.table.accessibleName() == "CSV preview"
        assert dlg.combo.count() == 2
        for i in (1, 0):
            dlg.combo.setCurrentIndex(i)
            QTest.qWait(20)
            if folder := os.getenv("PDF_TEST_CSV"):
                assert dlg.grab().save(str(Path(folder) / f"csv-{dark}-{i}.png"))
            if i:
                assert dlg.address.text() == "C2" and dlg.value.toPlainText() == "=1+2"
                assert "XLSX" in dlg.warning.toPlainText()
                assert not dlg.save.isEnabled()
                QTest.keyClick(dlg.table, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
                dlg.accept()
                assert dlg.isVisible() and not names and not win.busy
        assert dlg.save.isEnabled() and "C2" not in dlg.warning.toPlainText()
        dlg.save.click()
        assert ".csv" in dlg.status.text()
        dlg.save.click()
        settle()
        assert dlg.save.isEnabled() and "already in use" in dlg.problem.toPlainText()
        dlg.save.click()
        settle()
        assert names == ["Harbour ledger - page 1 table 1.csv"] * 3
        assert existing.read_bytes() == b"leave this file intact"
        assert output.read_bytes().startswith(b'\xef\xbb\xbf"Crew","Station","Shift"\r\n')
        with output.open(encoding="utf-8-sig", newline="") as stream:
            assert list(csv.reader(stream, strict=True)) == CREWS
        assert win.state == state and win.note.toolTip() == "Exported 3 rows and 3 columns to CSV."
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()
