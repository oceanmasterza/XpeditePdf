"""Named local versions must outlive autosave and never consume earlier work."""

from contextlib import closing
from threading import Event

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QItemSelectionModel, QTimer
from PySide6.QtWidgets import QMessageBox

from apps.versions import Versions
from core.engine import Session
from core.recovery import RecoveryError
from core.versions import manage
from tests.test_append import edit
from tests.test_desktop import wait
from tests.test_history_media import make_photo
from tests.test_replacement_input import original as original
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def command(doc, action="list", **options):
    return manage(doc, Event(), revision=doc.revision, command=action, **options)


def test_repeat_restore_survives_branch_and_discard(source, tmp_path):
    before = source.read_bytes()
    with closing(Session(source)) as doc:
        assert not command(doc)["rows"]
        with pytest.raises(ValueError):
            command(doc, "keep", label="Empty")
        edit(doc, "rotate", angle=90)
        edit(doc, "duplicate")
        command(doc, "keep", label="Courtyard estimate")
        (row,) = command(doc)["rows"]
        assert row["label"] == "Courtyard estimate" and row["steps"] == 2
        assert doc.state()["dirty"]
        edit(doc, "undo")
        edit(doc, "rotate", angle=180)
        with pytest.raises(ValueError, match="fresh"):
            command(doc, "restore", token=row["id"])
        doc.save(tmp_path / "Branch.pdf", Event())
        assert not doc.state()["dirty"]
    (version,) = tmp_path.rglob("Versions/*.dpapi")
    data = version.read_bytes()
    assert b"Courtyard" not in data and source.name.encode() not in data
    for i in range(2):
        with closing(Session(source)) as restored:
            assert not restored.journal.scan()
            state = command(restored, "restore", token=row["id"])
            assert state["dirty"] and state["undo"] and len(restored.doc) == 4
            assert restored.doc[0].rotation == 90
            assert len(list(tmp_path.rglob("Recovery/*.dpapi"))) == 1
            if i == 0:
                restored.journal.clear()
            else:
                restored.save(tmp_path / "Earlier.pdf", Event())
        assert version.read_bytes() == data
    with PdfReader(tmp_path / "Earlier.pdf", strict=True) as reader:
        assert reader.pages[0].rotation == 90 and len(reader.pages) == 4
    with closing(Session(source)) as doc:
        with pytest.raises(ValueError):
            command(doc, "remove", token=row["id"], label="wrong")
        assert version.read_bytes() == data
        command(doc, "remove", token=row["id"], label=row["label"])
        assert not command(doc)["rows"]
    assert source.read_bytes() == before and not version.exists()


def test_image_version_after_input_disappears(original, tmp_path):
    source, ref = original
    photo = tmp_path / "large.png"
    raw = make_photo(photo)
    with closing(Session(source)) as doc:
        doc.edit("image", 0, Event(), None, xref=ref, path=str(photo))
        command(doc, "keep", label="Photo")
        (entry,) = command(doc)["rows"]
        doc.journal.clear()
    photo.unlink()
    with closing(Session(source)) as doc:
        command(doc, "restore", token=entry["id"])
        assert doc.past[0]["image"].read() == raw
        command(doc, "remove", token=entry["id"], label="Photo")
    with closing(Session(source)) as doc:
        (item,) = doc.journal.scan()
        doc.recover(item["id"], Event())
        assert doc.past[0]["image"].read() == raw
        doc.save(tmp_path / "Recovered.pdf", Event())
    assert not list(tmp_path.rglob("*.dpapi"))


def test_reject_stale_invalid_cancel_and_damaged_version(source, tmp_path):
    with closing(Session(source)) as doc:
        edit(doc, "rotate", angle=180)
        for name in ("   ", "x" * 81, "a\nb"):
            with pytest.raises(ValueError):
                command(doc, "keep", label=name)
        with pytest.raises(ValueError):
            manage(doc, Event(), revision=0, command="keep", label="Stale")
        stop = Event()
        stop.set()
        with pytest.raises(InterruptedError):
            manage(doc, stop, revision=doc.revision, command="keep", label="Cancelled")
        assert command(doc)["rows"] == []
        command(doc, "keep", label="Important")
        (item,) = command(doc)["rows"]
        doc.journal.clear()
    (file,) = tmp_path.rglob("Versions/*.dpapi")
    raw = file.read_bytes()
    with closing(Session(source)) as doc:
        for damaged in (raw[:-1], b"bad"):
            file.write_bytes(damaged)
            with pytest.raises(RecoveryError):
                command(doc, "restore", token=item["id"])
            assert not doc.past and not doc.future and not doc.state()["dirty"]
            assert file.read_bytes() == damaged
        assert command(doc) == dict(rows=[], unavailable=1)


def test_versions_editor_worker(shell, source, tmp_path, monkeypatch):
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    ready(win)
    win.rotate.click()
    ready(win)
    seen = []
    execute = Versions.exec

    def select(dialog):
        def click():
            seen.append((dialog.items.count(), dialog.isVisible()))
            dialog.name.setText("Edited plan")
            dialog.keep.click()

        QTimer.singleShot(0, dialog, click)
        return execute(dialog)

    monkeypatch.setattr(Versions, "exec", select)
    win.saved_versions()
    wait(lambda: seen and not win.busy and list(tmp_path.rglob("Versions/*.dpapi")))
    assert seen == [(0, True)]
    assert win.state["dirty"]


