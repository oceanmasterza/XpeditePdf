"""Qt narration tests with a mock or a fixed memory-only worker. Never play speakers."""

import json
import os
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QSignalSpy, QTest

from apps import read_aloud
from apps.read_aloud import ReadAloud
from apps.speech_driver import SpeechDriver
from apps.theme import style
from apps.window import Window
from core.speech_service import encode
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_speech_service import AVAILABLE, fake_process, memory_process, start
from tests.test_text_choice import Host, wait
from tests.test_text_choice import app as app
from tools.examples import build


class Driver(QObject):
    ready = Signal(object)
    state = Signal(int, str)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.requests = []
        self.done = False

    def start(self):
        pass

    def finish(self):
        self.done = True

    def send(self, command):
        self.requests.append(command)
        return True


@pytest.fixture
def panel(app, monkeypatch):
    win = Host()
    win.bridge.stopping = False
    win.state.update(count=6, can_copy=True)
    win.active = True
    win.print_job = None
    win.navigation = SimpleNamespace(active=lambda: win.active)
    win.show()
    driver = Driver()
    monkeypatch.setattr(read_aloud, "SpeechDriver", lambda: driver)
    style(win, False)
    read_aloud.start(win)
    dlg = win.findChild(ReadAloud)
    wait(dlg.isVisible)
    assert not driver.requests and not dlg.play.isEnabled()
    yield win, dlg, driver
    if win.findChild(ReadAloud):
        dlg.reject()
    win.close()
    win.deleteLater()
    QTest.qWait(15)
    assert driver.done


def page(win, *text):
    win.answer(dict(index=win.calls[-1][1]["index"], revision=5, chunks=list(text)))


def test_selection_explicit_start_pause_resume_and_stop(panel):
    win, dlg, driver = panel
    driver.ready.emit(AVAILABLE)
    assert not win.calls and not driver.requests and dlg.scope.currentData() == "selection"
    dlg.speed.setCurrentIndex(6)
    dlg.play.click()
    assert win.calls == [
        ("read_aloud", dict(index=3, revision=5, selection=[[12, 32, 52, 47, "Green"]]))
    ]
    page(win, "Green", "Second")
    assert driver.requests == [dict(action="speak", seq=1, voice="local-one", rate=3, text="Green")]
    driver.state.emit(1, "speaking")
    dlg.pause.click()
    assert driver.requests[-1] == dict(action="pause", seq=1)
    driver.state.emit(1, "paused")
    assert dlg.pause.text() == "Resume"
    dlg.pause.click()
    driver.state.emit(1, "speaking")
    assert driver.requests[-1] == dict(action="resume", seq=1)
    driver.state.emit(1, "completed")
    assert driver.requests[-1]["text"] == "Second"
    driver.state.emit(1, "completed")
    assert dlg.active == 2
    dlg.stop.click()
    assert driver.requests[-1] == dict(action="interrupt", seq=2)
    driver.state.emit(2, "completed")
    assert dlg.phase == "idle" and not dlg.preview.toPlainText() and len(win.calls) == 1


def test_pause_racing_completion_stops_between_chunks(panel):
    win, dlg, driver = panel
    driver.ready.emit(AVAILABLE)
    dlg.play.click()
    page(win, "First", "Second")
    driver.state.emit(1, "speaking")
    dlg.pause.click()
    driver.state.emit(1, "completed")
    assert dlg.phase == "paused" and dlg.active is None and len(driver.requests) == 2
    dlg.pause.click()
    assert driver.requests[-1]["text"] == "Second"


def test_remaining_skips_blank_then_refuses_unverified_text(panel):
    win, dlg, driver = panel
    driver.ready.emit(AVAILABLE)
    dlg.scope.setCurrentIndex(dlg.scope.findData("remaining"))
    dlg.play.click()
    page(win, "<speak> plain")
    assert dlg.preview.toPlainText() == "<speak> plain"
    driver.state.emit(1, "completed")
    page(win)
    assert [r[1]["index"] for r in win.calls] == [3, 4, 5]
    assert all("selection" not in r[1] for r in win.calls)
    win.answer(dict(problem="Check visibility."))
    assert dlg.phase == "idle" and "page 6" in dlg.status.text() and len(driver.requests) == 1


