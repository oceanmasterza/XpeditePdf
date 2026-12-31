"""Explicit paragraph preview, exact text and stale-result guards."""

from contextlib import closing
from threading import Event

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPlainTextEdit

from apps.text_choice import TextChoice
from apps.theme import style
from apps.window import Window
from core.engine import Session
from tests import test_reflow_reference as reference
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import host as host
from tests.test_text_choice import info, preview, wait

WORDS = ["North", "gate", "open"]
ORIGINAL = " ".join(WORDS)
BOXES = [[12, y, 64, y + 15] for y in (32, 52, 72)]


def select(window, **changes):
    window.canvas.selected = [
        [*box, word, 1, i, 0] for i, (box, word) in enumerate(zip(BOXES, WORDS, strict=True))
    ]
    Window.replace_text(window)
    assert window.calls[-1] == ("text_info", dict(index=3, rects=BOXES))
    settings = dict(text=ORIGINAL, reflow=True, lines=3, spacing=0)
    window.answer(info(**(settings | changes)))


def choose(window, **changes):
    select(window, **changes)
    wait(lambda: isinstance(QApplication.activeModalWidget(), TextChoice))
    dialog = QApplication.activeModalWidget()
    wait(dialog.field.hasFocus)
    return dialog


def result(**changes):
    return preview(**(dict(size=15.5, lines=2) | changes))


def test_long_link_instructions_are_scrollable(host):
    note = " ".join(f"The link to page {i} follows 'topic {i}'." for i in range(1, 36))
    dialog = choose(host, note=note)
    instructions = dialog.note
    assert instructions.isReadOnly() and instructions.toPlainText() == note
    assert note in dialog.field.accessibleDescription()
    assert instructions.verticalScrollBar().maximum() > 0
    assert dialog.rect().contains(dialog.preview.geometry())
    assert dialog.height() <= host.screen().availableGeometry().height()
    instructions.setFocus()
    QTest.keyClick(instructions, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
    assert instructions.verticalScrollBar().value() > 0
    QTest.keyClick(instructions, Qt.Key.Key_Tab)
    assert not instructions.hasFocus()
    dialog.reject()


@pytest.mark.parametrize("dark", [False, True])
def test_paragraph_keyboard_preview_to_edit(host, dark):
    host.dark = dark
    style(host, dark)
    dialog = choose(host, note="Rotated sheet. Check reading order.")
    field = dialog.field
    assert isinstance(field, QPlainTextEdit) and field.textCursor().selectedText() == ORIGINAL
    assert field.accessibleName() == "Replacement paragraph"
    assert "3 selected lines" in field.accessibleDescription()
    assert "Rotated" in dialog.note.text()
    assert "Replace paragraph on page 4" == dialog.findChild(QLabel, "dialogHeading").text()
    assert not dialog.findChildren(QLineEdit) and not dialog.consent.isVisible()
    assert not dialog.preview.isEnabled() and not dialog.go.isEnabled()
    QTest.keyClicks(field, "Gate 2 open")
    assert len(host.calls) == 1 and dialog.preview.isEnabled()
    QTest.keyClick(field, Qt.Key.Key_Tab)
    assert dialog.preview.hasFocus()
    QTest.keyClick(dialog.preview, Qt.Key.Key_Backtab)
    assert field.hasFocus()
    QTest.keyClick(field, Qt.Key.Key_Return)
    options = dict(rects=BOXES, value="Gate 2 open", allow_substitute=False)
    assert host.calls[-1] == ("text_preview", dict(index=3, **options))
    assert dialog.pending and not field.isEnabled() and not dialog.go.isEnabled()
    host.answer(result())
    wait(dialog.go.hasFocus)
    assert "2 of 3 lines" in dialog.fit.text() and "15.5 pt" in dialog.fit.text()
    assert "Gate 2 open" in dialog.go.accessibleDescription()
    assert "2 of 3 lines" in dialog.crop.accessibleDescription()
    assert not host.edits and dialog.crop.image is not None
    repeat = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r", True
    )
    QApplication.sendEvent(dialog.go, repeat)
    assert not host.edits
    QTest.keyClick(dialog.go, Qt.Key.Key_Return)
    assert host.edits == [("replace", options)]


