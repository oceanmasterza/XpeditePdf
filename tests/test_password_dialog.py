"""Synthetic prompts and an in-memory pipe. No files, credentials or worker process."""

import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QStyle, QWidget
from shiboken6 import isValid

from apps.bridge import Bridge
from apps.password import PasswordDialog, ask
from apps.theme import style
from core.password_open import OPEN_ERROR
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app


def prompt(action, retry=False):
    parent = QWidget()
    style(parent, dark=retry)
    errors, fields = [], []

    def interact():
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, PasswordDialog)
            fields.append(dialog.field)
            action(dialog)
            assert not dialog.isVisible()
        except BaseException as exc:
            errors.append(exc)
            if dialog is not None:
                dialog.reject()

    try:
        QTimer.singleShot(10, interact)
        result = ask(parent, "folder/<b>Ledger.pdf", retry)
        if errors:
            raise errors[0]
        if isValid(fields[0]):
            assert fields[0].text() == ""
            assert not fields[0].isUndoAvailable() and not fields[0].isRedoAvailable()
        return result
    finally:
        parent.deleteLater()


@pytest.mark.parametrize("retry", [False, True])
def test_masked_exact_submission(app, retry):
    value = "  \u00a0cafe\u0301🧪  "

    def enter(dialog):
        field = dialog.field
        assert dialog.focusWidget() is field and not field.text()
        assert field.echoMode() == QLineEdit.EchoMode.Password
        assert field.accessibleName() == "Password"
        assert (
            field.style().styleHint(QStyle.StyleHint.SH_LineEdit_PasswordMaskDelay, None, field)
            == 0
        )
        hints = Qt.InputMethodHint
        for bit in (hints.ImhHiddenText, hints.ImhSensitiveData, hints.ImhNoPredictiveText):
            assert field.inputMethodHints() & bit
        labels = dialog.findChildren(QLabel)
        assert all(item.textFormat() == Qt.TextFormat.PlainText for item in labels)
        assert any(item.text() == "<b>Ledger.pdf" for item in labels)
        assert all("<b>Ledger.pdf" not in item.toolTip() for item in labels)
        assert any("Try again" in item.text() for item in labels) == retry
        assert not dialog.open_button.isEnabled()
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert dialog.isVisible()
        QTest.keyClicks(field, "AB")
        assert len(field.displayText()) == 2 and "B" not in field.displayText()
        accessible = QAccessible.queryAccessibleInterface(field)
        assert accessible.state().passwordEdit
        assert "AB" not in accessible.text(QAccessible.Text.Value)
        field.setText(value)
        assert dialog.open_button.isEnabled()
        assert all(value not in item.text() for item in labels)
        assert value not in field.accessibleDescription()
        QTest.keyClick(field, Qt.Key.Key_Return)

    assert prompt(enter, retry) == value


def test_identical_filenames_keep_distinct_visible_and_accessible_paths(app):
    parent = QWidget()
    try:
        folder = Path("long" * 50).absolute()
        for name in ("North & West", "East"):
            path = folder / name / "Ledger.pdf"
            dialog = PasswordDialog(parent, path, False)
            labels = dialog.findChildren(QLabel)
            (line,) = [item for item in labels if item.accessibleName() == str(path)]
            assert line.text().endswith(name) and line.text() != str(path.parent)
            assert line.textFormat() == Qt.TextFormat.PlainText
            assert line.toolTip() == str(path)
    finally:
        parent.deleteLater()


def test_no_truncation_or_surrogate_loss(app):
    limit = "é" * 63 + "x"

    def enter(dialog):
        for bad in ("a\0b", "a\rb", "a\nb", "a\ud800b", "a\udfffb", limit + "x", "x" * 128):
            dialog.field.setText(bad)
            assert not dialog.open_button.isEnabled()
            assert "127" in dialog.note.text()
            dialog.accept()
            assert dialog.isVisible()
        dialog.field.setText("   ")
        assert dialog.value() == "   "
        dialog.field.setText(limit)
        QTest.mouseClick(dialog.open_button, Qt.MouseButton.LeftButton)

    assert prompt(enter) == limit


@pytest.mark.parametrize("how", ["escape", "cancel", "close", "tab"])
def test_cancel_always_resets_field_and_undo(app, how):
    def cancel(dialog):
        QTest.keyClicks(dialog.field, "temporary")
        if how == "escape":
            QTest.keyClick(dialog.field, Qt.Key.Key_Escape)
        elif how == "cancel":
            dialog.cancel.click()
        elif how == "tab":
            QTest.keyClick(dialog.field, Qt.Key.Key_Tab)
            assert dialog.focusWidget() is dialog.cancel
            QTest.keyClick(dialog.cancel, Qt.Key.Key_Return)
        else:
            dialog.close()

    assert prompt(cancel) is None