@pytest.mark.parametrize(
    "what", ["page", "selection", "revision", "access", "epoch", "tab", "closing", "lost"]
)
def test_interrupted_view_discards_late_passages(panel, what):
    win, dlg, driver = panel
    driver.ready.emit(AVAILABLE)
    dlg.play.click()
    if what == "page":
        win.index += 1
    elif what == "selection":
        win.canvas.selected.clear()
    elif what == "revision":
        win.state["revision"] += 1
    elif what == "access":
        win.state["can_copy"] = False
    elif what == "epoch":
        win.model.epoch += 1
    elif what == "tab":
        win.active = False
    elif what == "closing":
        dlg.reject()
        assert win.cancelled == 1
    else:
        win.bridge.fatal.emit("problem")
    page(win, "Do not speak")
    assert driver.done and not driver.requests


def test_stop_during_extraction_ignores_late_result(panel):
    win, dlg, driver = panel
    driver.ready.emit(AVAILABLE)
    dlg.play.click()
    dlg.stop.click()
    assert win.cancelled == 1
    page(win, "Not this")
    assert dlg.phase == "idle" and not driver.requests


@pytest.mark.parametrize(
    "reply",
    [
        None,
        {},
        dict(index=True, revision=5, chunks=[]),
        dict(index=3, revision=6, chunks=[]),
        dict(index=3, revision=5, chunks=["x" * 257]),
        dict(index=3, revision=5, chunks=["unverified"], ssml=True),
    ],
)
def test_malformed_document_reply_prevents_output(panel, reply):
    win, dlg, driver = panel
    driver.ready.emit(AVAILABLE)
    dlg.play.click()
    win.answer(reply)
    assert dlg.phase == "failed" and driver.done and not driver.requests


@pytest.mark.parametrize(
    "reason", ["empty", "voice", "endpoint", "unavailable", "timeout", "unknown"]
)
def test_no_voice_or_endpoint_never_uses_alternate_provider(panel, reason):
    win, dlg, driver = panel
    if reason == "empty":
        driver.ready.emit([])
    else:
        driver.failed.emit(reason)
    assert dlg.phase == "failed" and dlg.status.text() and driver.done and not win.calls


@pytest.mark.parametrize("real", [False, True])
def test_library_report_in_two_private_workers(app, monkeypatch, tmp_path, real):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = build(tmp_path)
    original = path.read_bytes()
    win = Window(editor=not real)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    style(win, not real)
    win.dark = not real
    errors = []
    driver = SpeechDriver(target=memory_process if real else fake_process)
    finished = QSignalSpy(driver.finished)
    monkeypatch.setattr(read_aloud, "SpeechDriver", lambda: driver)
    monkeypatch.setattr(win, "show_error", errors.append)
    try:
        win.show()
        win.open_file(path)
        wait(lambda: win.ready and not win.busy)
        assert not errors and win.narrate.isVisible() and win.narrate.isEnabled()
        words = win.canvas.data["words"]
        start = next(
            i for i, w in enumerate(words) if w[4] == "The" and words[i + 1][4] == "library"
        )
        win.canvas.selected = words[start : start + 5]
        win.narrate.click()
        dlg = win.findChild(ReadAloud)
        wait(lambda: dlg.phase != "loading")
        if real and dlg.phase == "failed" and "No supported local voice" in dlg.status.text():
            pytest.skip("No supported local voice")
        assert dlg.phase == "idle", dlg.status.text()
        assert dlg.scope.currentData() == "selection" and not dlg.preview.toPlainText()
        shown = []
        dlg.preview.textChanged.connect(lambda: shown.append(dlg.preview.toPlainText()))
        dlg.play.click()
        wait(lambda: dlg.phase in ("idle", "failed", "playing"))
        assert "The library is open today." in shown, (shown, dlg.status.text())
        if not real:
            dlg.pause.click()
            wait(lambda: dlg.phase == "paused")
            dlg.pause.click()
            wait(lambda: dlg.phase == "playing")
            dlg.stop.click()
        wait(lambda: dlg.phase == "idle")
        dlg.scope.setCurrentIndex(dlg.scope.findData("all"))
        dlg.play.click()
        wait(lambda: dlg.phase in ("failed", "playing", "idle"))
        if directory := os.environ.get("NARRATION_CAPTURE"):
            QTest.qWait(40)
            assert dlg.grab().save(str(Path(directory) / f"reading-{real}.png"))
        if real:
            wait(lambda: dlg.phase in ("idle", "failed"))
            assert dlg.phase == "idle" and dlg.read_count == 2 and dlg.empty == 1, dlg.status.text()
            assert any("Please check the invoice number" in x for x in shown)
            assert all("7821" not in x for x in shown)
        else:
            dlg.stop.click()
            wait(lambda: dlg.phase == "idle")
        dlg.reject()
        wait(finished.count)
        assert not errors and win.index == 0 and not win.state["dirty"] and not win.busy
        assert win.canvas.selected == words[start : start + 5]
        assert path.read_bytes() == original
    finally:
        if win.findChild(ReadAloud):
            win.findChild(ReadAloud).reject()
        if not finished.count():
            driver.finish()
            wait(finished.count)
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()


