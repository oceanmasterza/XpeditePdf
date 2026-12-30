"""Compare a reusable version without restoring edits or changing either history."""

import os
from contextlib import closing
from threading import Event

import pytest
from PySide6.QtCore import QTimer

from apps.versions import Versions
from core import compare, compare_csv
from core.engine import Session
from tests.test_append import edit
from tests.test_compare_dialog import capture
from tests.test_desktop import wait
from tests.test_history_media import make_photo
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_replacement_input import original as original
from tests.test_text_choice import app as app
from tests.test_versions import command
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def save_ref(doc):
    command(doc, "keep", label="Issue 3 / East")
    (row,) = command(doc)["rows"]
    return dict(version=row["id"], label=row["label"])


def test_compare_before_restore_and_recheck(session, tmp_path):
    edit(session, "rotate", angle=90)
    ref = save_ref(session)
    edit(session, "duplicate")
    edit(session, "rotate", angle=90)
    edit(session, "undo")
    files = {file: file.read_bytes() for file in tmp_path.rglob("*.dpapi")}
    state = session.state()
    current = session.doc
    opts = dict(path=ref, revision=session.revision)
    result = compare.scan(session, Event(), None, **opts)
    assert result["working"] == 4 and result["selected"] == 3
    assert result["codes"][0] == "=" and result["codes"][-1] == "W"
    frame = dict(stamp=result["stamp"], index=1, code=result["codes"][1])
    data, image = compare.preview(session, Event(), **opts, **frame)
    assert image and data["code"] == frame["code"]
    target = tmp_path / "version.csv"
    compare_csv.save(
        session,
        Event(),
        None,
        **opts,
        stamp=result["stamp"],
        expected=compare_csv.digest(result["codes"], None),
        target=target,
    )
    assert len(target.read_text().splitlines()) == 5
    assert state == session.state() and session.doc is current and session.future
    assert files == {file: file.read_bytes() for file in tmp_path.rglob("*.dpapi")}
    command(session, "remove", token=ref["version"], label=ref["label"])
    with pytest.raises(ValueError):
        compare.preview(session, Event(), **opts, **frame)
    assert state == session.state() and session.doc is current


def test_cancel_and_bad_label_keep_active_autosave(session, tmp_path):
    edit(session, "rotate", angle=90)
    ref = save_ref(session)
    edit(session, "rotate", angle=90)
    files = {file: file.read_bytes() for file in tmp_path.rglob("*.dpapi")}
    with pytest.raises(ValueError):
        compare.scan(
            session, Event(), None, revision=session.revision, path=dict(ref, label="wrong")
        )
    stop = Event()
    with pytest.raises(InterruptedError):
        compare.scan(session, stop, lambda *_: stop.set(), revision=session.revision, path=ref)
    assert files == {file: file.read_bytes() for file in tmp_path.rglob("*.dpapi")}
    assert session.doc[0].rotation == 180 and len(command(session)["rows"]) == 1


@pytest.mark.parametrize("align", [False, True])
def test_live_compare_version(shell, source, monkeypatch, align):
    with closing(Session(source)) as doc:
        edit(doc, "rotate", angle=90)
        ref = save_ref(doc)
        doc.journal.clear()
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    ready(win)
    execute = Versions.exec

    def select(dialog):
        def click():
            dialog.items.setCurrentRow(0)
            dialog.align.setChecked(align)
            capture(dialog, f"saved-versions-{align}")
            dialog.compare.click()

        QTimer.singleShot(0, dialog, click)
        return execute(dialog)

    monkeypatch.setattr(Versions, "exec", select)
    win.saved_versions()
    try:
        wait(lambda: win.review_dialog is not None)
    except AssertionError:
        raise AssertionError(win.note.text()) from None
    dialog = win.review_dialog
    wait(lambda: not dialog.view.canvas.image.isNull())
    assert dialog.path == ref and dialog.report.codes[0] != "=" and dialog.report.align == align
    capture(dialog, f"version-diff-{align}")
    dialog.reject()
    ready(win)
    assert not win.state["dirty"] and not win.state["undo"]


def test_protected_photo_no_export_or_recovery_and_stale_stamp(original, tmp_path):
    source, ref = original
    file = tmp_path / "replacement.png"
    make_photo(file)
    with closing(Session(source)) as doc:
        doc.edit("image", 0, Event(), None, xref=ref, path=str(file))
        selected = save_ref(doc)
        doc.journal.clear()
    file.unlink()
    (version,) = tmp_path.rglob("Versions/*.dpapi")
    old = version.read_bytes()
    with closing(Session(source)) as doc:
        options = dict(revision=doc.revision, path=selected)
        result = compare.scan(doc, Event(), None, **options)
        assert result["codes"][0] == "D"
        frame = dict(index=0, stamp=result["stamp"], code="D", **options)
        data, image = compare.preview(doc, Event(), **frame)
        assert data["code"] == "D" and image
        stat = version.stat()
        os.utime(version, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        with pytest.raises(ValueError, match="changed"):
            compare.preview(doc, Event(), **frame)
        assert not doc.state()["dirty"] and not doc.journal.scan()
        assert not list(tmp_path.rglob(".history-*"))
    assert version.read_bytes() == old and list(tmp_path.rglob("*.pdf")) == [source]


def test_aligned_manual_pairs_are_rechecked_before_csv(session, tmp_path):
    edit(session, "rotate", angle=90)
    ref = save_ref(session)
    edit(session, "duplicate")
    opts = dict(revision=session.revision, path=ref, align=True)
    initial = compare.scan(session, Event(), None, **opts)
    pin = [1, 0]
    stamp = initial["stamp"]
    result = compare.scan(session, Event(), None, stamp=stamp, pin=pin, **opts)
    assert result["codes"].startswith("W")
    out = tmp_path / "pair.csv"
    compare_csv.save(
        session,
        Event(),
        None,
        **opts,
        stamp=stamp,
        expected=compare_csv.digest(result["codes"], pin),
        pin=pin,
        target=out,
    )
    assert "manual pair" in out.read_text() and ref["label"] not in out.read_text()
