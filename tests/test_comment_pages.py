"""Cross-page comment navigation in the actual Reader and Editor."""

import json
import os
from pathlib import Path

import pymupdf as pdf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from apps.comment_list import CommentList
from apps.document_comments import verified
from apps.review_marks import ReviewMarks
from tests.test_command_palette import execute, open_from, query
from tests.test_ink_notice import _page
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait


@pytest.fixture
def document(tmp_path, editor):
    path = tmp_path / "Review.pdf"
    with pdf.open() as doc:
        for index in range(6):
            page = doc.new_page()
            page.insert_text((50, 65), f"Sheet {index + 1}")
            if index in (1, 2, 4):
                note = page.add_text_annot((110, 75), f"Check sheet {index + 1}")
                if index == 2:
                    note.set_flags(pdf.PDF_ANNOT_IS_HIDDEN)
        doc.save(path)
    original = path.read_bytes()
    editor.open_file(path)
    wait(lambda: editor.ready and not editor.busy)
    yield editor
    assert path.read_bytes() == original


def review(app, win, index):
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    dialog = app.activeModalWidget()
    assert win.ready and win.index == win.canvas.data["index"] == index
    assert dialog.comment.value() == f"Check sheet {index + 1}"
    assert dialog.comment.isReadOnly()
    return dialog


@pytest.mark.parametrize("flow", [False, True])
def test_filter_document_and_open_exact_mark(document, app, flow):
    win = document
    if flow:
        win.toggle_editor()
        win.scroll_mode.click()
        wait(lambda: win.ready and win.flow)
    win.activateWindow()
    QTest.qWait(30)
    palette = open_from(win.comments)
    assert query(palette, "all comments").key == "Ctrl+Alt+C"
    execute(palette)
    wait(lambda: isinstance(app.activeModalWidget(), CommentList))
    dialog = win.review_dialog
    assert dialog.model.rowCount() == 2
    dialog.search.setText("SHEET 5")
    assert dialog.selected() == 1 and dialog.model.rowCount() == 1
    dialog.go.click()
    review(app, win, 4).close_button.click()
    assert win.review_dialog is None and not win.state["dirty"]


def test_open_large_imported_comment_in_parts(editor, app, tmp_path):
    path = tmp_path / "Long comment.pdf"
    comment = "A" * 1_999_996 + "Tail"
    with pdf.open() as doc:
        page = doc.new_page()
        page.add_text_annot((100, 100), comment)
        page.add_text_annot((120, 120), "")
        doc.save(path, deflate=True)
    editor.open_file(path)
    wait(lambda: editor.ready and not editor.busy)
    editor.all_comments()
    wait(lambda: isinstance(app.activeModalWidget(), CommentList))
    d = editor.review_dialog
    d.search.setText("Tail")
    assert d.model.rowCount() == 1
    d.go.click()
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    current = app.activeModalWidget()
    assert current.part.isVisible() and current.part.value() == current.part.maximum()
    assert current.comment.value() == comment[488 * 4096 :]
    current.part.setValue(1)
    assert current.comment.value() == comment[:4096]
    assert not current.dirty and not current.go.isEnabled()
    current.marks.setCurrentIndex(current.model.index(1))
    assert not current.part.isVisible() and not current.comment.value()
    current.close_button.click()
    assert not editor.state["dirty"]


@pytest.mark.parametrize("filtered", [True, False])
def test_save_matching_comments(document, app, monkeypatch, tmp_path, filtered):
    win = document
    if filtered:
        win.toggle_editor()
    win.edit("note", point=[120, 80], comment="Pending")
    wait(lambda: win.ready and win.state["revision"] == 1)
    win.all_comments()
    wait(lambda: isinstance(app.activeModalWidget(), CommentList))
    d = win.review_dialog
    d.search.setText("no such comment")
    assert not d.export.isEnabled()
    d.search.setText("sheet 5" if filtered else "")
    target = tmp_path / "Report.json"
    occupied = tmp_path / "Keep.json"
    occupied.write_bytes(b"preserve")
    choices = iter(["", str(tmp_path / "Wrong.pdf"), str(occupied), str(target.with_suffix(""))])
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (next(choices), ""))
    d.export.click()
    assert d.isVisible() and not win.busy
    d.export.click()
    assert ".json" in d.detail.text()
    d.export.click()
    wait(lambda: not win.busy)
    assert "already in use" in d.detail.text() and occupied.read_bytes() == b"preserve"
    assert d.export.isEnabled() and d.model.rowCount() == (1 if filtered else 3)
    d.export.click()
    wait(lambda: not win.busy and win.review_dialog is None)
    expected = [
        {"page": 1, "type": "Text", "comment": "Pending"},
        {"page": 2, "type": "Text", "comment": "Check sheet 2"},
        {"page": 5, "type": "Text", "comment": "Check sheet 5"},
    ]
    assert json.loads(target.read_bytes()) == {"marks": expected[-1:] if filtered else expected}
    assert win.state["revision"] == 1 and win.state["dirty"]


