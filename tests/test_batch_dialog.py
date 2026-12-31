"""Exercise the workflow editor and event handoff without opening PDFs or native pickers."""

from pathlib import Path
from threading import Event, current_thread, main_thread
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog
from shiboken6 import isValid

from apps.batch_dialog import BatchDialog
from apps.theme import style
from core import batch_flow
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_text_choice import wait


@pytest.fixture
def dialog(app, tmp_path, monkeypatch):
    paths = [str(tmp_path / folder / "Sheet.pdf") for folder in ("One", "Two")]
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: (paths + paths, ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *_: (str(tmp_path / "rules.json"), "")
    )
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "rules"), "")
    )
    for name in ("run_flow", "load_flow", "save_flow"):
        monkeypatch.setattr(batch_flow, name, Mock(side_effect=AssertionError(name)))
    d = BatchDialog()
    d.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    style(d, False)
    d.show()
    QTest.qWait(10)
    yield d
    if isValid(d):
        d.shutdown()
        if d.job:
            d.poll()
        d.reject()
        d.deleteLater()
        QTest.qWait(10)


def test_relative_output_refused_and_review_pages_visible(dialog):
    dialog.add_files.click()
    dialog.folder.setText("private")
    dialog.start()
    assert dialog.job is None and "absolute" in dialog.message.text()
    dialog.files.rows[0] = dict(
        status="review", code="check_text_layer", mixed=[3, 4, 5], unclassified=[7]
    )
    dialog.details()
    assert (
        "3, 4, 5" in dialog.detail.toPlainText()
        and "Inspect pages 7" in dialog.detail.toPlainText()
    )


def test_export_order_survives_json_step(dialog):
    editor = dialog.stack.currentWidget()
    editor.steps["translate"].setChecked(True)
    editor.steps["json"].setChecked(True)
    editor.steps["words"].setChecked(True)
    editor.steps["xml"].setChecked(True)
    editor.order.setCurrentIndex(1)
    assert dialog.workflow()["rules"][0]["steps"] == ["translate", "text", "json", "words", "xml"]
    editor.order.setCurrentIndex(0)
    assert dialog.workflow()["rules"][0]["steps"] == ["text", "translate", "json", "words", "xml"]


def ready(d):
    d.add_files.click()
    d.browse.click()
    assert d.run_button.isEnabled()


def test_explicit_inputs_and_multi_selection(dialog, tmp_path):
    d = dialog
    assert not d.run_button.isEnabled()
    ready(d)
    assert d.files.paths == [tmp_path / folder / "Sheet.pdf" for folder in ("One", "Two")]
    assert d.table.accessibleName() and d.detail.isReadOnly()
    assert d.files.data(d.files.index(1, 0), Qt.ItemDataRole.AccessibleTextRole) == str(
        d.files.paths[1]
    )
    d.folder.setFocus()
    d.folder.selectAll()
    QTest.keyClick(d.folder, Qt.Key.Key_Delete)
    assert not d.run_button.isEnabled() and len(d.files.paths) == 2
    d.table.selectAll()
    d.remove_files.click()
    assert not d.files.paths and not d.detail.toPlainText()