def test_owner_deleted_during_modal_prompt(app):
    parent = QWidget()
    QTimer.singleShot(10, parent.deleteLater)
    assert ask(parent, "sample.pdf", False) is None
    assert not isValid(parent)


def unexpected_reply(_):
    pytest.fail("Unexpected authentication callback")


@pytest.fixture
def bridge(app):
    obj = Bridge()
    obj.proc = SimpleNamespace(is_alive=lambda: True)
    obj.cancel = Event()
    obj.sent = 0
    obj.failures = []
    obj.failed.connect(obj.failures.append)

    def send(data):
        obj.sent += 1
        # Check only the shape and match, without saving any pipe bytes.
        obj.matches = json.loads(data) == dict(
            action="authenticate", challenge=4, password="  é🧪  "
        )

    obj.pipe = SimpleNamespace(send_bytes=send)
    yield obj
    obj.deleteLater()


def test_immediate_send_only_and_fresh_callback(bridge):
    replies = []
    bridge.authenticate(replies.append, 4, "  é🧪  ")
    assert bridge.sent == 1 and bridge.matches
    assert not bridge.queue and bridge.request is None
    assert "é🧪" not in repr(vars(bridge))
    bridge.authenticate(replies.append, 4, "  é🧪  ")
    assert bridge.sent == 1 and bridge.failures == [OPEN_ERROR]
    retry = dict(password_required=True, retry=True, challenge=5)
    bridge.receive(dict(data=retry))
    bridge.pump()
    assert replies == [retry] and bridge.sent == 1
    assert bridge.current is None and bridge.request is None and not bridge.queue


def test_pending_page_jump_completes_before_open_challenge(bridge):
    replies = []

    def opened(reply):
        bridge.authenticate(replies.append, reply["challenge"], "  é🧪  ")

    bridge.submit("render", replies.append, index=53)
    bridge.submit("open", opened, path="next.pdf")
    assert bridge.active == "render"
    bridge.receive({"data": {"index": 53}})
    bridge.pump()
    assert bridge.active == "open" and not bridge.queue
    bridge.receive({"data": {"password_required": True, "challenge": 4}})
    assert bridge.active == "authenticate" and bridge.matches and bridge.sent == 3
    bridge.receive({"data": {"authenticated": True}})
    assert replies == [{"index": 53}, {"authenticated": True}] and not bridge.failures


def test_credentials_never_use_generic_submit(bridge):
    bridge.submit("open", None, password="sample")
    bridge.submit("authenticate", None, challenge=4, password="sample")
    bridge.submit("authenticate", None, challenge=4)
    assert bridge.failures == [OPEN_ERROR] * 3
    assert not bridge.sent and not bridge.queue and bridge.request is None


@pytest.mark.parametrize(
    "mode", ["missing", "exited", "busy", "queued", "cancelling", "dead", "stopping"]
)
def test_unavailable_worker_preserves_existing_job(bridge, mode):
    if mode == "missing":
        bridge.proc = None
    elif mode == "exited":
        bridge.proc.is_alive = lambda: False
    elif mode == "busy":
        bridge.current = object()
        bridge.request = {"action": "render"}
    elif mode == "queued":
        bridge.queue["other",] = object()
    elif mode == "cancelling":
        bridge.cancel_pending = True
    else:
        setattr(bridge, mode, True)
    old = bridge.current, bridge.request, bridge.queue.copy()
    bridge.authenticate(unexpected_reply, 4, "sample")
    assert bridge.failures == ([] if mode in ("dead", "stopping") else [OPEN_ERROR])
    assert not bridge.sent and (bridge.current, bridge.request, bridge.queue) == old


def test_invalid_transport_input_and_sanitised_failures(bridge, capsys):
    for bad in (None, True, 0, -1, 2**63, 1.0, "4"):
        bridge.authenticate(unexpected_reply, bad, "sample")
    for bad in (None, "", "a\0b", "a\rb", "a\nb", "\ud800", "é" * 64):
        bridge.authenticate(unexpected_reply, 4, bad)
    assert not bridge.sent and bridge.failures == [OPEN_ERROR] * 14
    bridge.authenticate(unexpected_reply, 4, "sample")
    bridge.receive({"error": "sample"})

    def broken(data):
        raise OSError(data)

    bridge.pipe.send_bytes = broken
    bridge.authenticate(unexpected_reply, 5, "sample")
    assert bridge.failures == [OPEN_ERROR] * 16
    assert not bridge.queue and bridge.current is None and bridge.request is None
    assert "sample" not in repr(vars(bridge))
    assert "sample" not in str(capsys.readouterr())
