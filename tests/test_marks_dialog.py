"""Text marks are explicit, plain, bounded to the selected page and reversible."""

import os
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QMimeData, Qt
from PySide6.QtGui import QAccessible, QFontDatabase, QInputMethodEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QStyle, QStyleOptionFrame

from apps.marks import MarkDialog, start
from apps.theme import style
from tests.test_text_choice import Host, wait
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor

BOXES = [[40, 55, 82, 68], [84, 55, 107, 68]]


@pytest.fixture(scope="module", autouse=True)
def offscreen_fonts(app):
    # Offscreen Qt may have only a fallback square glyph, invalidating width checks.
    if (
        app.platformName() == "offscreen"
        and os.name == "nt"
        and "Segoe UI" not in QFontDatabase.families()
    ):
        for font in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
            file = Path(os.environ["SystemRoot"]) / "Fonts" / font
            assert QFontDatabase.addApplicationFont(str(file)) >= 0


@pytest.fixture
def window(app):
    host = Host()
    host.canvas.selected = [
        [*rect, text, 1, 0, i]
        for i, (rect, text) in enumerate(zip(BOXES, ("North", "pier"), strict=True))
    ]
    host.show()
    yield host
    for dialog in host.findChildren(MarkDialog):
        if dialog.isVisible():
            dialog.reject()
    host.close()
    host.deleteLater()
    QTest.qWait(10)


def open_dialog(window, dark=False):
    window.dark = dark
    style(window, dark)
    start(window)
    wait(lambda: isinstance(QApplication.activeModalWidget(), MarkDialog))
    dialog = QApplication.activeModalWidget()
    wait(dialog.mark.hasFocus)
    return dialog


def paste(field, text):
    mime = QMimeData()
    mime.setText(text)
    field.insertFromMimeData(mime)


@pytest.mark.parametrize("dark", [False, True])
def test_default_underline_without_copied_words(window, dark):
    dialog = open_dialog(window, dark)
    assert dialog.windowTitle() == "Mark text"
    assert dialog.findChild(QLabel, "dialogHeading").text() == "Mark text on page 4"
    assert "North pier" in dialog.excerpt.text()
    assert any("Save copy" in item.text() for item in dialog.findChildren(QLabel))
    assert dialog.mark.accessibleName() == "Text mark"
    assert dialog.comment.accessibleName() == "Comment"
    assert dialog.mark.currentData() == "underline" and not dialog.comment.value()
    assert dialog.go.isEnabled() and not dialog.error.isVisible()
    for i, name in enumerate(("Blue", "Gold", "Red")):
        assert name in dialog.mark.itemText(i) and not dialog.mark.itemIcon(i).isNull()
    QTest.keyClick(dialog.mark, Qt.Key.Key_Return)
    assert window.edits == [("markup", dict(mark="underline", rects=BOXES, comment=""))]
    assert not window.calls


@pytest.mark.parametrize(
    "key, mark", [(Qt.Key.Key_Down, "highlight"), (Qt.Key.Key_End, "strikeout")]
)
def test_keyboard_mark_and_unicode_comment(window, key, mark):
    dialog = open_dialog(window, dark=True)
    QTest.keyClick(dialog.mark, key)
    assert dialog.mark.currentData() == mark
    QTest.keyClick(dialog.mark, Qt.Key.Key_Tab)
    field = dialog.comment
    assert field.hasFocus()
    first = "  Café\u00a0€9 — 中文 ☀️ 📝"
    last = "N\u0303 <hello> &  "
    paste(field, first)
    QTest.keyClick(field, Qt.Key.Key_Return)
    paste(field, last)
    assert dialog.go.isEnabled() and not window.edits
    QTest.keyClick(field, Qt.Key.Key_Tab)
    assert dialog.go.hasFocus()
    QTest.keyClick(dialog.go, Qt.Key.Key_Return)
    assert window.edits == [("markup", dict(mark=mark, rects=BOXES, comment=first + "\n" + last))]


