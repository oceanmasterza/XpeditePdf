"""Qt preview controls, deliberately delayed replies and edit scope."""

from time import monotonic
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from apps.text_choice import TextChoice
from apps.theme import style
from apps.window import Window


def wait(check):
    deadline = monotonic() + 8
    while not check():
        assert monotonic() < deadline, "Timed out waiting for text replacement"
        QTest.qWait(10)


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    application.setStyle("Fusion")
    return application


class Signals(QObject):
    failed = Signal(str)
    fatal = Signal(str)
    dead = False


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.path = "sample.pdf"
        self.model = SimpleNamespace(epoch=2)
        self.state = dict(revision=5, reason="")
        self.index = 3
        self.dark = self.busy = False
        self.ready = True
        self.canvas = SimpleNamespace(selected=[[12, 32, 52, 47, "Green", 8, 1, 0]])
        self.bridge = Signals(self)
        self.calls, self.edits, self.notices = [], [], []
        self.notify = self.notices.append
        self.cancelled = 0

    def job(self, action, callback, title, **opts):
        assert not self.busy
        self.busy = True
        self.calls.append((action, opts))
        self.reply = callback

    def answer(self, data):
        self.busy = False
        self.reply(data)

    def cancel_job(self):
        self.cancelled += 1

    def edit(self, kind, *, draft=None, **opts):
        self.edits.append((kind, opts))
        if draft is not None:
            draft.applied()


@pytest.fixture
def host(app):
    window = Host()
    style(window, False)
    window.show()
    yield window
    for dialog in window.findChildren(TextChoice):
        if dialog.isVisible():
            dialog.reject()
    window.close()
    window.deleteLater()
    QTest.qWait(10)


def info(**updates):
    result = dict(
        text="Green",
        font="Times-Bold",
        replacement_font="Times-Bold",
        size=15.5,
        color=[0.125, 0.375, 0.625],
        warning="",
    )
    result.update(updates)
    return result


def preview(**updates):
    image = QImage(230, 110, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.red)
    result = dict(image=image, size=12, font="Times-Bold", spacing=0)
    result.update(updates)
    return result


def choose(host, **updates):
    Window.replace_text(host)
    assert host.calls == [("text_info", dict(index=3, rects=[[12, 32, 52, 47]]))]
    host.answer(info(**updates))
    wait(lambda: isinstance(QApplication.activeModalWidget(), TextChoice))
    dialog = QApplication.activeModalWidget()
    wait(dialog.field.hasFocus)
    return dialog


def test_keyboard_preview_then_apply(host):
    dialog = choose(host, note="Only embedded glyphs can be used.")
    assert dialog.field.selectedText() == "Green"
    assert dialog.field.accessibleName() == "Replacement text"
    assert "Times-Bold" in dialog.source.text() and "15.5 pt" in dialog.source.text()
    assert dialog.ink.text() == "Ink #20609F"
    assert dialog.note.isVisible() and "embedded" in dialog.note.text()
    assert not dialog.consent.isVisible()
    for value in ("Green", "", "  ", "two\nlines", " Brown", "Brown "):
        dialog.field.setText(value)
        assert not dialog.preview.isEnabled()
    dialog.field.clear()
    QTest.keyClicks(dialog.field, "Brown")
    assert dialog.preview.isEnabled() and not dialog.go.isEnabled()
    assert len(host.calls) == 1
    dialog.accept()
    assert not host.edits
    QTest.keyClick(dialog.field, Qt.Key.Key_Return)
    opts = dict(rects=[[12, 32, 52, 47]], value="Brown", allow_substitute=False)
    assert host.calls[-1] == ("text_preview", dict(index=3, **opts))
    assert not any(b.isEnabled() for b in (dialog.go, dialog.preview, dialog.field))
    dialog.request()
    assert len(host.calls) == 2
    host.answer(preview())
    wait(dialog.go.hasFocus)
    assert not host.edits and dialog.go.isEnabled()
    assert "12 pt" in dialog.fit.text() and "Times-Bold" in dialog.fit.text()
    assert "Brown in Times-Bold at 12 pt" in dialog.go.accessibleDescription()
    assert "adjusted" in dialog.status.text()
    assert dialog.crop.pixmap().toImage().pixelColor(0, 0) == Qt.GlobalColor.red
    QTest.keyClick(dialog.go, Qt.Key.Key_Return)
    assert host.edits == [("replace", opts)]


