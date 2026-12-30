"""Editor welcome and shutdown around real local workflow workers."""

import os
from time import monotonic, sleep

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.batch_dialog import BatchDialog
from apps.workspace import Workspace
from tests.test_command_palette import execute, open_from, query, show
from tests.test_text_choice import app as app

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows workflows")


def wait(predicate):
    deadline = monotonic() + 20
    while not predicate():
        assert monotonic() < deadline
        QApplication.processEvents()
        sleep(0.01)  # Release the GIL for the real batch thread.


def test_editor_palette_real_export_and_reuse(app, source, tmp_path):
    shell = Workspace(editor=True)
    window = shell.current()
    before = source.read_bytes()
    try:
        show(window)
        palette = open_from(window.open_button)
        command = query(palette, "batch processing")
        assert command and not command.reason(window)
        execute(palette)
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, BatchDialog)
        dialog.files.reset_files([source])
        dialog.folder.setText(str(tmp_path))
        for expected in ("completed", "verified"):
            dialog.run_button.click()
            wait(lambda: dialog.job is None)
            row = dialog.files.rows[0]
            assert row["status"] == expected, dialog.message.text()
            target = tmp_path / row["output"]
            assert "Field report 3" in target.read_text(encoding="utf8")
            assert source.read_bytes() == before
        dialog.reject()
        assert window._batch_dialog is None
    finally:
        if active := QApplication.activeModalWidget():
            active.reject()
        shell.close()
        shell.deleteLater()
        QTest.qWait(10)


def test_close_cancels_batch_before_discard(app, source, tmp_path, monkeypatch):
    from core import batch_worker

    launched = []
    real = batch_worker.DocumentWorker

    def observe(**kwargs):
        worker = real(**kwargs)
        launched.append(worker)
        return worker

    monkeypatch.setattr(batch_worker, "DocumentWorker", observe)
    shell = Workspace(editor=True)
    window = shell.current()
    try:
        show(window)
        window.batch_processing()
        dialog = window._batch_dialog
        dialog.files.reset_files([source])
        dialog.folder.setText(str(tmp_path))
        dialog.start()
        job = dialog.job
        assert job
        wait(lambda: bool(launched))
        assert launched[0].proc.is_alive()
        with monkeypatch.context() as patch:
            patch.setattr(window, "discard", lambda: pytest.fail("premature discard"))
            assert not shell.close_tab(0)
            assert job.cancel.is_set()
            wait(lambda: window._batch_dialog is None)
        assert launched[0].closed
        assert not job.is_alive() and not list(tmp_path.rglob(".pdf-work-*"))
    finally:
        shell.close()
        shell.deleteLater()
        QTest.qWait(10)


def test_reader_does_not_offer_editor_batch_command(app):
    shell = Workspace()
    try:
        win = shell.current()
        menu = win.build_documents_menu()
        assert not any("Batch processing" in a.text() for a in menu.actions())
        win.batch_processing()
        assert getattr(win, "_batch_dialog", None) is None
    finally:
        shell.close()
        shell.deleteLater()
        QTest.qWait(10)