def test_paragraph_input_and_inline_fit_failures(host):
    dialog = choose(host)
    for value in ("", " ", " Two", "Two ", "A  B", "A\nB", "A\tB", "A\u00a0B", "A\u200bB"):
        dialog.field.setPlainText(value)
        assert not dialog.preview.isEnabled()
        QTest.keyClick(dialog.field, Qt.Key.Key_Return)
        assert len(host.calls) == 1
    dialog.field.setPlainText("One unreasonably long paragraph " * 20 + "here")
    assert dialog.field.document().blockCount() == 1
    assert dialog.field.document().firstBlock().layout().lineCount() > 1
    dialog.preview.click()
    host.answer(dict(error="Too long for the <selected> lines."))
    assert dialog.status.text() == "Too long for the <selected> lines."
    assert dialog.status.textFormat() == Qt.TextFormat.PlainText
    assert dialog.preview.isEnabled() and not dialog.go.isEnabled()
    value = "Café <A> & B"
    dialog.field.setPlainText(value)
    dialog.preview.click()
    host.answer(result(lines=1))
    assert "1 of 3 lines" in dialog.fit.text()
    dialog.field.insertPlainText(".")
    dialog.field.undo()
    assert dialog.field.toPlainText() == value
    assert not dialog.go.isEnabled() and dialog.crop.image is None
    dialog.accept()
    assert not host.edits
    dialog.preview.click()
    host.answer(result(lines=1))
    dialog.go.click()
    assert host.edits == [("replace", dict(rects=BOXES, value=value, allow_substitute=False))]


def test_paragraph_rejects_unverified_fit_and_stale_selection(host):
    dialog = choose(host)
    dialog.field.setPlainText("Pier closed")
    for bad in (
        preview(size=15.5),
        result(lines=0),
        result(lines=4),
        result(lines=True),
        result(size=15.49),
        result(font="Arial"),
        result(spacing=0.01),
    ):
        dialog.preview.click()
        host.answer(bad)
        assert not dialog.go.isEnabled() and dialog.crop.image is None
    dialog.preview.click()
    host.answer(result())
    host.canvas.selected[1][0] += 1
    dialog.go.click()
    assert not host.edits and "selection changed" in host.notices[-1]


def test_paragraph_cancel_and_late_success(host):
    dialog = choose(host)
    dialog.field.setPlainText("West gate")
    dialog.preview.click()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert host.cancelled == 1
    host.answer(result())
    assert not host.edits and not QApplication.activeModalWidget()


def test_paragraph_requires_verified_original_metrics(host):
    for bad in (
        dict(lines=0),
        dict(lines=True),
        dict(spacing=1),
        dict(warning="Substitute"),
        dict(replacement_font="Helvetica"),
        dict(reflow=1),
    ):
        select(host, **bad)
        assert not host.findChildren(TextChoice) and not host.edits
        assert "verify" in host.notices[-1]