def test_holding_enter_on_preview_does_not_also_cancel_or_apply(host):
    dialog = choose(host)
    dialog.field.setText("Brown")
    QTest.keyClick(dialog.field, Qt.Key.Key_Return)
    for pending in (True, False):
        if not pending:
            host.answer(preview())
            wait(dialog.go.hasFocus)
        repeat = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r", True
        )
        QApplication.sendEvent(dialog.focusWidget(), repeat)
        assert dialog.isVisible() and not host.edits and not host.cancelled
    QTest.keyClick(dialog.go, Qt.Key.Key_Escape)
    assert not host.edits and "cancelled" in host.notices[-1]


@pytest.mark.parametrize("warning", ["Missing <b>font</b>.", ""])
def test_dark_substitution_is_explicit_and_bound_to_preview(host, warning):
    host.dark = True
    style(host, True)
    dialog = choose(host, font="MyFont", warning=warning)
    assert dialog.warning.textFormat() == Qt.TextFormat.PlainText
    assert warning in dialog.warning.text() and "Times-Bold" in dialog.warning.text()
    assert dialog.consent.isVisible() and not dialog.consent.isChecked()
    QTest.keyClicks(dialog.field, "Brown")
    assert not dialog.preview.isEnabled()
    QTest.keyClick(dialog.field, Qt.Key.Key_Tab)
    assert dialog.spacing.hasFocus()
    QTest.keyClick(dialog.spacing, Qt.Key.Key_Tab)
    assert dialog.consent.hasFocus()
    QTest.keyClick(dialog.consent, Qt.Key.Key_Space)
    dialog.preview.click()
    assert host.calls[-1][1]["allow_substitute"] is True
    host.answer(preview())
    assert dialog.go.isEnabled()
    dialog.consent.click()
    assert not dialog.preview.isEnabled() and not dialog.go.isEnabled()
    assert dialog.crop.image is None
    dialog.consent.click()
    dialog.accept()
    assert not host.edits
    dialog.preview.click()
    host.answer(preview())
    dialog.field.setText("Grey")
    dialog.field.setText("Brown")
    assert not dialog.go.isEnabled() and dialog.crop.image is None
    dialog.preview.click()
    host.answer(preview(size=15.5))
    assert "retained" in dialog.status.text()
    dialog.go.click()
    assert host.edits == [
        ("replace", dict(rects=[[12, 32, 52, 47]], value="Brown", allow_substitute=True))
    ]


def test_inline_errors_retry_late_and_invalid_replies(host):
    dialog = choose(host)
    dialog.field.setText("Brown")
    dialog.preview.click()
    host.answer(dict(error="Too <long>."))
    assert dialog.status.text() == "Too <long>."
    assert dialog.status.textFormat() == Qt.TextFormat.PlainText
    assert dialog.preview.isEnabled() and not dialog.go.isEnabled()
    dialog.preview.click()
    old = host.reply
    host.busy = False
    host.bridge.failed.emit("Failed")
    assert dialog.field.isEnabled() and dialog.preview.isEnabled()
    for bad in (dict(font="Other"), dict(size=0), dict(image=QImage()), dict(spacing=0.1)):
        dialog.preview.click()
        old(preview())
        assert dialog.pending
        host.answer(preview(**bad))
        assert not dialog.go.isEnabled() and dialog.crop.image is None
    dialog.preview.click()
    host.answer(preview())
    assert dialog.go.isEnabled() and not host.edits
    host.bridge.fatal.emit("Worker lost")
    assert not dialog.isVisible() and not host.edits


def test_escape_pending_and_late_success_after_destruction(host):
    dialog = choose(host)
    dialog.field.setText("Brown")
    dialog.preview.click()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    QTest.qWait(35)
    assert host.cancelled == 1
    assert not host.findChildren(TextChoice)
    host.answer(preview())
    assert not host.edits


def test_invalid_info_or_no_selection_never_shows_dialog(host):
    for options in (
        dict(size=-1),
        dict(color=[1, 1, 2]),
        dict(warning=None),
        dict(spacing=float("nan")),
    ):
        Window.replace_text(host)
        host.answer(info(**options))
        assert "verify" in host.notices[-1]
    assert not host.findChildren(TextChoice)
    host.state["reason"] = "Read only"
    Window.replace_text(host)
    host.state["reason"] = ""
    host.busy = True
    Window.replace_text(host)
    host.busy = False
    host.canvas.selected.clear()
    Window.replace_text(host)
    assert len(host.calls) == 4