@pytest.mark.parametrize("dark", [True, False])
def test_rule_order_controls_round_trip(dialog, tmp_path, monkeypatch, dark):
    d = dialog
    style(d, dark)
    d.tabs.setCurrentWidget(d.rules)
    d.resize(800, 580)
    d.add_rule.click()
    r = d.stack.currentWidget()
    r.prefix.setText("Étude")
    r.minimum.setText("123")
    r.maximum.setText(str(2**63 - 1))
    for name in ("translate", "ocr", "compress"):
        r.steps[name].click()
    r.order.setCurrentIndex(1)
    d.language.setCurrentText("fra+deu")
    d.pair.setCurrentIndex(1)
    expected = dict(
        version=1,
        language="fra+deu",
        pair="es-en",
        rules=[
            dict(
                prefix="Étude",
                min_bytes=123,
                max_bytes=2**63 - 1,
                steps=["ocr", "compress", "translate", "text"],
            ),
            dict(prefix="", min_bytes=0, max_bytes=0, steps=["text"]),
        ],
    )
    assert d.workflow() == expected
    d.down.click()
    assert d.stack.currentWidget() is r and d.order.currentRow() == 1
    d.save.click()
    batch_flow.save_flow.assert_not_called()
    assert d.order.currentRow() == 0 and "matches every PDF" in d.message.text()
    d.down.click()
    save = Mock()
    monkeypatch.setattr(batch_flow, "save_flow", save)
    d.save.click()
    save.assert_called_once_with(tmp_path / "rules.json", expected)
    save.side_effect = FileExistsError
    d.save.click()
    assert "already in use" in d.message.text()
    d.remove_rule.click()
    assert d.stack.count() == 1 and not d.remove_rule.isEnabled()
    monkeypatch.setattr(batch_flow, "load_flow", Mock(return_value=expected))
    d.load.click()
    assert d.workflow() == expected
    assert d.order.currentRow() == 0 and d.stack.currentWidget().prefix.text() == "Étude"
    batch_flow.load_flow.side_effect = ValueError("private")
    d.load.click()
    assert d.workflow() == expected and "private" not in d.message.text()
    QTest.qWait(15)
    assert d.width() <= 800 and d.height() <= 580
    batch_flow.run_flow.assert_not_called()


def test_rule_actions_follow_selection_without_cursor_move(dialog, monkeypatch):
    d = dialog
    d.tabs.setCurrentWidget(d.rules)
    d.add_rule.click()
    first, last = d.stack.widget(0), d.stack.widget(1)
    first.prefix.setText("Pier")
    flow = d.workflow()
    d.order.clearSelection()
    d.order.item(1).setSelected(True)
    assert d.order.currentRow() == 0
    assert d.stack.currentWidget() is last and d.up.isEnabled() and not d.down.isEnabled()
    d.up.click()
    assert d.stack.widget(0) is last
    d.order.clearSelection()
    d.order.item(1).setSelected(True)
    d.remove_rule.click()
    assert d.stack.count() == 1 and d.stack.currentWidget() is last
    d.order.clearSelection()
    assert not d.stack.isEnabled()
    assert not any(b.isEnabled() for b in (d.up, d.down, d.add_rule, d.remove_rule))
    d.delete_rule()
    d.move_rule(-1)
    d.new_rule()
    assert d.stack.count() == 1 and d.stack.currentWidget() is last
    monkeypatch.setattr(batch_flow, "load_flow", Mock(return_value=flow))
    d.load.click()
    assert d.stack.isEnabled() and d.workflow() == flow


def test_rule_limits_before_dispatch(dialog):
    d = dialog
    ready(d)
    d.tabs.setCurrentWidget(d.rules)
    for n in range(15):
        d.add_rule.click()
        d.stack.currentWidget().prefix.setText(f"file{n}")
    assert not d.add_rule.isEnabled() and len(d.workflow()["rules"]) == 16
    rule = d.stack.currentWidget()
    for field, value in (
        (rule.prefix, "📌" * 128),
        (rule.prefix, "bad*"),
        (rule.minimum, "-1"),
        (rule.maximum, "1.5"),
        (rule.maximum, str(2**63)),
    ):
        old = field.text()
        field.setText(value)
        d.run_button.click()
        assert d.job is None and d.tabs.currentWidget() is d.rules
        field.setText(old)
    rule.steps["text"].click()
    d.run_button.click()
    assert "at least one step" in d.message.text()
    rule.steps["text"].click()
    rule.minimum.setText("6")
    rule.maximum.setText("5")
    d.run_button.click()
    assert "maximum" in d.message.text()
    batch_flow.run_flow.assert_not_called()


