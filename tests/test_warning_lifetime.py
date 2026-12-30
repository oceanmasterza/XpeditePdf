"""Exercise actual nested Qt error loops without touching the document process."""

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from shiboken6 import isValid

from apps.window import Window
from tests.test_text_choice import app as app
from tests.test_text_choice import wait


@pytest.mark.parametrize("action", ["accept", "close", "delete owner", "delete warning"])
def test_error_dialog_lifetime(app, action):
    owner = QWidget()
    owner.show()
    captured = []

    def dismiss():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QMessageBox):
            if dialog:
                dialog.reject()
            return
        captured.append((dialog, dialog.text(), dialog.textFormat()))
        if action == "accept":
            dialog.accept()
        elif action == "close":
            dialog.close()
        elif action == "delete owner":
            owner.deleteLater()
        else:
            dialog.deleteLater()

    try:
        QTimer.singleShot(0, dismiss)
        Window.show_error(owner, "Check <page> & word")
        assert len(captured) == 1
        dialog, text, fmt = captured[0]
        assert text == "Check <page> & word" and fmt == Qt.TextFormat.PlainText
        wait(lambda: not isValid(dialog))
    finally:
        if isValid(owner):
            owner.close()
            owner.deleteLater()
        app.processEvents()
