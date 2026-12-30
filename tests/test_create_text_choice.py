"""Offscreen plain-text file selection, dispatch and worker integration."""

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


def choose(dialog, monkeypatch, path):
    picker = Mock(return_value=(str(path), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", picker)
    dialog.text.browse.click()
    assert "*.txt" in picker.call_args.args[3]


@pytest.mark.parametrize("dark", [False, True])
def test_text_is_sixth_accessible_source_and_fits_compact_dialog(
    win, job, tmp_path, monkeypatch, dark
):
    if dark:
        win.toggle_theme()
    win.welcome_create.click()
    d = active(CreateChoice)
    d.resize(616, 436)
    button = d.sources.button(5)
    assert button.text() == button.accessibleName() == "TXT or ODT"
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Space)
    pane = d.text
    assert d.stack.currentWidget() is pane and not d.go.isEnabled()
    assert pane.path.isReadOnly() and "plain text" in pane.path.accessibleName()
    assert "UTF-8" in pane.browse.accessibleName()
    labels = pane.findChildren(QLabel)
    explanation = " ".join(item.text() for item in labels).lower()
    for phrase in (
        "utf-8 plain text",
        "long lines wrap",
        "tabs expand",
        "every 4 columns",
        "form feeds start new pages",
    ):
        assert phrase in explanation
    path = tmp_path / ("Résumé & " * 10 + "南.TXT")
    path.write_text("North\t12\fSouth\t42", encoding="utf-8")
    choose(d, monkeypatch, path)
    QTest.qWait(20)
    assert d.go.isEnabled() and pane.path.text() == str(path)
    assert d.width() <= 616 and d.height() <= 436
    for item in [pane.browse, pane.path, *labels]:
        assert pane.rect().contains(item.geometry())
    for i, page in enumerate((d.blank, d.images, d.words, d.csv, d.xml, pane)):
        tab = d.sources.button(i)
        assert d.rect().contains(tab.geometry())
        assert not tab.icon().isNull() and tab.width() >= tab.minimumSizeHint().width()
        assert (
            tab.width()
            >= tab.fontMetrics().horizontalAdvance(tab.text()) + tab.iconSize().width() + 4
        )
        tab.click()
        assert d.stack.currentWidget() is page
    choose(d, monkeypatch, "")
    assert d.go.isEnabled() and pane.options() == {"plain_text": str(path)}
    job.assert_not_called()
    d.reject()


def test_local_txt_only_and_disappearance_during_save(win, job, tmp_path, monkeypatch):
    from core import workspace_store

    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(5).click()
    source, folder, wrong = tmp_path / "notes.txt", tmp_path / "folder.txt", tmp_path / "notes.rtf"
    folder.mkdir()
    wrong.write_text("Example")
    for invalid in ("", source, folder, wrong):
        choose(d, monkeypatch, invalid)
        assert not d.go.isEnabled()
        with pytest.raises(ValueError):
            d.text.options()
    with monkeypatch.context() as patch:
        volume = Mock(side_effect=AssertionError("Unexpected remote lookup"))
        patch.setattr(workspace_store, "_volume", volume)
        choose(d, patch, r"\\example.invalid\share\notes.txt")
        volume.assert_not_called()
        assert not d.go.isEnabled()
    source.write_text("Example")
    choose(d, monkeypatch, source)
    assert d.go.isEnabled()

    def remove(*args, **kwargs):
        source.unlink()
        return str(tmp_path / "new.pdf"), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", remove)
    d.go.click()
    assert d.isVisible() and not d.go.isEnabled() and "local" in d.status.text()
    job.assert_not_called()
    d.reject()


def test_text_absolute_source_and_pdf_name_without_overwrite(win, job, tmp_path, monkeypatch):
    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(5).click()
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "Site notes.v1.txt"
    before = "Résumé\t1\fDetails".encode()
    source.write_bytes(before)
    choose(d, monkeypatch, source.name)
    existing = tmp_path / "Site notes.v1.pdf"
    existing.write_bytes(b"keep")
    for invalid in ("", existing, source, tmp_path / "wrong.txt"):
        destination(monkeypatch, invalid)
        d.go.click()
        assert d.isVisible() and d.go.isEnabled()
        job.assert_not_called()
    save = Mock(return_value=(str(tmp_path / "Copy"), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    d.go.click()
    assert Path(save.call_args.args[2]) == existing
    assert job.call_count == 1 and job.call_args.args[0] == "create"
    assert job.call_args.kwargs == dict(plain_text=str(source), path=str(tmp_path / "Copy.pdf"))
    assert source.read_bytes() == before and existing.read_bytes() == b"keep"


def test_plain_text_worker_and_open(win, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from tests.test_create_choice import wait

    source = tmp_path / "Letter.txt"
    target = tmp_path / "Letter.pdf"
    before = "Caf\u00e9 and tea\n\nAt 10:00\f\fEnd.".encode("utf8")
    source.write_bytes(before)
    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(5).click()
    choose(d, monkeypatch, source)
    destination(monkeypatch, target)
    d.go.click()
    prompt = active(QMessageBox)
    assert target.exists() and not win.path
    prompt.button(QMessageBox.StandardButton.Open).click()
    wait(lambda: win.ready and win.path == target)
    assert win.state["count"] == 3
    assert [word[4] for word in win.canvas.data["words"]] == [
        "Caf\u00e9",
        "and",
        "tea",
        "At",
        "10:00",
    ]
    assert source.read_bytes() == before