@pytest.mark.parametrize("fault", ["cancel", "reset", "change", "malformed", "late"])
def test_export_cancel_and_stale_dialog(document, app, tmp_path, monkeypatch, fault):
    win = document
    win.all_comments()
    wait(lambda: isinstance(app.activeModalWidget(), CommentList))
    d = win.review_dialog
    target = tmp_path / "Review.json"
    calls = {}
    interrupted = []

    def choose(*args, **kwargs):
        if fault == "reset":
            win.model.modelReset.emit()
        elif fault == "change":
            d.search.setText("sheet 5")
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    monkeypatch.setattr(
        win.bridge, "submit", lambda action, done, **opts: calls.update({action: done})
    )
    monkeypatch.setattr(win.bridge, "interrupt", lambda: interrupted.append(True))
    d.export.click()
    if fault in ("reset", "change"):
        assert not calls and not win.busy
        if fault == "change":
            assert "list changed" in d.detail.text()
            d.reject()
    else:
        assert win.busy and not d.go.isEnabled() and not d.export.isEnabled()
        if fault in ("cancel", "late"):
            d.dismiss.click()
            assert interrupted == [True] and win.review_dialog is None
        calls["comment_export"]({"rows": 2 if fault == "late" else True})
        assert ("Saved 2 marks" if fault == "late" else "Could not confirm") in win.note.toolTip()
    assert not target.exists() and not win.busy and not win.review_dialog


def test_current_page_second_pending_note_and_undo(document, app):
    win = document
    for revision, text in enumerate(("North", "South"), 1):
        win.edit("note", point=[120, 80 * revision], comment=text)
        wait(lambda: win.ready and win.state["revision"] == revision)
    win.activateWindow()
    QTest.qWait(30)
    QTest.keyClick(
        win.canvas,
        Qt.Key.Key_C,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
    )
    wait(lambda: isinstance(app.activeModalWidget(), CommentList))
    d = win.review_dialog
    assert d.model.rowCount() == 4
    d.search.setText("South")
    d.go.click()
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    current = app.activeModalWidget()
    assert current.row == 1 and current.comment.value() == "South"
    assert not current.comment.isReadOnly() and win.index == 0
    current.close_button.click()
    win.edit("undo")
    wait(lambda: win.ready and win.state["revision"] == 3)
    win.all_comments()
    wait(lambda: isinstance(app.activeModalWidget(), CommentList))
    assert win.review_dialog.model.rowCount() == 3
    win.review_dialog.reject()
    assert win.review_dialog is None


@pytest.mark.parametrize("fault", ["cancel", "stale", "mismatch", "empty", "reset"])
def test_list_cancellation_and_stale_replies(document, app, monkeypatch, fault):
    win = document
    calls = {}
    monkeypatch.setattr(
        win.bridge, "submit", lambda action, done, **opts: calls.update({action: done})
    )
    monkeypatch.setattr(win.bridge, "interrupt", lambda: None)
    win.all_comments()
    if fault == "cancel":
        win.cancel.click()
    if fault == "stale":
        win.model.epoch += 1
    rows = [] if fault == "empty" else [[0, "Text", "First"]]
    calls["document_marks"](dict(rows=rows, authors=[""] * len(rows)))
    if fault == "mismatch":
        win.review_dialog.go.click()
        calls["marks"](dict(marks=[dict(kind="Text", comment="Changed", identifier=None)]))
        assert "changed" in win.note.toolTip()
    elif fault == "reset":
        win.model.modelReset.emit()
    elif fault == "cancel":
        assert "cancelled" in win.note.toolTip()
    elif fault == "empty":
        assert "No visible" in win.note.toolTip()
    assert not app.activeModalWidget() and win.review_dialog is None
    assert win.index == 0 and not win.busy and not win.state["dirty"]