def test_keyboard_spacing_only_preserves_text_and_rechecks_fitted_limit(host):
    dialog = choose(host, size=18)
    assert not dialog.preview.isEnabled() and not dialog.reset_spacing.isEnabled()
    assert dialog.spacing.text() == "0" and "points" in dialog.spacing.accessibleName()
    QTest.keyClick(dialog.field, Qt.Key.Key_Tab)
    assert dialog.spacing.hasFocus()
    for invalid in ("", "+", ".", "NaN", "1e-3", "-1.081", "1.09", "0,1.2"):
        dialog.spacing.setText(invalid)
        assert dialog.spacing.text() == invalid
        assert not dialog.preview.isEnabled() and "1.08" in dialog.status.text()
    dialog.spacing.selectAll()
    QTest.keyClicks(dialog.spacing, "1.08")
    assert dialog.preview.isEnabled() and len(host.calls) == 1
    QTest.keyClick(dialog.spacing, Qt.Key.Key_Return)
    assert not dialog.spacing.isEnabled() and not dialog.reset_spacing.isEnabled()
    assert host.calls[-1][1]["spacing"] == 1.08
    host.answer(dict(error="Spacing too large for the fitted size."))
    assert "fitted" in dialog.status.text() and not dialog.go.isEnabled()
    dialog.spacing.setText("-0,125")
    dialog.preview.click()
    options = dict(rects=[[12, 32, 52, 47]], value="Green", spacing=-0.125, allow_substitute=False)
    assert host.calls[-1] == ("text_preview", dict(index=3, **options))
    host.answer(preview(spacing=-0.125))
    assert "-0.125 pt spacing" in dialog.fit.text() and dialog.go.isEnabled()
    QTest.keyClick(dialog.go, Qt.Key.Key_Return)
    assert host.edits == [("replace", options)]


def test_spacing_change_reset_and_unmodified_pdf_precision(host):
    original = 0.123456789
    dialog = choose(host, spacing=original)
    dialog.field.setText("Brown")
    dialog.preview.click()
    assert "spacing" not in host.calls[-1][1]
    host.answer(preview(spacing=original))
    assert dialog.go.isEnabled()
    dialog.spacing.setText("0")
    assert not dialog.go.isEnabled() and dialog.crop.image is None
    dialog.preview.click()
    assert host.calls[-1][1]["spacing"] == 0
    host.answer(preview(spacing=0))
    assert "0 pt spacing" in dialog.fit.text()
    dialog.reset_spacing.click()
    assert dialog.spacing.text() == "0.123457"
    assert not dialog.go.isEnabled() and dialog.crop.image is None
    dialog.accept()
    assert not host.edits
    dialog.preview.click()
    assert "spacing" not in host.calls[-1][1]
    host.answer(preview(spacing=original))
    dialog.go.click()
    assert "spacing" not in host.edits[0][1]


def test_spacing_substitution_requires_consent_and_rejects_stale_preview(host):
    dialog = choose(host, font="Missing", warning="Review the substitute.")
    dialog.spacing.setText("+.2")
    assert not dialog.preview.isEnabled()
    dialog.consent.click()
    dialog.preview.click()
    assert host.calls[-1][1]["allow_substitute"] is True
    assert host.calls[-1][1]["spacing"] == 0.2
    dialog.spacing.setText("0.3")
    host.answer(preview(spacing=0.2))
    assert not dialog.go.isEnabled()
    dialog.preview.click()
    host.answer(preview(spacing=0.3))
    assert dialog.go.isEnabled()
    dialog.consent.click()
    dialog.accept()
    assert not host.edits and not dialog.preview.isEnabled()


@pytest.mark.parametrize("stage", ["info", "preview", "apply"])
def test_target_changed_closes_without_edit(host, stage):
    Window.replace_text(host)
    if stage == "info":
        host.model.epoch += 1
        host.answer(info())
    else:
        host.answer(info())
        dialog = QApplication.activeModalWidget()
        dialog.field.setText("Brown")
        dialog.preview.click()
        if stage == "preview":
            host.canvas.selected[0][0] += 1
            host.answer(preview())
        else:
            host.answer(preview())
            host.state["revision"] += 1
            dialog.go.click()
    assert "selection changed" in host.notices[-1]
    assert not host.edits and not QApplication.activeModalWidget()