@pytest.mark.parametrize("angle, replacement", [(0, reference.EXPANDED), (90, reference.SHORT)])
def test_paragraph_real_metrics_crop_and_command(tmp_path, host, angle, replacement):
    """Use the real session, simulating just the worker transport and QImage conversion."""
    source = tmp_path / "three lines.pdf"
    original = reference.proof(angle=angle)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        host.index, host.path, host.state = 0, source, session.state()
        words = session.render(0, 1)[0]["words"]
        host.canvas.selected = words[: -len(reference.FOOTER.split())]
        Window.replace_text(host)
        action, params = host.calls[-1]
        assert action == "text_info"
        host.answer(session.text_info(**params, cancel=Event()))
        wait(lambda: isinstance(QApplication.activeModalWidget(), TextChoice))
        dialog = QApplication.activeModalWidget()
        assert dialog.field.toPlainText() == " ".join(reference.ORIGINAL)
        if angle:
            assert "rotated page" in dialog.note.text()
        dialog.field.setPlainText("W" * 90)
        dialog.preview.click()
        with pytest.raises(ValueError, match="wider") as error:
            session.text_preview(**host.calls[-1][1], cancel=Event())
        host.answer(dict(error=str(error.value)))
        assert "wider" in dialog.status.text() and not dialog.go.isEnabled()
        text = " ".join(replacement)
        dialog.field.setPlainText(text)
        dialog.preview.click()
        action, params = host.calls[-1]
        assert action == "text_preview" and "spacing" not in params
        data, raster = session.text_preview(**params, cancel=Event())
        pixels = raster.samples
        image = QImage(
            pixels, raster.width, raster.height, raster.stride, QImage.Format.Format_RGB888
        )
        host.answer(dict(data, image=image.copy()))
        assert dialog.go.isEnabled() and not dialog.crop.pixmap().isNull()
        assert f"{len(replacement)} of 3 lines" in dialog.fit.text()
        assert session.state() == host.state
        dialog.go.click()
        ((command, options),) = host.edits
        assert command == "replace" and params == dict(options, index=0)
        assert options["value"] == text and options["allow_substitute"] is False
        reference.edit(session, **options)
        reference.selection(session, replacement)
    assert source.read_bytes() == original


@pytest.mark.parametrize("alignment", ["left", "center", "right"])
@pytest.mark.parametrize("initial", ["left", "center", "right"])
@pytest.mark.parametrize("leading", [24, 28.5])
def test_paragraph_through_document_process(tmp_path, app, editor, alignment, initial, leading):
    source, saved = tmp_path / "harbour.pdf", tmp_path / "updated.pdf"
    original = reference.proof(align=initial)
    source.write_bytes(original)
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.show_find()
    editor.search.setText(" ".join(reference.ORIGINAL))
    QTest.keyClick(editor.search, Qt.Key.Key_Return)
    wait(lambda: editor.ready and editor.select_result.isEnabled() and not editor.busy)
    assert len(editor.canvas.hits) == 3
    editor.select_result.setFocus()
    QTest.keyClick(editor.select_result, Qt.Key.Key_Space)
    assert editor.canvas.text() == " ".join(reference.ORIGINAL)
    assert editor.replace.isEnabled()
    editor.replace.click()
    wait(lambda: isinstance(app.activeModalWidget(), TextChoice))
    dialog = app.activeModalWidget()
    assert dialog.field.toPlainText() == " ".join(reference.ORIGINAL)
    assert dialog.alignment.currentData() == initial
    assert dialog.leading.text() == "24"
    dialog.leading.setText(str(leading))
    dialog.alignment.setCurrentText(alignment.title())
    text = " ".join(reference.EXPANDED)
    dialog.field.setPlainText(text)
    QTest.keyClick(dialog.field, Qt.Key.Key_Return)
    wait(lambda: not editor.busy)
    assert dialog.go.isEnabled(), dialog.status.text()
    assert "3 of 3 lines" in dialog.fit.text() and dialog.crop.image is not None
    assert not editor.state["dirty"]
    QTest.keyClick(dialog.go, Qt.Key.Key_Return)
    wait(lambda: editor.ready and editor.state["dirty"])
    assert [w[4] for w in editor.canvas.selected] == text.split()
    editor.save(saved)
    wait(lambda: not editor.busy and saved.exists())
    reference.compare(
        reference.proof(reference.EXPANDED, align=alignment, leading=leading), saved.read_bytes()
    )
    assert source.read_bytes() == original