def test_run_pause_resume_and_read_back_nested_outputs(dialog, tmp_path, monkeypatch):
    d = dialog
    ready(d)
    seen = []
    release = Event()
    output = str(Path("job-123") / "000001-text.txt")

    def run(sources, folder, flow, *, cancel, pause, progress):
        seen.append((sources, folder, flow, current_thread()))
        progress(dict(index=1, status="running", step="ocr"))
        if not pause.wait(3) or cancel.is_set():
            return []
        progress(dict(index=1, status="paused", step="text"))
        if not release.wait(3) or pause.is_set() or cancel.is_set():
            return []
        return [
            dict(
                index=1,
                status="completed",
                output=output,
                step="text",
                rule=1,
                steps=[
                    dict(step="ocr", status="verified", output="job-123/000001-ocr.pdf"),
                    dict(step="text", status="completed", output=output),
                ],
            ),
            dict(index=2, status="skipped", code="no_rule", output=None),
        ]

    monkeypatch.setattr(batch_flow, "run_flow", run)
    d.stack.currentWidget().steps["ocr"].click()
    expected = d.workflow()
    d.run_button.click()
    try:
        wait(lambda: "Running" in d.message.text())
        (call,) = seen
        assert call[:3] == (d.files.paths, tmp_path, expected) and call[-1] is not main_thread()
        assert call[0] is not d.files.paths
        for control in (d.add_files, d.remove_files, d.folder, d.rules, d.run_button):
            assert not control.isEnabled()
        d.pause_button.click()
        wait(lambda: "Paused" in d.message.text())
        assert d.pause_button.text() == "Resume"
        d.pause_button.click()
    finally:
        release.set()
    wait(lambda: d.job is None)
    assert d.files.data(d.files.index(0, 2), Qt.ItemDataRole.AccessibleTextRole) == output
    assert "000001-ocr.pdf" in d.detail.toPlainText() and "Rule 1" in d.detail.toPlainText()
    assert "Skipped" in d.files.data(d.files.index(1, 1))
    assert d.run_button.isEnabled() and not d.pause_button.isEnabled()


@pytest.mark.parametrize("action", ["stop", "reject", "close", "escape", "destroy", "shutdown"])
def test_stop_and_shutdown_lifecycle(dialog, monkeypatch, action):
    d = dialog
    ready(d)
    started, release, cancelled = Event(), Event(), Event()

    def run(sources, folder, flow, *, cancel, pause, progress):
        started.set()
        if cancel.wait(3) and not pause.is_set():
            cancelled.set()
        release.wait(3)
        progress(dict(index=1, status="cancelled"))
        return [dict(index=1, status="cancelled"), dict(index=2, status="pending")]

    monkeypatch.setattr(batch_flow, "run_flow", run)
    d.run_button.click()
    job = d.job
    wait(started.is_set)
    d.pause_button.click()
    if action in ("destroy", "shutdown"):
        release.set()
        if action == "destroy":
            d.deleteLater()
            wait(lambda: not isValid(d))
        else:
            d.shutdown()
        assert cancelled.is_set() and not job.is_alive()
        return
    try:
        if action == "stop":
            d.stop_button.click()
        elif action == "reject":
            d.reject()
        elif action == "close":
            d.close()
        else:
            QTest.keyClick(d, Qt.Key.Key_Escape)
        wait(cancelled.is_set)
        assert d.isVisible() and d.job is job and not d.stop_button.isEnabled()
    finally:
        release.set()
    wait(lambda: d.job is None)
    assert not job.is_alive() and d.isVisible() == (action == "stop")
    assert "Cancelled" in d.message.text()


@pytest.mark.parametrize("error", [RuntimeError("private data"), None])
def test_incomplete_batch_does_not_claim_success(dialog, monkeypatch, error):
    ready(dialog)
    monkeypatch.setattr(batch_flow, "run_flow", Mock(side_effect=error, return_value=[]))
    dialog.run_button.click()
    wait(lambda: dialog.job is None)
    assert "incomplete" in dialog.message.text() and "private" not in dialog.message.text()
    assert dialog.run_button.isEnabled()
