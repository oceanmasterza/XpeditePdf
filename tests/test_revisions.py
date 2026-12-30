"""Single-replay history jumps should keep undo, redo and the journal consistent."""

from contextlib import closing
from threading import Event
from types import SimpleNamespace

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QItemSelectionModel, QTimer
from PySide6.QtWidgets import QPushButton

from apps.revisions import EditHistory, start
from core.engine import Session
from core.revisions import CHUNK, describe
from tests.test_append import edit
from tests.test_extract_choice import app as app
from tests.test_number_pages_dialog import editor as editor
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def history(doc):
    return describe(doc, Event(), revision=doc.revision)


def jump(doc, step):
    return edit(doc, "restore_step", revision=doc.revision, step=step)


def test_jump_and_branch_after_save(session, source, tmp_path, monkeypatch):
    before = source.read_bytes()
    edit(session, "rotate", angle=90)
    edit(session, "reverse", first=0, last=2)
    session.save(tmp_path / "Earlier.pdf", Event())
    edit(session, "duplicate")
    edit(session, "number_pages", first=1, last=4, template="Site secret", position="top-left")
    data = history(session)
    assert (data["baseline"], data["current"], data["latest"]) == (2, 4, 4)
    assert data["rows"][-1] == ["Add header", "2-4"] and "secret" not in str(data)
    checkpoints = []
    original = session.journal.write

    def write(past, cancel):
        checkpoints.append(len(past))
        original(past, cancel=cancel)

    monkeypatch.setattr(session.journal, "write", write)
    assert jump(session, 1)["dirty"]
    assert checkpoints == [1] and session.doc[0].rotation == 90
    assert not jump(session, 2)["dirty"]
    assert "Site secret" in session.future[0]["template"]
    assert jump(session, 4)["numbered"]
    assert len(session.doc) == 4 and "Site secret" in session.doc[2].get_text()
    assert jump(session, 0)["redo"] and len(session.doc) == 3
    edit(session, "redo")
    assert session.doc[0].rotation == 90
    edit(session, "rotate", angle=180)
    assert history(session)["baseline"] is None
    assert history(session)["latest"] == 2 and not session.future
    session.save(tmp_path / "Branch.pdf", Event())
    with PdfReader(tmp_path / "Branch.pdf", strict=True) as reader:
        assert reader.pages[0].rotation == 270 and len(reader.pages) == 3
    assert source.read_bytes() == before


def test_recovery_and_rollback(session, source, monkeypatch, tmp_path):
    for _ in range(4):
        edit(session, "rotate", angle=90)
    jump(session, 2)
    old = history(session)
    (entry,) = tmp_path.rglob("*.dpapi")
    snapshot = entry.read_bytes()
    for step in (2, 5, -1, False, 1.0, "1"):
        with pytest.raises(ValueError):
            jump(session, step)
    with pytest.raises(ValueError):
        edit(session, "restore_step", revision=session.revision - 1, step=1)
    stop = Event()
    stop.set()
    with pytest.raises(InterruptedError):
        session.edit("restore_step", 0, stop, None, revision=session.revision, step=1)

    def fail(*_, **__):
        raise OSError("Disk full")

    monkeypatch.setattr(session.journal, "write", fail)
    with pytest.raises(OSError):
        jump(session, 3)
    assert (
        old == history(session)
        and entry.read_bytes() == snapshot
        and session.doc[0].rotation == 180
    )
    session.close()
    with closing(Session(source)) as recovered:
        (record,) = recovered.journal.scan()
        recovered.recover(record["id"], Event())
        assert recovered.doc[0].rotation == 180
        assert history(recovered)["latest"] == 2


def test_window_near_boundary():
    doc = SimpleNamespace(
        past=[{"kind": "rotate", "page": 1}] * CHUNK,
        future=[{"kind": "replace", "page": 2, "text": "private"}],
        reason="",
        revision=8,
        saved=(),
        unchanged=lambda: None,
    )
    assert history(doc)["rows"] == [["Rotate page", "2"], ["Replace text", "3"]]
    data = describe(doc, Event(), revision=8, focus=0)
    assert data["offset"] == 0 and len(data["rows"]) == CHUNK
    assert data["rows"][0] == ["Original document", ""]