def test_restore_and_confirm_removal_on_live_worker(shell, source, tmp_path, monkeypatch):
    with closing(Session(source)) as doc:
        edit(doc, "duplicate")
        command(doc, "keep", label="Draft copy")
        doc.journal.clear()
    (file,) = tmp_path.rglob("Versions/*.dpapi")
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    ready(win)
    choices = []
    execute = Versions.exec

    def select(dialog):
        def click():
            dialog.items.setCurrentRow(0)
            choices.append(
                (dialog.restore.isEnabled(), dialog.remove.isEnabled(), dialog.items.item(0).text())
            )
            if len(choices) == 1:
                dialog.restore.click()
            else:
                dialog.remove.click()

        QTimer.singleShot(0, dialog, click)
        return execute(dialog)

    monkeypatch.setattr(Versions, "exec", select)
    menu = win.build_pages_menu()
    try:
        next(
            action for action in menu.actions() if action.text() == "Saved versions\u2026"
        ).trigger()
    finally:
        menu.deleteLater()
    wait(lambda: win.state["dirty"] and not win.busy)
    ready(win)
    assert win.state["count"] == 4 and choices[0][:2] == (True, True)
    assert "Draft copy" in choices[0][2] and file.exists()
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes]
    asked = []

    def confirm(box):
        asked.append((box.text(), box.defaultButton().text()))
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    win.saved_versions()
    wait(lambda: len(asked) == 1 and not win.busy)
    assert file.exists() and choices[1][:2] == (False, True)
    win.saved_versions()
    wait(lambda: len(asked) == 2 and not win.busy)
    assert all("Draft copy" in title and "Cancel" in default for title, default in asked)
    assert not file.exists() and win.state["dirty"] and win.state["count"] == 4
    assert list(tmp_path.rglob("Recovery/*.dpapi"))


def test_changed_source_and_busy_version(source, tmp_path):
    from core.versions import _Version

    with closing(Session(source)) as doc:
        edit(doc, "rotate", angle=90)
        command(doc, "keep", label="Keep locked")
        (entry,) = command(doc)["rows"]
        doc.journal.clear()
        with closing(_Version(source, doc.stamp)) as held:
            held.claim(entry["id"])
            assert not command(doc)["rows"]
            with pytest.raises(RecoveryError):
                command(doc, "remove", token=entry["id"], label=entry["label"])
    with source.open("ab") as out:
        out.write(b"\n% check changed original\n")
    with closing(Session(source)) as doc:
        assert command(doc) == dict(rows=[], unavailable=1)
        with pytest.raises(RecoveryError):
            command(doc, "restore", token=entry["id"])
        assert not doc.state()["dirty"]
    assert len(list(tmp_path.rglob("Versions/*.dpapi"))) == 1


def test_cancelled_version_and_failed_restore_keep_autosave(session, tmp_path, monkeypatch):
    from core import recovery

    edit(session, "rotate", angle=90)
    (working,) = tmp_path.rglob("Recovery/*.dpapi")
    data = working.read_bytes()
    stop = Event()
    flush = recovery.os.fsync

    def cancel_after_flush(fd):
        flush(fd)
        stop.set()

    with monkeypatch.context() as patch:
        patch.setattr(recovery.os, "fsync", cancel_after_flush)
        with pytest.raises(InterruptedError):
            manage(session, stop, revision=session.revision, command="keep", label="Cancelled")
    assert working.read_bytes() == data and not command(session)["rows"]
    command(session, "keep", label="Prior")
    (entry,) = command(session)["rows"]
    with closing(Session(session.path)) as other:

        def fail(*args, **kwargs):
            raise RecoveryError("simulated write failure")

        monkeypatch.setattr(other.journal, "write", fail)
        with pytest.raises(RecoveryError):
            command(other, "restore", token=entry["id"])
        assert not other.past and other.doc[0].rotation == 0 and not other.state()["dirty"]
        assert command(other)["rows"] == [entry]
    assert working.read_bytes() == data


@pytest.mark.parametrize("action", ["restore", "compare", "remove"])
def test_version_action_follows_accessible_selection_not_keyboard_cursor(shell, source, action):
    (win,) = shell.open_paths(source)
    ready(win)
    rows = [
        dict(label=name, id=token, size=100, steps=1, modified_ns=1_700_000_000_000_000_000)
        for name, token in (("First", "a" * 32), ("Second", "b" * 32))
    ]
    dialog = Versions(win, dict(rows=rows, unavailable=0))
    try:
        dialog.items.setCurrentRow(0)
        selection = dialog.items.selectionModel()
        selection.select(
            dialog.items.model().index(1, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect
        )
        assert dialog.items.currentRow() == 0
        assert dialog.items.selectedItems() == [dialog.items.item(1)]
        button = getattr(dialog, action)
        assert button.isEnabled()
        button.click()
        assert dialog.request["token"] == rows[1]["id"]
        assert dialog.request["label"] == "Second"
    finally:
        dialog.deleteLater()


def test_version_focus_alone_cannot_remove_a_record(shell, source):
    (win,) = shell.open_paths(source)
    ready(win)
    row = dict(label="One", id="a" * 32, size=100, steps=1, modified_ns=1_700_000_000_000_000_000)
    dialog = Versions(win, dict(rows=[row], unavailable=0))
    try:
        dialog.items.setCurrentRow(0)
        dialog.items.clearSelection()
        assert dialog.items.currentRow() == 0
        assert not any(b.isEnabled() for b in (dialog.restore, dialog.compare, dialog.remove))
        dialog.remove.click()
        assert dialog.request is None
    finally:
        dialog.deleteLater()