@pytest.fixture
def editor(app, monkeypatch):
    alerts = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: alerts.append(box.text()))
    window = Window(editor=True)
    window.show()
    yield window
    if app.activeModalWidget():
        app.activeModalWidget().reject()
    window.bridge.stop(discard=True)
    window.hide()
    window.deleteLater()
    assert not alerts


def test_editor_real_crops_standard_fonts_rotations_and_saved_copy(tmp_path, app, editor):
    from pypdf import PdfReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen.canvas import Canvas

    faces = (
        "Times-Bold",
        "Times-Roman",
        "Times-Italic",
        "Times-BoldItalic",
        "Helvetica",
        "Helvetica-Bold",
        "Helvetica-Oblique",
        "Helvetica-BoldOblique",
        "Courier",
        "Courier-Bold",
        "Courier-Oblique",
        "Courier-BoldOblique",
    )
    cases = [(faces[0], angle) for angle in (0, 90, 180, 270)]
    cases.extend((face, 0) for face in faces[1:])
    source, output = tmp_path / "ink.pdf", tmp_path / "result.pdf"
    canvas = Canvas(str(source), invariant=True)
    for face, rotation in cases:
        canvas.setPageSize((150, 420) if rotation % 180 else (420, 150))
        canvas.setPageRotation(rotation)
        canvas.setFillColorRGB(0.125, 0.375, 0.625)
        canvas.setFont(face, 18)
        canvas.drawString(40, 70, "Proof Green copy")
        canvas.showPage()
    canvas.save()
    before = source.read_bytes()
    window = editor
    window.open_file(source)
    wait(lambda: window.ready)
    for i, (face, rotation) in enumerate(cases):
        if i == 1:
            window.theme.click()
        window.goto(i)
        wait(lambda: window.ready and window.index == i)
        words = window.canvas.data["words"]
        window.canvas.selected = [next(word for word in words if word[4] == "Green")]
        window.replace_text()
        wait(lambda: isinstance(app.activeModalWidget(), TextChoice))
        dialog = app.activeModalWidget()
        assert face in dialog.source.text() and "18 pt" in dialog.source.text()
        assert dialog.ink.text() == "Ink #20609F" and not dialog.consent.isVisible()
        if i == 0:
            dialog.field.setText("Indigo" * 20)
            dialog.preview.click()
            wait(lambda: not window.busy)
            assert "too small" in dialog.status.text() and not dialog.go.isEnabled()
        dialog.field.setText("Indigo")
        dialog.preview.click()
        wait(lambda: not window.busy)
        assert window.state["revision"] == i
        assert dialog.go.isEnabled(), dialog.status.text()
        # Compare with the writer's metrics, independently of the worker.
        size = min(18, 18 * stringWidth("Green", face, 1) / stringWidth("Indigo", face, 1))
        expected = f"{size:.2f}".rstrip("0").rstrip(".") + " pt"
        assert face in dialog.fit.text() and expected in dialog.fit.text()
        crop = dialog.crop.image
        assert crop.width() > crop.height() and not dialog.crop.pixmap().isNull()
        assert bytes(crop.constBits()).count(b"\xff") < crop.sizeInBytes() * 0.99
        if i == 0:
            upright = crop.copy()
        if rotation:
            assert crop == upright
        dialog.go.click()
        wait(lambda: window.ready and window.state["revision"] == i + 1)
    window.save(output)
    wait(lambda: not window.busy and output.exists())
    assert source.read_bytes() == before
    saved = PdfReader(output, strict=True)
    assert len(saved.pages) == len(cases)
    for page, (_, rotation) in zip(saved.pages, cases, strict=True):
        assert page.rotation == rotation
        assert page.extract_text().split() == ["Proof", "Indigo", "copy"]