@pytest.mark.parametrize(
    "rows",
    [
        None,
        [[]],
        [[0, "Text", None]],
        [[False, "Text", ""]],
        [[6, "Text", ""]],
        [[0, "Widget", ""]],
        [[1, "Text", ""], [0, "Text", ""]],
        [[0, "Ink", "x" * 1_000_001]] * 2,
        [[0, "Text", ""]] * 50_001,
    ],
)
def test_invalid_document_rows(rows):
    with pytest.raises(ValueError):
        verified({"rows": rows, "authors": [""] * len(rows or [])}, 6)


@pytest.mark.parametrize("authors", [None, [], [1], ["x", "y"], ["a" * 513], ["\0"], ["\ud800"]])
def test_invalid_author_metadata(authors):
    with pytest.raises(ValueError):
        verified({"rows": [[0, "Text", "comment"]], "authors": authors}, 1)


def test_unreadable_author_keeps_comments_accessible(editor, app, tmp_path, monkeypatch):
    path, target = tmp_path / "Legacy.pdf", tmp_path / "Notes.json"
    with pdf.open() as doc:
        page = doc.new_page()
        note = page.add_text_annot((60, 70), "Read this")
        doc.xref_set_key(note.xref, "T", "123")
        doc.save(path)
    before = path.read_bytes()
    editor.open_file(path)
    wait(lambda: editor.ready and not editor.busy)
    editor.all_comments()
    wait(lambda: isinstance(app.activeModalWidget(), CommentList))
    dialog = editor.review_dialog
    assert not dialog.author.isVisible() and dialog.model.rowCount() == 1
    assert dialog.author_notice.isVisible() and "Page 1" in dialog.detail.text()
    dialog.search.setText("absent")
    assert dialog.model.rowCount() == 0 and dialog.author_notice.isVisible()
    dialog.search.clear()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    dialog.export.click()
    wait(lambda: not editor.busy and editor.review_dialog is None)
    assert json.loads(target.read_bytes()) == {
        "marks": [{"page": 1, "type": "Text", "comment": "Read this"}]
    }
    assert path.read_bytes() == before


def test_filter_author_export_and_open_exact_note(editor, app, tmp_path, monkeypatch):
    path, target = tmp_path / "Names.pdf", tmp_path / "Filtered.json"
    with pdf.open() as doc:
        for name in ("First", "Zoë Example", "Other", "Zoë Example"):
            page = doc.new_page()
            note = page.add_text_annot((60, 70), "Review" if len(doc) < 4 else "Resolved")
            note.set_info(title=name)
        doc.save(path)
    before = path.read_bytes()
    editor.open_file(path)
    wait(lambda: editor.ready and not editor.busy)
    for export in (True, False):
        editor.all_comments()
        wait(lambda: isinstance(app.activeModalWidget(), CommentList))
        dialog = editor.review_dialog
        assert dialog.author.isVisible() and dialog.model.rowCount() == 4
        dialog.author.setText("ZOË")
        wait(lambda: dialog.model.rowCount() == 2)
        dialog.search.setText("review")
        wait(lambda: dialog.model.rowCount() == 1)
        assert dialog.selected() == 1
        if export:
            monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
            dialog.export.click()
            assert not dialog.author.isEnabled()
            wait(lambda: not editor.busy and editor.review_dialog is None)
            assert json.loads(target.read_bytes()) == {
                "marks": [{"page": 2, "type": "Text", "comment": "Review"}]
            }
        else:
            dialog.go.click()
            wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
            assert editor.index == 1 and app.activeModalWidget().comment.value() == "Review"
            app.activeModalWidget().close_button.click()
    assert not editor.state["dirty"] and path.read_bytes() == before