def test_invalid_comment_blocks_apply_and_can_be_corrected(window):
    dialog = open_dialog(window)
    for value in ("  ", "\n", "\u00a0", "x\ty", "x\x0by", "x\u2028y", "x\u200by", "x\x00y"):
        dialog.comment.setPlainText(value)
        assert dialog.error.isVisible() and not dialog.go.isEnabled()
        assert dialog.error.text() == dialog.comment.accessibleDescription()
        dialog.accept()
        assert not window.edits
    for value in ("x\u2029y", "x\ry"):
        dialog.comment.setPlainText("Earlier")
        paste(dialog.comment, value)
        assert not dialog.go.isEnabled() and dialog.comment.value() == "Earlier"
        dialog.accept()
        assert not window.edits
    dialog.comment.clear()
    paste(dialog.comment, "Line one\r\nLine two")
    assert dialog.go.isEnabled() and not dialog.error.isVisible()
    dialog.go.click()
    assert window.edits[0][1]["comment"] == "Line one\nLine two"


@pytest.mark.parametrize("separator", ["\r", "\r\r\n", "\u2029", "\ufdd0", "\ufdd1"])
def test_ime_keyboard_and_paste_cannot_turn_invalid_breaks_into_lf(window, separator):
    dialog = open_dialog(window)
    field = dialog.comment
    field.setFocus()
    invalid = f"left{separator}right"
    for method in ("ime", "keyboard", "paste"):
        field.clear()
        paste(field, "Earlier")
        assert dialog.go.isEnabled()
        if method == "ime":
            QApplication.sendEvent(field, QInputMethodEvent("draft", []))
            event = QInputMethodEvent()
            event.setCommitString(invalid, -3, 3)
            QApplication.sendEvent(field, event)
            assert not field.document().firstBlock().layout().preeditAreaText()
        elif method == "keyboard":
            event = QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_unknown, Qt.KeyboardModifier.NoModifier, invalid
            )
            QApplication.sendEvent(field, event)
        else:
            paste(field, invalid)
        assert field.value() == "Earlier"
        assert dialog.error.isVisible() and not dialog.go.isEnabled()
        dialog.accept()
        assert not window.edits
    # A valid composition may replace prior text, use Windows line endings
    # and retain literal NBSP. Normal Enter remains an ordinary paragraph.
    event = QInputMethodEvent()
    event.setCommitString("中文\u00a0✓\r\nCafé", -7, 7)
    QApplication.sendEvent(field, event)
    QTest.keyClick(field, Qt.Key.Key_Return)
    dialog.go.click()
    assert window.edits[0][1]["comment"] == "中文\u00a0✓\nCafé\n"


def test_excerpt_is_short_and_plain_and_cancel_does_nothing(window):
    window.canvas.selected[0][4] = "<b>North</b>"
    window.canvas.selected[1][4] = "X" * 50000
    dialog = open_dialog(window)
    assert dialog.excerpt.textFormat() == Qt.TextFormat.PlainText
    assert "<b>North</b>" in dialog.excerpt.text() and len(dialog.excerpt.text()) < 200
    dialog.comment.setPlainText("This comment must never be submitted.")
    QTest.keyClick(dialog.comment, Qt.Key.Key_Escape)
    dialog.accept()
    assert not window.edits and not QApplication.activeModalWidget()


@pytest.mark.parametrize("change", ["page", "path", "words", "box", "epoch", "revision", "busy"])
def test_stale_target_never_applies_to_other_content(window, change):
    dialog = open_dialog(window)
    if change == "page":
        window.index += 1
    elif change == "path":
        window.path = "another.pdf"
    elif change == "words":
        window.canvas.selected[0][4] = "Other"
    elif change == "box":
        window.canvas.selected[1][0] += 2
    elif change == "epoch":
        window.model.epoch += 1
    elif change == "revision":
        window.state["revision"] += 1
    else:
        window.busy = True
    dialog.go.click()
    assert not window.edits and not QApplication.activeModalWidget()
    assert "selection changed" in window.notices[-1]


def test_read_only_no_selection_and_lost_worker(window):
    window.state["reason"] = "Read only"
    start(window)
    window.state["reason"] = ""
    words, window.canvas.selected = window.canvas.selected, []
    start(window)
    assert not window.findChildren(MarkDialog)
    window.canvas.selected = words
    dialog = open_dialog(window)
    window.bridge.dead = True
    window.bridge.fatal.emit("Disconnected")
    assert not dialog.isVisible() and not window.edits