def test_editor_unembedded_arial_requires_fresh_consent(tmp_path, app, editor):
    import pymupdf as pdf
    from pypdf import PdfReader

    source, output = tmp_path / "alias.pdf", tmp_path / "result.pdf"
    with pdf.open() as document:
        page = document.new_page(width=420, height=150)
        page.insert_text((30, 72), "Proof Green copy", fontsize=18)
        document.xref_set_key(page.get_fonts()[0][0], "BaseFont", "/ArialMT")
        document.save(source)
    before = source.read_bytes()
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.theme.click()
    editor.canvas.selected = [w for w in editor.canvas.data["words"] if w[4] == "Green"]
    for cancel in (True, False):
        editor.replace_text()
        wait(lambda: isinstance(app.activeModalWidget(), TextChoice))
        dialog = app.activeModalWidget()
        assert "ArialMT" in dialog.source.text() and "Helvetica" in dialog.warning.text()
        assert dialog.consent.isVisible() and not dialog.consent.isChecked()
        dialog.field.setText("Blue")
        assert not dialog.preview.isEnabled() and not dialog.go.isEnabled()
        dialog.accept()
        assert dialog.isVisible() and not editor.busy
        QTest.keyClick(dialog.consent, Qt.Key.Key_Space)
        dialog.preview.click()
        wait(lambda: not editor.busy)
        assert dialog.go.isEnabled(), dialog.status.text()
        assert "Helvetica" in dialog.fit.text() and not dialog.crop.image.isNull()
        assert editor.state["revision"] == 0
        if cancel:
            dialog.cancel.click()
            assert not editor.busy and editor.state["revision"] == 0
        else:
            dialog.go.click()
    wait(lambda: editor.ready and editor.state["revision"] == 1)
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    assert source.read_bytes() == before
    runs = []

    def collect(text, matrix, position, font, size):
        if text.strip():
            runs.append((text.strip(), font["/BaseFont"]))

    page = PdfReader(output, strict=True).pages[0]
    assert page.extract_text(visitor_text=collect).split() == ["Proof", "Blue", "copy"]
    assert runs == [("Proof", "/ArialMT"), ("Blue", "/Helvetica"), ("copy", "/ArialMT")]


def test_editor_spacing_only_keyboard_rotated_undo_redo_and_pdfium(tmp_path, app, editor):
    import pypdfium2 as pdfium
    from pypdf import PdfReader
    from reportlab.pdfgen.canvas import Canvas

    source, output = tmp_path / "spacing.pdf", tmp_path / "result.pdf"
    canvas = Canvas(str(source), pagesize=(150, 420), invariant=True)
    canvas.setPageRotation(90)
    text = canvas.beginText(35, 72)
    text.setFont("Times-Bold", 18)
    text.setCharSpace(0.25)
    text.textOut("Proof Green copy")
    canvas.drawText(text)
    canvas.showPage()
    canvas.save()
    before = source.read_bytes()
    editor.open_file(source)
    wait(lambda: editor.ready)
    x, y, r, b, *_ = next(w for w in editor.canvas.data["words"] if w[4] == "Green")
    point = QPoint(round((x + r) * editor.zoom / 2), round((y + b) * editor.zoom / 2))
    QTest.mouseClick(editor.canvas, Qt.MouseButton.LeftButton, pos=point)
    editor.replace.click()
    wait(lambda: isinstance(app.activeModalWidget(), TextChoice))
    dialog = app.activeModalWidget()
    wait(dialog.field.hasFocus)
    assert dialog.field.text() == "Green" and dialog.spacing.text() == "0.25"
    QTest.keyClick(dialog.field, Qt.Key.Key_Tab)
    QTest.keyClicks(dialog.spacing, "1.08")
    QTest.keyClick(dialog.spacing, Qt.Key.Key_Return)
    wait(lambda: not editor.busy)
    assert "fitted" in dialog.status.text() and not dialog.go.isEnabled()
    dialog.reset_spacing.click()
    assert dialog.spacing.text() == "0.25" and not dialog.preview.isEnabled()
    QTest.keyClicks(dialog.spacing, "-0.125")
    QTest.keyClick(dialog.spacing, Qt.Key.Key_Return)
    wait(lambda: not editor.busy)
    assert dialog.go.isEnabled(), dialog.status.text()
    assert "18 pt" in dialog.fit.text() and "-0.125 pt spacing" in dialog.fit.text()
    assert editor.state["revision"] == 0
    QTest.keyClick(dialog.go, Qt.Key.Key_Return)
    wait(lambda: editor.ready and editor.state["revision"] == 1)
    assert [w[4] for w in editor.canvas.selected] == ["Green"]
    editor.undo.click()
    wait(lambda: editor.ready and editor.state["revision"] == 2)
    editor.redo.click()
    wait(lambda: editor.ready and editor.state["revision"] == 3)
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    assert source.read_bytes() == before
    page = PdfReader(output, strict=True).pages[0]
    assert page.rotation == 90
    assert page.extract_text().split() == ["Proof", "Green", "copy"]

    def left_edges(path):
        # PDFium's text order on rotated pages can vary with run grouping.
        with pdfium.PdfDocument(path) as document:
            layer = document[0].get_textpage()
            return sorted(
                layer.get_charbox(i)[0]
                for i in range(layer.count_chars())
                if not layer.get_text_range(i, 1).isspace()
            )

    # Five letters in each of Proof and Green. Only Green's internal
    # distances move, by -0.375 pt per gap. The suffix stays anchored.
    original, revised = left_edges(source), left_edges(output)
    differences = [b - a for a, b in zip(original, revised, strict=True)]
    assert differences == pytest.approx(
        [0] * 6 + [-0.375, -0.75, -1.125, -1.5] + [0] * 4, abs=0.001
    )


