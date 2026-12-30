"""Review current-page comments, guard drafts and target one editable mark."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QWidget

from apps.review_marks import ReviewMarks, start
from apps.theme import style
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_marks_dialog import paste
from tests.test_text_choice import Host, wait
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor

FIRST = "mark-" + "f" * 32
LAST = "mark-" + "a" * 32
CONTENT = "  Café\u00a0€9 — 中文 📝\nN\u0303 <hello> &  "


def sample():
    return [
        dict(kind="Underline", identifier=FIRST, comment="Check the tide table."),
        dict(kind="Text", identifier=None, comment="<b>Keep this</b>\n& read only."),
        dict(kind="Squiggly", identifier=None, comment=""),
        dict(kind="Highlight", identifier=None, comment="Before the end of April."),
        dict(kind="StrikeOut", identifier=LAST, comment=""),
    ]


@pytest.fixture
def window(app):
    host = Host()
    host.canvas.selected = []
    host.show()
    yield host
    for dialog in host.findChildren(ReviewMarks):
        if dialog.prompt:
            dialog.prompt.reject()
        dialog.done(0)
    host.close()
    host.deleteLater()
    QTest.qWait(10)


def open_dialog(window, dark=False, items=None):
    window.dark = dark
    style(window, dark)
    start(window)
    assert window.calls == [("marks", dict(index=window.index))]
    window.answer(dict(marks=sample() if items is None else items))
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, ReviewMarks)
    wait(dialog.marks.hasFocus)
    return dialog


def confirm(dialog, button):
    box = dialog.prompt
    assert isinstance(box, QMessageBox) and box.defaultButton().text() == "Cancel"
    next(item for item in box.buttons() if item.text() == button).click()
    assert dialog.prompt is None


def test_direct_note_uses_last_matching_text_annotation(window, app):
    items = sample()
    for item in items:
        item["rect"] = [10, 15, 20, 36]
    items[2] = dict(items[1], comment="Second note")
    items.append(dict(items[1], rect=[float("nan"), 0, 40, 40]))
    start(window, point=(10, 15))
    window.answer(dict(marks=items))
    dialog = app.activeModalWidget()
    assert isinstance(dialog, ReviewMarks) and dialog.row == 2
    assert dialog.comment.value() == "Second note" and dialog.comment.isReadOnly()
    dialog.reject()
    for point in [(9, 17), (20, 16), (11, 36)]:
        start(window, point=point)
        window.answer(dict(marks=items))
        assert app.activeModalWidget() is None
    assert not window.edits


def test_direct_note_denied_or_changed_page(window, app):
    window.state["can_copy"] = False
    start(window, point=(15, 15))
    assert not window.calls
    window.state["can_copy"] = True
    start(window, point=(15, 15))
    window.model.epoch += 1
    window.answer(dict(marks=[dict(sample()[1], rect=[10, 10, 20, 20])]))
    assert not window.edits and app.activeModalWidget() is None
    assert "page changed" in window.notices[-1]


@pytest.mark.parametrize("dark", [False, True])
def test_review_keyboard_plain_text_and_exact_update(window, dark):
    dialog = open_dialog(window, dark)
    assert dialog.windowTitle() == "Page comments"
    assert dialog.findChild(QLabel, "dialogHeading").text() == "Comments on page 4"
    assert dialog.model.rowCount() == 5
    field = dialog.comment
    accessible = QAccessible.queryAccessibleInterface(field)
    assert accessible.text(QAccessible.Text.Name) == "Comment"
    assert accessible.role() == QAccessible.Role.EditableText
    assert field.value() == sample()[0]["comment"]
    assert not dialog.go.isEnabled() and dialog.remove.isEnabled()
    QTest.keyClick(dialog.marks, Qt.Key.Key_Down)
    assert field.isReadOnly() and field.value() == sample()[1]["comment"]
    assert "2. Note" in dialog.caption.text() and "Read only" in dialog.caption.text()
    assert not dialog.remove.isEnabled() and not dialog.go.isEnabled()
    dialog.accept()
    dialog.ask_remove()
    assert not dialog.prompt and not window.edits
    QTest.keyClick(dialog.marks, Qt.Key.Key_End)
    assert "5. Strikethrough" in dialog.caption.text()
    assert not field.isReadOnly() and field.value() == ""
    QTest.keyClick(dialog.marks, Qt.Key.Key_Tab)
    assert field.hasFocus()
    paste(field, CONTENT)
    assert dialog.go.isEnabled() and not dialog.remove.isEnabled()
    QTest.keyClick(field, Qt.Key.Key_Tab)
    assert dialog.go.hasFocus()
    QTest.keyClick(dialog.go, Qt.Key.Key_Return)
    assert window.edits == [("comment", dict(identifier=LAST, comment=CONTENT))]


def test_draft_protected_until_revert_or_apply(window):
    dialog = open_dialog(window)
    dialog.comment.setPlainText("Draft")
    assert not dialog.marks.isEnabled()
    dialog.marks.setCurrentIndex(dialog.model.index(4))
    assert dialog.row == dialog.marks.currentIndex().row() == 0
    assert dialog.comment.value() == "Draft"
    dialog.ask_remove()
    assert not dialog.prompt
    dialog.revert.click()
    assert not dialog.dirty and dialog.comment.value() == sample()[0]["comment"]
    assert dialog.marks.isEnabled()
    for invalid in (" ", "\u00a0", "\n", "Draft\ttab", "X\u2028Y"):
        dialog.comment.setPlainText(invalid)
        assert not dialog.go.isEnabled() and not dialog.remove.isEnabled()
        assert dialog.status.text() == dialog.comment.accessibleDescription()
        dialog.accept()
        assert not window.edits
    dialog.comment.clear()
    dialog.go.click()
    assert window.edits == [("comment", dict(identifier=FIRST, comment=""))]


def test_closing_with_a_draft_requires_explicit_discard(window):
    dialog = open_dialog(window)
    dialog.comment.setPlainText(CONTENT)
    QTest.keyClick(dialog.comment, Qt.Key.Key_Escape)
    confirm(dialog, "Cancel")
    assert dialog.isVisible() and dialog.comment.value() == CONTENT
    dialog.close()
    confirm(dialog, "Cancel")
    assert dialog.isVisible() and dialog.comment.value() == CONTENT
    dialog.close_button.click()
    confirm(dialog, "Discard changes")
    assert not dialog.isVisible() and not window.edits


def test_remove_requires_confirmation_for_current_row(window):
    dialog = open_dialog(window)
    dialog.remove.click()
    assert "page 4" in dialog.prompt.text() and not window.edits
    confirm(dialog, "Cancel")
    dialog.marks.setCurrentIndex(dialog.model.index(4))
    dialog.remove.click()
    confirm(dialog, "Remove mark")
    assert window.edits == [("remove_mark", dict(identifier=LAST))]


@pytest.mark.parametrize("stage", ["reply", "comment", "remove", "death"])
def test_targets_rechecked_at_each_boundary(window, stage):
    if stage == "reply":
        start(window)
        window.model.epoch += 1
        window.answer(dict(marks=sample()))
        assert not QApplication.activeModalWidget()
    else:
        dialog = open_dialog(window)
        if stage == "remove":
            dialog.remove.click()
            window.index += 1
            confirm(dialog, "Remove mark")
        else:
            dialog.comment.setPlainText(CONTENT)
            if stage == "death":
                window.bridge.dead = True
                window.bridge.fatal.emit("Disconnected")
            else:
                window.state["revision"] += 1
            dialog.accept()
            assert dialog.comment.isReadOnly() and dialog.comment.value() == CONTENT
            assert not dialog.go.isEnabled() and not dialog.remove.isEnabled()
            assert not dialog.revert.isEnabled() and not dialog.marks.isEnabled()
    assert not window.edits


def test_empty_bad_or_duplicate_results_are_not_editable(window):
    start(window)
    window.answer({"marks": []})
    assert "No visible" in window.notices[-1]
    for data in (None, {}, {"marks": [{}]}, {"marks": sample() * 2}):
        start(window)
        window.answer(data)
        assert "verified" in window.notices[-1]
        assert not QApplication.activeModalWidget() and not window.edits


def test_virtualized_read_only_list_and_minimum_layout(window, app):
    window.state["reason"] = "Read only"
    rows = [sample()[0], *([sample()[1]] * 10000)]
    dialog = open_dialog(window, dark=True, items=rows)
    dialog.resize(dialog.minimumSize())
    app.processEvents()
    assert dialog.comment.isReadOnly() and not dialog.remove.isEnabled()
    assert not dialog.preview.isVisible()
    assert len(dialog.findChildren(QWidget)) < 75
    assert not dialog.marks.horizontalScrollBar().isVisible()
    QTest.keyClick(dialog.marks, Qt.Key.Key_End)
    assert "10,001. Note" in dialog.caption.text()
    assert dialog.marks.geometry().bottom() < dialog.comment.geometry().top()
    assert dialog.comment.geometry().bottom() < dialog.status.geometry().top()
    assert dialog.status.geometry().bottom() < dialog.go.geometry().top()


@pytest.mark.parametrize("dark", [False, True])
def test_live_preview_moves_between_unlabelled_marks(window, app, dark):
    original = QImage(800, 400, QImage.Format.Format_RGB888)
    original.fill(Qt.GlobalColor.white)
    window.canvas.data = dict(index=3, image=original, size=[200, 100])
    rows = [
        dict(kind="Underline", comment="", identifier=None, rect=rect)
        for rect in ((30, 10, 70, 30), [150, 60, 210, 80], None, [20, 30, 10, 40])
    ]
    dialog = open_dialog(window, dark=dark, items=rows)
    dialog.resize(dialog.minimumSize())
    app.processEvents()
    view = dialog.preview
    assert view.isVisible() and dialog.marks.geometry().right() < view.geometry().left()
    accessible = QAccessible.queryAccessibleInterface(view)
    assert accessible.text(QAccessible.Text.Name) == "Mark location on page 4"
    assert "25% from the left and 20% from the top" in accessible.text(QAccessible.Text.Description)

    def outlined(point_x, point_y):
        # Independently map the padded left edge of the annotation in the
        # landscape page. Check actual high-DPI pixels, not just widget state.
        raster = view.grab().toImage()
        ratio = raster.devicePixelRatio()
        scale = (view.width() - 16) / 200
        assert view.scaled.width() == pytest.approx(200 * scale * ratio, abs=1)
        x = round((8 + point_x * scale - 3) * ratio)
        y = round((view.height() / 2 + (point_y - 50) * scale) * ratio)
        return min(raster.pixelColor(x + offset, y).red() for offset in range(-2, 3)) < 100

    assert outlined(30, 20) and not outlined(150, 70)
    cache = view.scaled.cacheKey()
    QTest.keyClick(dialog.marks, Qt.Key.Key_Down)
    assert "70% from the top" in accessible.text(QAccessible.Text.Description)
    assert outlined(150, 70) and not outlined(30, 20)
    assert view.scaled.cacheKey() == cache
    assert view.area.right() == 200
    for _ in range(2):
        QTest.keyClick(dialog.marks, Qt.Key.Key_Down)
        assert not view.isVisible()
    assert len(window.calls) == 1 and not window.edits


def test_reader_update_remove_undo_save_and_read_only_reopen(tmp_path, app, editor):
    from pypdf import PdfReader
    from reportlab.pdfgen.canvas import Canvas

    source, saved = tmp_path / "harbour.pdf", tmp_path / "review.pdf"
    report = Canvas(str(source), pagesize=(330, 180), invariant=True)
    report.drawString(30, 105, "Harbour tide table")
    report.showPage()
    report.save()
    original = source.read_bytes()

    def comments(keyboard=False):
        assert editor.comments.isEnabled()
        if keyboard:
            QTest.keyClick(
                editor,
                Qt.Key.Key_C,
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
            )
        else:
            editor.comments.click()
        wait(lambda: not editor.busy)
        dialog = app.activeModalWidget()
        assert isinstance(dialog, ReviewMarks), editor.note.text()
        return dialog

    editor.toggle_editor()
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.canvas.selected = editor.canvas.data["words"][:1]
    editor.canvas.selection.emit()
    editor.highlight.click()
    wait(lambda: editor.ready and editor.state["revision"] == 1)
    editor.canvas.selected = []
    editor.canvas.selection.emit()
    dialog = comments(keyboard=True)
    assert not dialog.comment.isReadOnly() and not dialog.comment.value()
    assert dialog.preview.isVisible() and dialog.preview.area.contains(48, 70)
    paste(dialog.comment, CONTENT)
    dialog.go.click()
    wait(lambda: editor.ready and editor.state["revision"] == 2)
    dialog = comments()
    assert dialog.comment.value() == CONTENT
    dialog.remove.click()
    confirm(dialog, "Remove mark")
    wait(lambda: editor.ready and editor.state["revision"] == 3)
    editor.comments.click()
    wait(lambda: not editor.busy)
    assert "No visible" in editor.note.text() and not app.activeModalWidget()
    editor.undo.click()
    wait(lambda: editor.ready and editor.state["revision"] == 4)
    editor.save(saved)
    wait(lambda: saved.exists() and not editor.busy)
    assert source.read_bytes() == original
    page = PdfReader(saved, strict=True).pages[0]
    (ref,) = page["/Annots"]
    assert ref.get_object()["/Contents"] == CONTENT
    editor.open_file(saved)
    wait(lambda: editor.ready and editor.path == saved)
    dialog = comments()
    assert dialog.comment.value() == CONTENT and dialog.comment.isReadOnly()
    assert not dialog.go.isEnabled() and not dialog.remove.isEnabled()
    dialog.close_button.click()