def test_alignment_only_requires_matching_fresh_preview(host):
    dialog = choose(host)
    assert dialog.alignment.accessibleName() == "Paragraph alignment"
    dialog.alignment.setCurrentText("Center")
    assert dialog.preview.isEnabled()
    dialog.preview.click()
    assert not dialog.alignment.isEnabled()
    assert host.calls[-1][1]["alignment"] == "center"
    host.answer(result(lines=3, alignment="right"))
    assert not dialog.go.isEnabled()
    dialog.preview.click()
    host.answer(result(lines=3, alignment="center"))
    assert dialog.go.isEnabled()
    dialog.alignment.setCurrentText("Right")
    assert not dialog.go.isEnabled()
    dialog.alignment.setCurrentText("Left")
    assert not dialog.preview.isEnabled()
    dialog.reject()


@pytest.mark.parametrize("initial", ["center", "right"])
def test_detected_alignment_and_return_to_left(host, initial):
    dialog = choose(host, alignment=initial)
    assert dialog.alignment.currentData() == initial
    assert not dialog.preview.isEnabled()
    dialog.alignment.setCurrentText("Left")
    dialog.preview.click()
    assert host.calls[-1][1]["alignment"] == "left"
    host.answer(result(lines=3, alignment="left"))
    assert dialog.go.isEnabled()
    dialog.go.click()
    assert host.edits[-1][1]["alignment"] == "left"


def test_height_only_enter_and_invalid_preview(host):
    dialog = choose(host, leading=24)
    assert dialog.leading.accessibleName() == "Line height in points"
    for bad in ("0", "15", "36", "2.1.1", "NaN", "1e2", ""):
        dialog.leading.setText(bad)
        assert not dialog.preview.isEnabled() and not dialog.go.isEnabled()
    dialog.leading.setText("27,5")
    QTest.keyClick(dialog.leading, Qt.Key.Key_Return)
    assert host.calls[-1][1]["leading"] == 27.5 and not dialog.leading.isEnabled()
    host.answer(result(lines=3, leading=27))
    assert not dialog.go.isEnabled()
    dialog.preview.click()
    host.answer(result(lines=3, leading=27.5))
    assert dialog.go.isEnabled() and "27.5 pt line height" in dialog.fit.text()
    dialog.leading.setText("24")
    assert not dialog.go.isEnabled() and not dialog.preview.isEnabled()
    dialog.reject()


def test_embedded_reflow_worker(tmp_path, app, editor):
    from tests.test_text_edge import vera

    vera(tmp_path / "register.pdf", "Register")
    face = "TextEdgeVera"
    source, saved = tmp_path / "embedded.pdf", tmp_path / "saved.pdf"
    source.write_bytes(reference.proof(face=face))
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.show_find()
    editor.search.setText(" ".join(reference.ORIGINAL))
    QTest.keyClick(editor.search, Qt.Key.Key_Return)
    wait(lambda: editor.ready and editor.select_result.isEnabled() and not editor.busy)
    editor.select_result.click()
    editor.replace.click()
    wait(lambda: isinstance(app.activeModalWidget(), TextChoice))
    dialog = app.activeModalWidget()
    assert "embedded font" in dialog.field.accessibleDescription()
    dialog.field.setPlainText("Read the café sign")
    dialog.preview.click()
    wait(lambda: not editor.busy and not dialog.pending)
    assert "missing" in dialog.status.text() and not dialog.go.isEnabled()
    assert not editor.state["dirty"]
    revised = ("Check the tide before", "sunrise.")
    dialog.field.setPlainText(" ".join(revised))
    dialog.alignment.setCurrentText("Center")
    dialog.preview.click()
    wait(dialog.go.isEnabled)
    assert dialog.crop.image is not None and not editor.state["dirty"]
    dialog.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    editor.save(saved)
    wait(lambda: not editor.busy and saved.exists())
    reference.compare(reference.proof(revised, face=face, align="center"), saved.read_bytes())