def test_multiple_kerning_pairs_preview_and_clear(host):
    dialog = choose(host)
    assert not dialog.pair_gap.isEnabled()
    dialog.field.setCursorPosition(1)
    assert dialog.pair_gap.isEnabled() and "G | r" in dialog.pair_name.text()
    dialog.pair_gap.setFocus()
    dialog.pair_gap.selectAll()
    QTest.keyClicks(dialog.pair_gap, "-0.5")
    assert dialog.pair_gap.text() == "-0.5"
    dialog.field.setSelection(2, 2)
    assert "e | e" in dialog.pair_name.text()
    dialog.pair_gap.setText("0,25")
    pairs = [[1, -0.5], [3, 0.25]]
    dialog.preview.click()
    assert host.calls[-1][1]["kerning"] == pairs and not dialog.pair_gap.isEnabled()
    host.answer(preview(kerning=[[1, -0.5]]))
    assert not dialog.go.isEnabled()
    dialog.preview.click()
    host.answer(preview(kerning=pairs))
    assert dialog.go.isEnabled() and "2 kerned" in dialog.fit.text()
    dialog.field.setCursorPosition(1)
    assert dialog.pair_gap.text() == "-0.5"
    dialog.pair_gap.setText("0.99")
    assert not dialog.go.isEnabled() and not dialog.preview.isEnabled()
    dialog.clear_pairs.click()
    assert not dialog.pairs and not dialog.preview.isEnabled()
    dialog.pair_gap.setText("-0.5")
    dialog.field.setText("Green tea")
    assert not dialog.pairs
    dialog.reject()


def test_editor_kerning_through_worker(tmp_path, app, editor):
    from tests.test_tracking_reference import notice, verify

    source, saved = tmp_path / "permit.pdf", tmp_path / "result.pdf"
    original, _ = notice("Helvetica", 0, 0)
    source.write_bytes(original)
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.canvas.selected = [editor.canvas.data["words"][1]]
    editor.canvas.selection.emit()
    editor.replace.click()
    wait(lambda: isinstance(app.activeModalWidget(), TextChoice))
    dialog = app.activeModalWidget()
    dialog.field.setCursorPosition(1)
    dialog.pair_gap.setText("-0.5")
    dialog.field.setCursorPosition(4)
    dialog.pair_gap.setText("0.5")
    dialog.preview.click()
    wait(lambda: not editor.busy)
    assert dialog.go.isEnabled(), dialog.status.text()
    dialog.go.click()
    wait(lambda: editor.ready and editor.state["revision"] == 1)
    editor.replace.click()
    wait(lambda: isinstance(app.activeModalWidget(), TextChoice))
    dialog = app.activeModalWidget()
    assert dialog.kerning() == [[1, -0.5], [4, 0.5]] and not dialog.preview.isEnabled()
    dialog.clear_pairs.click()
    dialog.preview.click()
    wait(lambda: not editor.busy)
    assert dialog.go.isEnabled(), dialog.status.text()
    dialog.go.click()
    wait(lambda: editor.ready and editor.state["revision"] == 2)
    editor.save(saved)
    wait(lambda: not editor.busy and saved.exists())
    verify(original, saved.read_bytes())
