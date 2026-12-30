"""Select one word-positions export without parsing untrusted JSON on the UI thread."""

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
    dialog.words.browse.click()
    assert "*.json" in picker.call_args.args[3]


@pytest.mark.parametrize("dark", [False, True])
def test_source_accessibility_and_long_path_stay_compact(win, tmp_path, monkeypatch, dark):
    if dark:
        win.toggle_theme()
    win.welcome_create.click()
    d = active(CreateChoice)
    d.resize(616, 436)
    button = d.sources.button(2)
    assert button.text() == "From JSON" and not button.icon().isNull()
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert d.stack.currentWidget() is d.words and not d.go.isEnabled()
    assert d.words.path.isReadOnly() and d.words.path.accessibleName()
    assert "JSON" in d.words.browse.accessibleName()
    explanation = " ".join(widget.text() for widget in d.words.findChildren(QLabel))
    for phrase in (
        "XpeditePdf word positions JSON v1",
        "searchable",
        "text-only",
        "horizontally",
        "fitted to its box",
        "images and styling",
    ):
        assert phrase in explanation
    source = tmp_path / ("Résumé & " * 10 + "南.JSON")
    source.write_bytes(b"content checked by the worker")
    choose(d, monkeypatch, source)
    QTest.qWait(20)
    assert d.go.isEnabled() and d.words.path.text() == str(source)
    assert d.words.options() == dict(word_json=str(source))
    assert d.width() <= 616 and d.height() <= 436
    for widget in [d.words.browse, d.words.path, *d.words.findChildren(QLabel)]:
        assert d.words.rect().contains(widget.geometry())
    d.sources.button(0).click()
    assert "blank" in d.stack.currentWidget().options()
    d.sources.button(1).click()
    assert not d.go.isEnabled()
    d.sources.button(2).click()
    choose(d, monkeypatch, "")
    assert d.go.isEnabled() and d.words.options() == dict(word_json=str(source))
    d.reject()


def test_only_existing_json_and_revalidate_before_creation(win, tmp_path, monkeypatch):
    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(2).click()
    job = Mock()
    monkeypatch.setattr(win, "job", job)
    folder = tmp_path / "folder.json"
    folder.mkdir()
    wrong = tmp_path / "word.json.txt"
    wrong.write_text("[]")
    source = tmp_path / "word.json"
    for bad in ("", wrong, folder, source):
        choose(d, monkeypatch, bad)
        with pytest.raises(ValueError):
            d.words.options()
        assert not d.go.isEnabled()
    source.write_text("[]")
    choose(d, monkeypatch, source)
    source.unlink()
    save = Mock()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    d.go.click()
    assert d.isVisible() and not d.go.isEnabled()
    save.assert_not_called()
    source.write_text("[]")
    choose(d, monkeypatch, source)

    def remove_source(*args, **kwargs):
        source.unlink()
        return str(tmp_path / "output.pdf"), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", remove_source)
    d.go.click()
    assert d.isVisible() and not d.go.isEnabled()
    job.assert_not_called()
    d.reject()


def test_preserve_source_and_dispatch_exact_options(win, tmp_path, monkeypatch):
    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(2).click()
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "Position 01.json"
    source.write_bytes(b"{}")
    choose(d, monkeypatch, source.name)
    assert d.words.options() == dict(word_json=str(source))
    current = tmp_path / "Existing.pdf"
    current.write_bytes(b"keep")
    job = Mock()
    monkeypatch.setattr(win, "job", job)
    for invalid in ("", current, source, tmp_path / "wrong.txt"):
        destination(monkeypatch, invalid)
        d.go.click()
        assert d.isVisible() and d.go.isEnabled()
        job.assert_not_called()
    save = Mock(return_value=(str(tmp_path / "New"), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    d.go.click()
    assert Path(save.call_args.args[2]) == tmp_path / "Position 01 - text.pdf"
    assert job.call_count == 1 and job.call_args.args[0] == "create"
    assert job.call_args.kwargs == dict(word_json=str(source), path=str(tmp_path / "New.pdf"))
    assert source.read_bytes() == b"{}" and current.read_bytes() == b"keep"


def test_create_open_and_select_real_transcript(win, tmp_path, monkeypatch):
    import json

    from PySide6.QtWidgets import QMessageBox

    from tests.test_create_choice import wait
    from tests.test_word_import import sample

    source = tmp_path / "Words.json"
    original = json.dumps(sample()).encode()
    source.write_bytes(original)
    output = tmp_path / "Transcript.pdf"
    win.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.sources.button(2).click()
    choose(dialog, monkeypatch, source)
    destination(monkeypatch, output)
    dialog.go.click()
    prompt = active(QMessageBox)
    assert output.is_file() and not win.path
    prompt.button(QMessageBox.StandardButton.Open).click()
    wait(lambda: win.ready and win.path == output)
    assert win.state["count"] == 2
    assert [w[4] for w in win.canvas.data["words"]] == [
        w["text"] for w in sample()["pages"][0]["words"]
    ]
    assert source.read_bytes() == original


def test_reject_remote_json_before_path_access(win, monkeypatch):
    from core import workspace_store

    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(2).click()
    volume = Mock(side_effect=AssertionError("Unexpected drive lookup"))
    monkeypatch.setattr(workspace_store, "_volume", volume)
    monkeypatch.setattr(Path, "is_file", Mock(side_effect=AssertionError("Unexpected stat")))
    choose(d, monkeypatch, r"\\example.invalid\share\test.json")
    assert not d.go.isEnabled()
    volume.assert_not_called()
    d.reject()