@pytest.mark.parametrize("flow", [False, True])
def test_traverse_pages_from_commands_and_dialog(document, app, flow):
    win = document
    if flow:
        win.toggle_editor()
        win.scroll_mode.click()
        wait(lambda: win.ready and win.flow)
    win.activateWindow()
    QTest.qWait(30)
    dialog = open_from(win.comments)
    assert query(dialog, "previous page with comments").reason(win) == "First page"
    assert query(dialog, "next annotation").key == "Alt+PgDown"
    execute(dialog)
    first = review(app, win, 1)
    first.jumps[1][0].click()
    second = review(app, win, 4)
    if folder := os.getenv("PDF_TEST_COMMENT_PAGES"):
        second.resize(434, 398)
        QTest.qWait(40)
        assert second.grab().save(str(Path(folder) / f"comments-{flow}.png"))
    QTest.keyClick(second.marks, Qt.Key.Key_PageUp, Qt.KeyboardModifier.AltModifier)
    again = review(app, win, 1)
    again.jumps[0][0].click()
    wait(lambda: not win.busy)
    assert not app.activeModalWidget() and win.index == 1
    assert "No earlier" in win.note.toolTip() and not win.state["dirty"]


def test_keep_draft_until_reverted(document, app):
    win = document
    win.edit("note", point=[120, 180], comment="Initial")
    wait(lambda: win.ready and win.state["revision"] == 1)
    win.comments.click()
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    dialog = app.activeModalWidget()
    previous, following = (button for button, _ in dialog.jumps)
    assert not previous.isEnabled() and following.isEnabled()
    dialog.comment.setPlainText("Unsaved")
    assert not following.isEnabled()
    QTest.keyClick(dialog.comment, Qt.Key.Key_PageDown, Qt.KeyboardModifier.AltModifier)
    assert dialog.comment.value() == "Unsaved" and win.index == 0
    dialog.revert.click()
    following.click()
    review(app, win, 1).close_button.click()
    assert win.state["revision"] == 1


@pytest.mark.parametrize("case", ["cancel", "stale", "wrong_direction", "bool", "beyond"])
def test_reject_late_or_invalid_destination(document, app, monkeypatch, case):
    win = document
    if case == "wrong_direction":
        win.goto(1)
        wait(lambda: win.ready)
    original = win.index
    callbacks = []
    monkeypatch.setattr(win.bridge, "submit", lambda action, done, **opts: callbacks.append(done))
    monkeypatch.setattr(win.bridge, "interrupt", lambda: None)
    win.find_marks(1)
    assert win.busy
    if case == "cancel":
        win.cancel.click()
    elif case == "stale":
        win.model.epoch += 1
    callbacks.pop()(dict(index={"wrong_direction": 0, "bool": True, "beyond": 6}.get(case, 1)))
    assert not win.busy and win.index == original and not app.activeModalWidget()
    assert not win.state["dirty"]
    if case == "cancel":
        assert "cancelled" in win.note.toolTip()


@pytest.mark.parametrize("flow", [False, True])
@pytest.mark.parametrize("switch", ["page", "tab"])
@pytest.mark.parametrize("listing", [True, False])
def test_superseded_render_never_opens_comments(
    reader, app, monkeypatch, tmp_path, flow, switch, listing
):
    shell, win, reply = reader
    reply(win, 0)(_page(0))
    if flow:
        win.scroll_mode.click()
        wait(lambda: win.ready and win.flow)
    original = win.bridge.submit
    pending = []

    def submit(action, done, **kwargs):
        if action in ("find_marks", "document_marks"):
            pending.append(done)
        else:
            original(action, done, **kwargs)

    monkeypatch.setattr(win.bridge, "submit", submit)
    if listing:
        win.all_comments()
        pending.pop()(dict(rows=[[4, "Text", "Check"]], authors=[""]))
        win.review_dialog.go.click()
    else:
        win.find_marks(1)
        pending.pop()(dict(index=4))
    assert win.index == 4 and not win.ready
    draw = reply(win, 4)
    if switch == "tab":
        (other,) = shell.open_paths(tmp_path / "Other.pdf")
        reply(other, 0)(_page(0))
        assert shell.current() is other
    else:
        win.goto(0)
    draw(_page(4))
    assert not app.activeModalWidget() and not win.busy
    assert win.index == (4 if switch == "tab" else 0)
