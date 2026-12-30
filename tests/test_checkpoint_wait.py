"""Hold a real Editor checkpoint on either side of publication, without timed sleeps."""

import multiprocessing
import os
from contextlib import closing
from functools import partial
from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QMessageBox

from apps.window import Window
from core.recovery import Journal
from core.storage import identity
from core.worker import DocumentWorker
from tests.test_desktop import app as app
from tests.test_desktop import wait

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows recovery journal")


def _hold_checkpoint(stage, armed, reached, resume, pipe, cancel, discarded):
    from core import recovery, worker

    write = recovery._atomic_write

    def checkpoint(destination, payload, signal):
        if not armed.is_set():
            return write(destination, payload, signal)
        armed.clear()
        name = "replace" if stage == "published" else "fsync"
        operation = getattr(recovery.os, name)

        def delayed(*args):
            result = operation(*args)
            reached.set()
            if not resume.wait(15):
                raise TimeoutError("Test did not release the recovery writer.")
            if stage == "failure":
                raise OSError("Simulated delayed flush failure")
            return result

        with patch.object(recovery.os, name, delayed):
            return write(destination, payload, signal)

    recovery._atomic_write = checkpoint
    worker.run(pipe, cancel, discarded)


@pytest.mark.parametrize(
    "stage,kind,feedback",
    [
        ("flushing", "rotate", None),
        ("failure", "rotate", None),
        ("published", "rotate", "Use Undo"),
        ("published", "undo", "Use Redo"),
        ("published", "redo", "Use Undo"),
        ("published", "restore_step", "Use Edit history"),
        ("success", "rotate", None),
    ],
)
def test_checkpoint_commit_boundary(app, tmp_path, source, monkeypatch, stage, kind, feedback):
    original = source.read_bytes()
    ctx = multiprocessing.get_context("spawn")
    armed, reached, resume = (ctx.Event() for _ in range(3))
    target = partial(_hold_checkpoint, stage, armed, reached, resume)
    warnings = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: warnings.append(box.text()))
    editor = Window(editor=True, worker=DocumentWorker(target=target))
    editor.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    messages = []
    notify = editor.notify

    def observe(text):
        messages.append(text)
        notify(text)

    monkeypatch.setattr(editor, "notify", observe)
    try:
        editor.show()
        editor.open_file(source)
        wait(lambda: editor.ready and not editor.busy)
        editor.edit("rotate", angle=90)
        wait(lambda: editor.ready and not editor.busy and editor.state["dirty"])
        if kind != "rotate":
            editor.edit("rotate", angle=90)
            wait(lambda: editor.ready and not editor.busy)
            if kind == "redo":
                editor.edit("undo")
                wait(lambda: editor.ready and not editor.busy)
        state = editor.state.copy()
        (checkpoint,) = tmp_path.rglob("*.dpapi")
        before = checkpoint.read_bytes()

        messages.clear()
        armed.set()
        options = {
            "rotate": {"angle": 90},
            "restore_step": {"revision": state["revision"], "step": 1},
        }
        editor.edit(kind, **options.get(kind, {}))
        wait(reached.is_set)
        # Dispatch another Qt event while the worker is held. The UI cannot
        # advertise success until the worker has acknowledged this edit.
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        wait(lambda: ticks)
        wait(lambda: "Saving recovery data…" in messages)
        assert "Saving recovery data" in editor.note.accessibleName()
        assert editor.busy and editor.cancel.isEnabled() and editor.cancel.isVisible()
        assert editor.state == state
        assert (checkpoint.read_bytes() != before) == (stage == "published")
        assert not any("applied" in text.lower() for text in messages)
        if stage in ("flushing", "published"):
            editor.cancel.click()
            assert editor.cancelling and editor.busy
            assert "cancelling" in messages[-1].lower()
        resume.set()
        wait(lambda: editor.ready and not editor.busy)
        committed = stage in ("success", "published")
        assert editor.state["revision"] == state["revision"] + int(committed)
        assert (checkpoint.read_bytes() != before) == committed
        if feedback:
            assert "before cancellation" in editor.note.text()
            assert feedback in editor.note.accessibleName()
        else:
            assert "before cancellation" not in editor.note.text()
            assert any("applied" in text.lower() for text in messages) == committed
        if not committed:
            assert editor.state == state
        if stage == "failure":
            wait(lambda: warnings)
            assert "protect" in warnings[0].lower()
        else:
            assert not warnings
        assert not list(checkpoint.parent.glob("*.tmp"))
        assert source.read_bytes() == original
    finally:
        resume.set()
        editor.bridge.stop()
        editor.hide()
        editor.deleteLater()
        app.processEvents()

    # Reopen the protected history from a different journal owner.
    with closing(Journal(source, identity(source))) as reader:
        (entry,) = reader.scan()
        history = reader.claim(entry["id"])
        assert len(history) == 1 + int(committed and kind in ("rotate", "redo"))
        assert all(op["kind"] == "rotate" and op["angle"] == 90 for op in history)
        reader.clear()
    assert not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("result", ["fast", "error", "duplicate", "wrong_action"])
def test_recovery_feedback_is_scoped_to_one_edit(app, result):
    from apps.bridge import Bridge

    bridge = Bridge()
    observed = []
    bridge.active = "render" if result == "wrong_action" else "edit"
    bridge.current = lambda _: observed.append("finished")
    bridge.failed.connect(lambda _: observed.append("failed"))
    bridge.checkpoint_wait.connect(lambda: observed.append("saving"))
    bridge.receive({"checkpoint": True})
    if result == "duplicate":
        wait(lambda: observed)
        assert observed == ["saving"]
        bridge.receive({"checkpoint": True})
    elif result in ("fast", "error"):
        bridge.receive({"data": {}} if result == "fast" else {"error": "failed"})
        assert not bridge.checkpoint_timer.isActive()
        assert observed == ["finished" if result == "fast" else "failed"]
    assert bridge.dead == (result in ("duplicate", "wrong_action"))
    bridge.stop()
