"""Sticky notes with real editing, recovery, handoff, and assembly."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from apps.review_marks import ReviewMarks
from apps.sticky_note import NoteDialog
from core import sticky
from core.engine import Session
from core.export import execute
from tests.test_mark_review import change, marks
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_review_marks_dialog import confirm
from tests.test_sticky_cases import COMMENT, sheet
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait


def test_double_click_note_on_partly_visible_next_sheet(app, editor, tmp_path):
    path = tmp_path / "Neighbours.pdf"
    with pdf.open() as doc:
        for name in ("First", "Second"):
            page = doc.new_page(width=450, height=640)
            page.add_text_annot((44, 24), name)
        doc.save(path)
    editor.open_file(path)
    wait(lambda: editor.ready and not editor.busy)
    editor.scroll_mode.click()
    wait(lambda: editor.ready and editor.flow)
    flow = editor.flow
    for _ in range(12):
        if flow.geometry_map.top(1) > flow.viewport().height():
            break
        editor.scale(1)
        wait(lambda: editor.ready)
    flow.move_to(flow.geometry_map.top(1) - int(flow.viewport().height() * 0.7))
    wait(lambda: 1 in flow.pages and flow.pages[1].data)
    assert flow.y > 0 and editor.index == 0
    offset = flow.y
    page = flow.pages[1]
    pos = QPoint(round(52 * page.scale), round(32 * page.scale))
    assert flow.viewport().rect().contains(page.mapTo(flow.viewport(), pos))
    QTest.mouseClick(page, Qt.MouseButton.LeftButton, pos=pos)
    QTest.mouseDClick(page, Qt.MouseButton.LeftButton, pos=pos)
    QTest.mouseRelease(page, Qt.MouseButton.LeftButton, pos=pos)
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    review = app.activeModalWidget()
    assert editor.index == 1 and review.comment.value() == "Second"
    review.close_button.click()
    assert flow.y == offset


@pytest.mark.parametrize("flow,angle", [(False, 90), (True, 270)])
def test_double_click_second_note_at_zoom_and_reopen(app, editor, tmp_path, flow, angle):
    source, output = tmp_path / "Notes.pdf", tmp_path / "Reviewed.pdf"
    sheet(source, angle, 2)
    original = source.read_bytes()
    editor.toggle_editor()
    editor.open_file(source)
    wait(lambda: editor.ready and not editor.busy)
    if flow:
        editor.scroll_mode.click()
        wait(lambda: editor.ready and editor.flow)
    assert not editor.canvas.data.get("note_bounds")
    for rev, (x, text) in enumerate([(40, "Keep"), (128, "Revise")], 1):
        editor.edit("note", point=[x, 86], comment=text)
        wait(lambda: editor.ready and not editor.busy and editor.state["revision"] == rev)
    editor.scale(1)
    wait(lambda: editor.ready and editor.canvas.scale == editor.zoom)

    def double_click(x, y):
        canvas = editor.canvas
        assert len(canvas.data["note_bounds"]) == 2
        point = QPoint(round(x * canvas.scale), round(y * canvas.scale))
        QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point)

    double_click(110, 105)
    assert not editor.busy
    wait(lambda: not editor.busy)
    assert app.activeModalWidget() is None
    double_click(144, 102)
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    review = app.activeModalWidget()
    assert review.row == 1 and review.comment.value() == "Revise"
    review.comment.setPlainText("Reviewed")
    review.go.click()
    wait(lambda: editor.ready and editor.state["revision"] == 3)
    editor.save(output)
    wait(lambda: output.exists() and not editor.busy)
    editor.open_file(output)
    wait(lambda: editor.ready and editor.path == output)
    double_click(144, 102)
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    review = app.activeModalWidget()
    assert review.comment.isReadOnly() and review.comment.value() == "Reviewed"
    assert review.model.items[0]["comment"] == "Keep"
    review.close_button.click()
    assert source.read_bytes() == original


def test_note_cancel_ignores_late_result_and_plain_double_click_keeps_selection(
    app, editor, source, monkeypatch
):
    editor.open_file(source)
    wait(lambda: editor.ready)
    canvas = editor.canvas
    word = canvas.data["words"][0]
    editor.edit("highlight", mark="highlight", rects=[word[:4]])
    wait(lambda: editor.ready and editor.state["revision"] == 1)
    assert not canvas.data.get("note_bounds")
    editor.edit("note", point=[140, 200], comment="Read later")
    wait(lambda: editor.ready and editor.state["revision"] == 2)
    pos = QPoint(round(word[0] * canvas.scale), round(word[1] * canvas.scale))
    QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=pos)
    assert canvas.text() == word[4] and not editor.busy
    pending = []
    monkeypatch.setattr(editor.bridge, "submit", lambda op, done, **kw: pending.append(done))
    monkeypatch.setattr(editor.bridge, "interrupt", lambda: None)
    QTest.mouseDClick(
        canvas,
        Qt.MouseButton.LeftButton,
        pos=QPoint(round(148 * canvas.scale), round(208 * canvas.scale)),
    )
    assert editor.busy
    editor.cancel.click()
    pending.pop()(dict(marks=[dict(kind="Text", rect=[140, 200, 156, 216], comment="Read later")]))
    assert not editor.busy and app.activeModalWidget() is None
    assert "cancelled" in editor.note.toolTip()


@pytest.mark.parametrize("flow", [False, True])
def test_scan_note_reader_handoff_and_edit(app, editor, tmp_path, flow):
    source, output = tmp_path / "Plan.pdf", tmp_path / "Checked.pdf"
    sheet(source, 90, 2)
    original = source.read_bytes()
    editor.toggle_editor()
    editor.open_file(source)
    wait(lambda: editor.ready and not editor.busy)
    if flow:
        editor.scroll_mode.click()
        wait(lambda: editor.ready)
        assert editor.flow
    assert not editor.canvas.data["words"]
    assert editor.sticky.isVisible() and editor.sticky.isEnabled()
    if flow:
        editor.sticky.click()
    else:
        editor.activateWindow()
        QTest.qWait(25)
        QTest.keyClick(
            editor,
            Qt.Key.Key_M,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
        )
    wait(lambda: isinstance(app.activeModalWidget(), NoteDialog))
    d = app.activeModalWidget()
    d.comment.setPlainText("Update legend")
    d.go.click()
    wait(lambda: editor.ready and not editor.busy and editor.state["revision"] == 1)
    assert editor.state["dirty"]
    editor.switch.click()
    assert editor.editor
    editor.comments.click()
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    review = app.activeModalWidget()
    assert review.comment.value() == "Update legend"
    review.comment.clear()
    assert not review.go.isEnabled() and not review.remove.isEnabled()
    review.comment.setPlainText(COMMENT)
    review.go.click()
    wait(lambda: editor.ready and editor.state["revision"] == 2)
    editor.comments.click()
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    review = app.activeModalWidget()
    assert review.comment.value() == COMMENT
    review.remove.click()
    confirm(review, "Remove mark")
    wait(lambda: editor.ready and editor.state["revision"] == 3)
    editor.undo.click()
    wait(lambda: editor.ready and editor.state["revision"] == 4)
    editor.save(output)
    wait(lambda: output.exists() and not editor.busy)
    with closing(PdfReader(output, strict=True)) as reader:
        (ref,) = reader.pages[0]["/Annots"]
        assert ref.get_object()["/Contents"] == COMMENT
    editor.open_file(output)
    wait(lambda: editor.ready and editor.path == output)
    editor.comments.click()
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    review = app.activeModalWidget()
    assert review.comment.value() == COMMENT and review.comment.isReadOnly()
    review.close_button.click()
    assert source.read_bytes() == original


def verify_one(path, index):
    with closing(PdfReader(path, strict=True)) as reader:
        page = reader.pages[index]
        (obj,) = page["/Annots"]
        note = obj.get_object()
        assert note["/Contents"] == COMMENT and note["/Subtype"] == "/Text"
        assert "/Popup" not in note and note.raw_get("/P") == page.indirect_reference


def test_history_duplicate_then_unique_recover_extract_append(tmp_path):
    source = tmp_path / "Original.pdf"
    with pdf.open() as doc:
        for _ in range(3):
            doc.new_page()
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as s:
        change(s, "note", 0, point=[40, 110], comment="old")
        key = marks(s, 0)[0]["identifier"]
        assert key
        change(s, "duplicate", 0)
        for index in (0, 1):
            assert marks(s, index)[0]["identifier"] is None
        copy = tmp_path / "Twice.pdf"
        s.save(copy, Event())
        with closing(PdfReader(copy, strict=True)) as reader:
            refs = [reader.pages[i]["/Annots"][0] for i in (0, 1)]
            assert refs[0] != refs[1]
            for i, ref in enumerate(refs):
                assert ref.get_object().raw_get("/P") == reader.pages[i].indirect_reference
        change(s, "delete", 0)
        assert marks(s, 0)[0]["identifier"] == key
        change(s, "comment", 0, identifier=key, comment=COMMENT)
        change(s, "reverse", 0, first=0, last=2)
        assert marks(s, 2)[0]["identifier"] == key
    with closing(Session(source)) as s:
        (entry,) = s.journal.scan()
        assert s.recover(entry["id"], Event())["dirty"]
        assert marks(s, 2)[0]["comment"] == COMMENT
        extract = tmp_path / "Sheet.pdf"
        execute(
            "export", s, Event(), lambda *_: None, path=str(extract), fmt="pdf", first=2, last=3
        )
        verify_one(extract, 0)
        change(s, "append", 1, path=str(extract))
        assert marks(s, 2)[0]["identifier"] == key
        assert marks(s, 3)[0]["identifier"] is None
        output = tmp_path / "Saved.pdf"
        s.save(output, Event())
        verify_one(output, 2)
        verify_one(output, 3)
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    "options",
    [
        dict(point=[0, 0], comment="outside"),
        dict(point=[40, 40], comment=""),
        dict(point=[40, 40], comment="   "),
        dict(point=[40, 40], comment="bad\x00"),
        dict(point=[40, 40], comment="bad\t"),
        dict(point=[float("nan"), 70], comment="check"),
        dict(point=[True, 70], comment="check"),
        dict(point="22", comment="check"),
        dict(point=[40, 70]),
        dict(comment="check"),
        dict(point=[40, 70], comment="check", other=0),
    ],
)
def test_invalid_note_leaves_no_changes(options, session, tmp_path, source):
    original, state = source.read_bytes(), session.state()
    with pytest.raises(ValueError):
        change(session, "note", 0, **options)
    assert state == session.state() and not list(tmp_path.rglob("*.dpapi"))
    assert source.read_bytes() == original


def test_cancel_after_mutating_disposable_page(session, tmp_path, source, monkeypatch):
    change(session, "note", 0, point=[60, 90], comment="First")
    (journal,) = tmp_path.rglob("*.dpapi")
    checkpoint, original, state = journal.read_bytes(), source.read_bytes(), session.state()
    identifier = marks(session, 0)[0]["identifier"]
    with pytest.raises(ValueError):
        change(session, "comment", 0, identifier=identifier, comment="")
    method = sticky.apply

    def stop(page, op, cancel):
        method(page, op, cancel)
        if op["page"] == 1:
            cancel.set()

    monkeypatch.setattr(sticky, "apply", stop)
    with pytest.raises(InterruptedError):
        change(session, "note", 1, point=[60, 90], comment="Second")
    assert session.state() == state and not marks(session, 1)
    assert journal.read_bytes() == checkpoint and source.read_bytes() == original


def test_crop_must_leave_note_margin_for_next_turn(tmp_path):
    source, saved = tmp_path / "Drawing.pdf", tmp_path / "Check.pdf"
    with pdf.open() as doc:
        doc.new_page(width=320, height=200)
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        change(session, "note", 0, point=[32, 20], comment=COMMENT)
        state, records = session.state(), marks(session, 0)
        with pytest.raises(ValueError, match="note"):
            change(session, "crop_page", 0, margins=[100, 100, 0, 0])
        assert session.state() == state and marks(session, 0) == records
        change(session, "crop_page", 0, margins=[50, 20, 0, 0])
        change(session, "rotate", 0, angle=90)
        assert marks(session, 0)[0]["rect"] == [180, 16, 196, 32]
        session.save(saved, Event())
        verify_one(saved, 0)
    with closing(Session(saved)) as reopened:
        assert marks(reopened, 0)[0]["rect"] == [180, 16, 196, 32]
    assert source.read_bytes() == original


@pytest.mark.parametrize("flags", [4, 28])
@pytest.mark.parametrize("top", [0, 8, -6])
def test_turn_must_preserve_visibility_of_imported_notes(tmp_path, flags, top):
    source = tmp_path / "Linked note.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=320, height=200)
        note = page.add_text_annot((64, top), COMMENT)
        assert note.has_popup
        doc.xref_set_key(note.xref, "F", str(flags))
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        state, records = session.state(), marks(session, 0)
        assert len(records) == 1
        with pytest.raises(ValueError, match="note"):
            change(session, "rotate", 0, angle=90)
        assert session.state() == state and marks(session, 0) == records
        assert not list(tmp_path.rglob("*.dpapi"))
        if top >= 0:
            change(session, "rotate", 0, angle=-90)
            assert marks(session, 0)[0]["rect"] == [top, 256, top + 16, 272]
    assert source.read_bytes() == original


@pytest.mark.parametrize("kind", ["note", "markup", "comment", "freehand"])
def test_storage_error_keeps_current_draft_for_retry(tmp_path, source, editor, app, kind):
    from apps.marks import MarkDialog

    editor.open_file(source)
    wait(lambda: editor.ready)
    original = source.read_bytes()
    if kind == "markup":
        editor.canvas.selected = editor.canvas.data["words"][:2]
        editor.canvas.selection.emit()
        editor.mark_text_button.click()
        expected = MarkDialog
    elif kind == "comment":
        editor.edit("note", point=[55, 55], comment="First draft")
        wait(lambda: editor.ready and editor.state["revision"] == 1)
        editor.comments.click()
        expected = ReviewMarks
    elif kind == "freehand":
        from apps.draw_mark import Drawing

        editor.draw_mark.click()
        expected = Drawing
    else:
        editor.sticky.click()
        expected = NoteDialog
    wait(lambda: isinstance(app.activeModalWidget(), expected))
    d = app.activeModalWidget()
    if kind == "freehand":
        from tests.test_drawing_dialog import stroke

        stroke(d)
        prior_strokes = [[list(p) for p in line] for line in d.view.strokes]
    d.comment.setPlainText(COMMENT)
    state = editor.state.copy()
    blocked = tmp_path / "PDFToRuleThemAll" / "Recovery"
    blocked.parent.mkdir(exist_ok=True)
    if kind == "comment":
        (file,) = blocked.glob("*.dpapi")
        held = file.open("rb")  # Prevent replacement while keeping the current lease intact.
        prior = held.read()
    else:
        held = None
        blocked.write_text("test only")
    try:
        d.go.click()
        assert d.pending and not d.go.isEnabled() and d.comment.isReadOnly()
        d.accept()
        wait(lambda: not editor.busy)
        assert app.activeModalWidget() is d
        assert not d.pending and d.go.isEnabled() and not d.comment.isReadOnly()
        assert d.comment.value() == COMMENT and "protect" in d.feedback.text()
        if kind == "freehand":
            assert d.view.isEnabled() and d.view.strokes == prior_strokes
        assert editor.state == state and editor.edit_dialog is None
    finally:
        if held:
            held.close()
            assert file.read_bytes() == prior
        else:
            blocked.unlink()
    d.go.click()
    wait(lambda: editor.ready and editor.state["revision"] == state["revision"] + 1)
    assert not app.activeModalWidget() and editor.edit_dialog is None
    output = tmp_path / "Saved.pdf"
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    with closing(PdfReader(output, strict=True)) as reader:
        (obj,) = reader.pages[0]["/Annots"]
        assert obj.get_object()["/Contents"] == COMMENT
    assert source.read_bytes() == original


@pytest.mark.parametrize("flow", [True, False])
def test_viewport_follows_distant_note(app, editor, source, flow):
    from PySide6.QtCore import QPoint, QPointF

    editor.resize(900, 550)
    editor.open_file(source)
    wait(lambda: editor.ready)
    if flow:
        editor.scroll_mode.click()
        wait(lambda: editor.ready and editor.flow)
    editor.sticky.click()
    wait(lambda: isinstance(app.activeModalWidget(), NoteDialog))
    dialog = app.activeModalWidget()
    dialog.view.place(QPointF(555, 710))
    dialog.comment.setPlainText(COMMENT)
    dialog.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    view = editor.paper.viewport()
    for pt in ((555, 710), (570, 725)):
        pos = editor.canvas.mapTo(view, QPoint(*(round(v * editor.zoom) for v in pt)))
        assert view.rect().contains(pos), (pos, view.rect(), editor.index)


def test_footer_status_follows_remaining_width(app, editor, source):
    editor.resize(900, 550)
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.state["has_forms"] = True
    editor.controls()
    msg = "The note position has changed. Check page 3 and try again."
    editor.notify(msg)
    QTest.qWait(20)
    line = editor.note
    assert line.toolTip() == line.text() == line.accessibleName() == msg
    assert line.visible_text().endswith("…")
    assert line.fontMetrics().horizontalAdvance(line.visible_text()) <= line.contentsRect().width()
    editor.resize(1500, 740)
    wait(lambda: line.visible_text() == msg)