def test_minimum_dialog_fits_invalid_comment_and_excerpt(window, app):
    window.canvas.selected[0][4] = "Inspect the west pier before next high tide. " * 8
    dialog = open_dialog(window, dark=True)
    dialog.resize(dialog.minimumSize())
    dialog.comment.setPlainText("Before\tAfter")
    app.processEvents()
    assert dialog.error.isVisible()
    assert dialog.comment.geometry().bottom() < dialog.error.geometry().top()
    assert dialog.error.geometry().bottom() < dialog.go.geometry().top()
    for item in dialog.findChildren(QLabel):
        if item.isVisible() and item.hasHeightForWidth():
            assert item.height() >= item.heightForWidth(item.width()), item.text()
    for field, name in ((dialog.mark, "Text mark"), (dialog.comment, "Comment")):
        accessible = QAccessible.queryAccessibleInterface(field)
        assert accessible.text(QAccessible.Text.Name) == name
    dialog.reject()


@pytest.mark.parametrize("editing", [False, True])
def test_toolbar_fits_page_counter_at_minimum_width(tmp_path, app, editor, editing):
    # Exercise real layout with only the page count simulated. No huge file needed.
    editor.resize(900, 550)
    editor.path = tmp_path / "example.pdf"
    editor.editor = editing
    editor.state.update(dirty=False, reason="", count=100_000)
    editor.ready = True
    editor.canvas.selected = [[*BOXES[0], "North", 1, 0, 0]]
    editor.mode()
    for count in (100_000, 999_999_999, 2_147_483_647):
        editor.state["count"] = count
        editor.page.setText(str(count))
        editor.count.setText(f" / {count:,}")
        app.processEvents()
        field = editor.page
        assert field.hasAcceptableInput() and field.displayText() == str(count)
        option = QStyleOptionFrame()
        field.initStyleOption(option)
        area = field.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option, field)
        # Reserve two pixels per side for Qt's internal line-edit text margins.
        assert field.fontMetrics().horizontalAdvance(field.displayText()) + 4 <= area.width()
        bar = editor.tools
        assert bar.width() == 900 and bar.minimumSizeHint().width() <= bar.width()
        assert editor.mark_text_button.isVisible() and editor.mark_text_button.isEnabled()
        assert editor.highlight.geometry().right() < editor.mark_text_button.geometry().left()
        for item in [field, editor.count, *bar.findChildren(QPushButton)]:
            assert bar.rect().contains(item.geometry())
            assert item.width() >= item.minimumSizeHint().width(), item.text()


def test_worker_saves_only_the_chosen_mark_and_comment(tmp_path, app, editor):
    from pypdf import PdfReader
    from reportlab.pdfgen.canvas import Canvas

    source, saved = tmp_path / "harbour.pdf", tmp_path / "reviewed.pdf"
    report = Canvas(str(source), pagesize=(390, 240), invariant=True)
    report.drawString(34, 150, "North pier inspection")
    report.showPage()
    report.save()
    before = source.read_bytes()
    editor.open_file(source)
    wait(lambda: editor.ready)
    assert not editor.mark_text_button.isEnabled()
    editor.canvas.selected = editor.canvas.data["words"][:2]
    editor.canvas.selection.emit()
    assert editor.mark_text_button.isEnabled()
    editor.mark_text_button.click()
    wait(lambda: isinstance(app.activeModalWidget(), MarkDialog))
    app.activeModalWidget().cancel.click()
    wait(lambda: editor.isActiveWindow() and not app.activeModalWidget())
    assert not editor.state["dirty"] and editor.canvas.text() == "North pier"
    QTest.keyClick(
        editor,
        Qt.Key.Key_M,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    wait(lambda: isinstance(app.activeModalWidget(), MarkDialog))
    dialog = app.activeModalWidget()
    assert "North pier" in dialog.excerpt.text() and not dialog.comment.value()
    comment = "  Café\u00a0€9 — 中文 📝\nCheck <depth> & tide.  "
    paste(dialog.comment, comment)
    dialog.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    editor.save(saved)
    wait(lambda: saved.exists() and not editor.busy)
    assert source.read_bytes() == before
    page = PdfReader(saved, strict=True).pages[0]
    assert page.extract_text().strip() == "North pier inspection"
    marks = [item.get_object() for item in page["/Annots"]]
    assert [m["/Subtype"] for m in marks] == ["/Underline"]
    assert marks[0]["/Contents"] == comment and not marks[0].get("/T")


def test_mark_keeps_nonempty_draft_on_stale_selection(window):
    dialog = open_dialog(window)
    dialog.comment.setPlainText("Do not lose this")
    window.model.epoch += 1
    dialog.go.click()
    assert dialog.isVisible() and not window.edits
    assert dialog.comment.isReadOnly() and dialog.comment.value() == "Do not lose this"
    assert not dialog.go.isEnabled()
    assert "Copy your draft" in dialog.error.text()
