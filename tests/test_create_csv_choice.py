"""Check CSV table selection, dispatch and the real document worker."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QLabel

from apps.create_choice import CreateChoice
from tests.test_create_choice import active, destination
from tests.test_create_choice import app as app
from tests.test_create_choice import win as win
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts


@pytest.fixture
def job(win, monkeypatch):
    dispatch = Mock()
    monkeypatch.setattr(win, "job", dispatch)
    return dispatch


def choose(dialog, monkeypatch, source):
    picker = Mock(return_value=(str(source), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", picker)
    dialog.csv.browse.click()
    assert "*.csv" in picker.call_args.args[3]


@pytest.mark.parametrize("dark", [False, True])
def test_accessible_compact_csv_source(win, job, tmp_path, monkeypatch, dark):
    if dark:
        win.toggle_theme()
    win.welcome_create.click()
    d = active(CreateChoice)
    d.resize(616, 436)
    tab = d.sources.button(3)
    assert tab.text() == "CSV or ODS" and not tab.icon().isNull()
    tab.setFocus()
    QTest.keyClick(tab, Qt.Key.Key_Space)
    page = d.csv
    assert d.stack.currentWidget() is page and not d.go.isEnabled()
    assert page.path.isReadOnly() and "CSV" in page.path.accessibleName()
    assert "CSV" in page.browse.accessibleName()
    assert "delimiter" in page.delimiter.accessibleName()
    assert page.delimiter.currentData() == ","
    labels = page.findChildren(QLabel)
    explanation = " ".join(item.text() for item in labels).lower()
    assert any(item.buddy() is page.delimiter for item in labels)
    for phrase in ("utf-8", "first row repeats", "header", "new page", "literal text", "formulas"):
        assert phrase in explanation
    source = tmp_path / ("Données & " * 9 + "南.CSV")
    source.write_text("Order;Cost\n1;=3+1", encoding="utf-8")
    choose(d, monkeypatch, source)
    page.delimiter.setFocus()
    QTest.keyClick(page.delimiter, Qt.Key.Key_Down)
    QTest.qWait(20)
    assert d.go.isEnabled() and page.options() == dict(table_csv=str(source), delimiter=";")
    assert d.width() <= 616 and d.height() <= 436
    for widget in [page.browse, page.path, page.delimiter, *labels]:
        assert page.rect().contains(widget.geometry())
    for button in d.sources.buttons():
        assert d.rect().contains(button.geometry())
        assert button.width() >= button.minimumSizeHint().width()
    d.sources.button(2).click()
    assert d.stack.currentWidget() is d.words and not d.go.isEnabled()
    tab.click()
    choose(d, monkeypatch, "")
    assert d.go.isEnabled() and page.options() == dict(table_csv=str(source), delimiter=";")
    job.assert_not_called()
    d.reject()


@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
def test_absolute_source_delimiter_and_new_destination(win, job, tmp_path, monkeypatch, delimiter):
    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(3).click()
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "Sales.csv"
    original = f"City{delimiter}Total\nLisbon{delimiter}=3+1".encode()
    source.write_bytes(original)
    choose(d, monkeypatch, source.name)
    if delimiter != ",":
        d.csv.delimiter.setCurrentIndex(d.csv.delimiter.findData(delimiter))
    existing = tmp_path / "Exists.pdf"
    existing.write_bytes(b"keep")
    for wrong in ("", existing, source, tmp_path / "wrong.txt"):
        destination(monkeypatch, wrong)
        d.go.click()
        assert d.isVisible() and d.go.isEnabled()
        job.assert_not_called()
    save = Mock(return_value=(str(tmp_path / "Fresh"), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    d.go.click()
    assert Path(save.call_args.args[2]) == tmp_path / "Sales - table.pdf"
    assert job.call_count == 1 and job.call_args.args[0] == "create"
    assert job.call_args.kwargs == dict(
        table_csv=str(source), delimiter=delimiter, path=str(tmp_path / "Fresh.pdf")
    )
    assert source.read_bytes() == original and existing.read_bytes() == b"keep"


def test_refuse_missing_nonlocal_and_disappearing_source(win, job, tmp_path, monkeypatch):
    from core import workspace_store

    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(3).click()
    wrong, folder, source = tmp_path / "wrong.txt", tmp_path / "folder.csv", tmp_path / "Data.csv"
    wrong.write_bytes(b"Table")
    folder.mkdir()
    for invalid in (wrong, folder, source):
        choose(d, monkeypatch, invalid)
        assert not d.go.isEnabled()
    with monkeypatch.context() as patch:
        volume = Mock(side_effect=AssertionError("Unexpected drive lookup"))
        patch.setattr(workspace_store, "_volume", volume)
        choose(d, patch, r"\\example.invalid\share\records.csv")
        assert not d.go.isEnabled()
        volume.assert_not_called()
    source.write_bytes(b"Table")
    choose(d, monkeypatch, source)
    assert d.go.isEnabled()
    d.csv.delimiter.setCurrentIndex(-1)
    assert not d.go.isEnabled()
    d.csv.delimiter.setCurrentIndex(0)
    assert d.go.isEnabled()

    def remove(*args, **kwargs):
        source.unlink()
        return str(tmp_path / "unused.pdf"), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", remove)
    d.go.click()
    assert d.isVisible() and not d.go.isEnabled() and "local" in d.status.text()
    job.assert_not_called()
    d.reject()


def test_open_tsv_with_real_worker(win, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from tests.test_create_choice import wait

    source = tmp_path / "Entries.tsv"
    original = b'ID\tName\n0012\t"North, west"\n0013\t=1+2\n'
    source.write_bytes(original)
    target = tmp_path / "Table.pdf"
    win.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.sources.button(3).click()
    choose(dialog, monkeypatch, source)
    assert dialog.csv.delimiter.currentData() == "\t"
    destination(monkeypatch, target)
    dialog.go.click()
    box = active(QMessageBox)
    assert target.exists() and not win.path
    box.button(QMessageBox.StandardButton.Open).click()
    wait(lambda: win.ready and win.path == target)
    assert [w[4] for w in win.canvas.data["words"]] == [
        "ID",
        "Name",
        "0012",
        "North,",
        "west",
        "0013",
        "=1+2",
    ]
    assert source.read_bytes() == original