def test_external_cancel_and_stale_callback_cannot_speak(panel):
    win, dlg, driver = panel
    driver.ready.emit(AVAILABLE)
    dlg.play.click()
    old = win.reply
    win.cancelling = True
    page(win, "Cancelled")
    assert dlg.phase == "idle" and not driver.requests
    win.cancelling = False
    dlg.play.click()
    old(dict(index=3, revision=5, chunks=["Stale"]))
    assert dlg.fetching and not driver.requests
    page(win, "Latest")
    assert [r["text"] for r in driver.requests] == ["Latest"]


@pytest.mark.parametrize("key", [Qt.Key.Key_Enter, Qt.Key.Key_Return])
def test_focused_play_stop_and_hide(panel, key):
    win, dlg, driver = panel
    driver.ready.emit(AVAILABLE)
    dlg.play.setFocus()
    wait(dlg.play.hasFocus)
    QTest.keyClick(dlg.play, key)
    page(win, "First")
    driver.state.emit(1, "speaking")
    dlg.stop.setFocus()
    QTest.keyClick(dlg.stop, key)
    assert driver.requests[-1]["action"] == "interrupt"
    driver.state.emit(1, "interrupted")
    dlg.play.click()
    page(win, "New", "Do not continue")
    dlg.hide()
    driver.state.emit(2, "completed")
    assert dlg.phase == "failed" and driver.done
    assert driver.requests[-1]["text"] == "New"


@pytest.mark.parametrize("late", [False, True])
def test_parent_deletion_stops_voice_even_without_dialog_close(app, late):
    win = Host()
    win.bridge.stopping = False
    win.state.update(count=6, can_copy=True)
    win.print_job = None
    win.navigation = SimpleNamespace(active=lambda: True)
    driver = Driver()
    dlg = ReadAloud(win, read_aloud.target(win), driver)
    dlg.show()
    driver.ready.emit(AVAILABLE)
    dlg.play.click()
    reply = win.reply
    if not late:
        page(win, "Active")
    assert not driver.done
    win.deleteLater()
    wait(lambda: driver.done)
    if late:
        reply(dict(index=3, revision=5, chunks=["Do not read"]))
        assert not driver.requests


@pytest.mark.parametrize("resume", [False, True])
def test_stop_cancels_unsent_passages_and_resume(app, resume):
    driver = SpeechDriver(target=fake_process)
    sent = []
    replies = []

    class Pipe:
        def send_bytes(self, raw):
            message = json.loads(raw)
            action = message["action"]
            sent.append(action)
            if action == "voices":
                self.answer = dict(voices=AVAILABLE)
            else:
                assert len(sent) < 8
                self.answer = dict(
                    seq=message["seq"],
                    state={"speak": "speaking", "pause": "paused", "interrupt": "interrupted"}[
                        action
                    ],
                )

        def poll(self, *args):
            return True

        def recv_bytes(self, limit):
            return encode(self.answer)

    def stop():
        assert driver.send(dict(action="interrupt", seq=1))

    def ready(items):
        assert driver.send(start())
        if resume:
            assert driver.send(dict(action="pause", seq=1))
        else:
            stop()

    def state(seq, status):
        replies.append((seq, status))
        if status == "paused":
            assert driver.send(dict(action="resume", seq=1))
            stop()
        if status == "interrupted":
            assert driver.send(start(2))
        if seq == 2:
            driver.finish()

    driver.ready.connect(ready)
    driver.state.connect(state)
    driver.process(Pipe())
    assert sent == (
        ["voices", "speak", "pause", "interrupt", "speak"] if resume else ["voices", "speak"]
    )
    assert replies[-2:] == [(1, "interrupted"), (2, "speaking")]


@pytest.mark.parametrize(("text", "expected"), [("block", "timeout"), ("fault", "failed")])
def test_unresponsive_or_failed_voice_is_reaped(app, text, expected):
    driver = SpeechDriver(target=fake_process)
    ready, errors, done = (
        QSignalSpy(signal) for signal in (driver.ready, driver.failed, driver.finished)
    )
    driver.start()
    try:
        wait(ready.count)
        assert driver.send(start(text=text))
        if text == "block":
            wait(driver.inbox.empty)
            QTest.qWait(100)
            assert driver.send(dict(action="interrupt", seq=1))
        before = monotonic()
        wait(done.count)
        assert monotonic() - before < 4
        assert errors.count() == 1 and errors.at(0) == [expected]
    finally:
        if not done.count():
            driver.finish()
            wait(done.count)
