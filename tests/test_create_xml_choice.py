"""Offscreen word-position XML source checks without parsing files in the dialog."""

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


def choose(dialog, monkeypatch, path):
    picker = Mock(return_value=(str(path), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", picker)
    dialog.xml.browse.click()
    assert "*.xml" in picker.call_args.args[3]
    assert "*.json" not in picker.call_args.args[3]


@pytest.mark.parametrize("dark", [False, True])
def test_compact_accessible_xml_source(win, tmp_path, monkeypatch, dark):
    if dark:
        win.toggle_theme()
    win.welcome_create.click()
    d = active(CreateChoice)
    d.resize(616, 436)
    button = d.sources.button(4)
    assert button.text() == button.accessibleName() == "From XML"
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Space)
    pane = d.xml
    assert d.stack.currentWidget() is pane and not d.go.isEnabled()
    assert pane.path.isReadOnly() and "XML" in pane.path.accessibleName()
    assert "XML" in pane.browse.accessibleName()
    labels = pane.findChildren(QLabel)
    explanation = " ".join(item.text() for item in labels)
    for phrase in (
        "XpeditePdf word positions XML v1",
        "searchable",
        "text-only PDF transcript",
        "horizontally",
        "images and styling are omitted",
        "External references are not supported",
    ):
        assert phrase in explanation
    path = tmp_path / ("Résumé & " * 10 + "南.XML")
    path.write_bytes(b"worker checks the schema")
    choose(d, monkeypatch, path)
    QTest.qWait(20)
    assert d.go.isEnabled() and pane.options() == {"word_xml": str(path)}
    assert pane.path.text() == str(path)
    assert d.width() <= 616 and d.height() <= 436
    for item in [pane.browse, pane.path, *labels]:
        assert pane.rect().contains(item.geometry())
    for tab in d.sources.buttons():
        assert d.rect().contains(tab.geometry())
        assert not tab.icon().isNull() and tab.width() >= tab.minimumSizeHint().width()
        assert (
            tab.width()
            >= tab.fontMetrics().horizontalAdvance(tab.text()) + tab.iconSize().width() + 4
        )
    for index, other in [(2, d.words), (3, d.csv)]:
        d.sources.button(index).click()
        assert d.stack.currentWidget() is other and not d.go.isEnabled()
    button.click()
    choose(d, monkeypatch, "")
    assert pane.options() == {"word_xml": str(path)}
    d.reject()


def test_xml_local_only_and_recheck_after_save_picker(win, tmp_path, monkeypatch):
    from core import workspace_store

    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(4).click()
    job = Mock()
    monkeypatch.setattr(win, "job", job)
    source, folder, wrong = tmp_path / "data.xml", tmp_path / "folder.xml", tmp_path / "data.json"
    folder.mkdir()
    wrong.write_bytes(b"{}")
    for invalid in (source, folder, wrong):
        choose(d, monkeypatch, invalid)
        assert not d.go.isEnabled()
        with pytest.raises(ValueError):
            d.xml.options()
    with monkeypatch.context() as patch:
        volume = Mock(side_effect=AssertionError("Unexpected remote lookup"))
        patch.setattr(workspace_store, "_volume", volume)
        choose(d, patch, r"\\example.invalid\share\data.xml")
        volume.assert_not_called()
        assert not d.go.isEnabled()
    source.write_bytes(b"<test/>")
    choose(d, monkeypatch, source)
    assert d.go.isEnabled()

    def disappear(*args, **kwargs):
        source.unlink()
        return str(tmp_path / "new.pdf"), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", disappear)
    d.go.click()
    assert d.isVisible() and not d.go.isEnabled() and "local" in d.status.text()
    job.assert_not_called()
    d.reject()


def test_xml_dispatch_new_pdf_with_absolute_source(win, tmp_path, monkeypatch):
    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(4).click()
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "Site notes.xml"
    source.write_bytes(b"<words/>")
    choose(d, monkeypatch, source.name)
    job = Mock()
    monkeypatch.setattr(win, "job", job)
    existing = tmp_path / "existing.pdf"
    existing.write_bytes(b"preserve")
    for invalid in ("", existing, source, tmp_path / "wrong.txt"):
        destination(monkeypatch, invalid)
        d.go.click()
        assert d.isVisible() and d.go.isEnabled()
        job.assert_not_called()
    save = Mock(return_value=(str(tmp_path / "New"), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    d.go.click()
    assert Path(save.call_args.args[2]) == tmp_path / "Site notes - text.pdf"
    assert job.call_count == 1 and job.call_args.args[0] == "create"
    assert job.call_args.kwargs == dict(word_xml=str(source), path=str(tmp_path / "New.pdf"))
    assert source.read_bytes() == b"<words/>" and existing.read_bytes() == b"preserve"


def test_open_actual_transcript(win, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from tests.test_create_choice import wait
    from tests.test_word_xml import EXAMPLE

    source = tmp_path / "Positions.xml"
    source.write_bytes(EXAMPLE)
    target = tmp_path / "Transcript.pdf"
    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(4).click()
    choose(d, monkeypatch, source)
    destination(monkeypatch, target)
    d.go.click()
    prompt = active(QMessageBox)
    assert target.exists()
    prompt.button(QMessageBox.StandardButton.Open).click()
    wait(lambda: win.ready and win.path == target)
    assert [w[4] for w in win.canvas.data["words"]] == ["West"]
    assert source.read_bytes() == EXAMPLE