def test_history_on_live_worker(shell, source, monkeypatch):
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    ready(win)
    for _ in range(3):
        win.rotate.click()
        ready(win)
    seen = []
    execute = EditHistory.exec

    def choose(dialog):
        seen.append(dialog.entries["current"])
        dialog.jump(0 if len(seen) == 1 else 3)

        def confirm():
            seen.append(
                dialog.go.isVisible()
                and any(
                    b.text() == "Cancel" and b.isVisible() for b in dialog.findChildren(QPushButton)
                )
            )
            dialog.go.click()

        QTimer.singleShot(0, dialog, confirm)
        return execute(dialog)

    monkeypatch.setattr(EditHistory, "exec", choose)
    for step in (0, 3):
        previous = win.state["revision"]
        menu = win.build_pages_menu()
        try:
            next(a for a in menu.actions() if a.text() == "Edit history\u2026").trigger()
        finally:
            menu.deleteLater()
        from tests.test_desktop import wait

        wait(lambda: win.state.get("revision", 0) > previous and not win.busy)
        ready(win)
        assert win.state["dirty"] == bool(step)
        assert win.state["redo"] == (step == 0)
    assert seen == [3, True, 0, True]


def test_saved_step_and_chunk_navigation(editor, app):
    rows = [["Move page", "10 to 4"]] * 12
    data = dict(
        offset=CHUNK,
        latest=CHUNK + 11,
        current=CHUNK + 3,
        focus=CHUNK + 3,
        baseline=CHUNK + 3,
        rows=rows,
    )
    dialog = EditHistory(editor, data)
    dialog.show()
    try:
        app.processEvents()
        assert dialog.table.model().index(3, 3).data() == "Current, Saved"
        assert not dialog.go.isEnabled()
        dialog.jump(CHUNK + 9)
        assert dialog.go.isEnabled() and dialog.status.text() == "Redo 6 changes"
        assert dialog.go.isVisible()
        next(b for b in dialog.findChildren(QPushButton) if b.text() == "Earlier").click()
        assert dialog.browse == CHUNK - 1 and not dialog.isVisible()
    finally:
        dialog.deleteLater()


@pytest.mark.parametrize("changed", ["before", "during", "cancel"])
def test_stale_or_cancelled_selection(editor, monkeypatch, changed):
    def submit(action, callback, title, **kwargs):
        assert action == "edit_history"
        if changed == "before":
            editor.state["revision"] += 1
        callback(
            dict(
                offset=0,
                latest=1,
                current=1,
                focus=1,
                baseline=None,
                rows=[["Original document", ""], ["Rotate page", "1"]],
                revision=kwargs["revision"],
            )
        )

    def execute(dialog):
        assert changed != "before"
        dialog.jump(0)
        if changed == "during":
            editor.state["revision"] += 1
        return 0 if changed == "cancel" else 1

    editor.job = submit
    monkeypatch.setattr(EditHistory, "exec", execute)
    start(editor)
    assert editor.edits == []


def test_accessible_history_selection_overrides_cursor_and_rechecks_at_activation(editor, app):
    data = dict(
        offset=CHUNK,
        latest=CHUNK + 5,
        current=CHUNK + 3,
        focus=CHUNK + 3,
        baseline=None,
        rows=[["Rotate", "1"]] * 6,
    )
    dialog = EditHistory(editor, data)
    dialog.show()
    try:
        app.processEvents()
        selection = dialog.table.selectionModel()
        choose = QItemSelectionModel.SelectionFlag.ClearAndSelect
        assert dialog.table.currentIndex().row() == 3
        selection.select(dialog.table.model().index(1, 2), choose)
        assert dialog.table.currentIndex().row() == 1
        selection.setCurrentIndex(
            dialog.table.model().index(3, 0), QItemSelectionModel.SelectionFlag.NoUpdate
        )
        assert dialog.table.currentIndex().row() == 3
        assert dialog.restore == CHUNK + 1 and dialog.go.isEnabled()
        assert dialog.status.text() == "Undo 2 changes"
        selection.clearSelection()
        assert not dialog.go.isEnabled() and dialog.restore is None
        selection.select(dialog.table.model().index(5, 0), choose)
        assert dialog.status.text() == "Redo 2 changes"
        selection.blockSignals(True)
        try:
            selection.clearSelection()
            dialog.accept()
            assert dialog.isVisible() and dialog.restore is None
        finally:
            selection.blockSignals(False)
        dialog.jump(CHUNK + 1)
        dialog.go.click()
        assert dialog.restore == CHUNK + 1 and not dialog.isVisible()
    finally:
        dialog.deleteLater()
