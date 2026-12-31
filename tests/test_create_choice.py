"""Qt creation workflows with fresh files, unchanged inputs and no automatic open."""

from time import monotonic

import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from reportlab.pdfgen.canvas import Canvas

from apps.create_choice import CreateChoice, offer_open
from apps.text_choice import TextChoice
from apps.window import Window


def wait(check):
    deadline = monotonic() + 10
    while not check():
        assert monotonic() < deadline, "Timed out waiting for PDF creation"
        QTest.qWait(12)


def active(cls):
    wait(lambda: isinstance(QApplication.activeModalWidget(), cls))
    return QApplication.activeModalWidget()


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    application.setStyle("Fusion")
    return application


@pytest.fixture
def win(app, monkeypatch):
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    window = Window()
    window.resize(930, 620)
    window.show()
    QTest.qWait(40)
    yield window
    if app.activeModalWidget():
        app.activeModalWidget().reject()
    window.bridge.stop(discard=True)
    window.hide()
    window.deleteLater()
    QTest.qWait(15)
    assert not errors


def destination(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(path), "PDF"))


def test_welcome_shortcut_presets_custom_limits_and_invalid_inputs(win):
    assert win.welcome_create.isVisible() and not win.create_button.isVisible()
    QTest.keyClick(win, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
    dialog = active(CreateChoice)
    blank = dialog.blank
    assert blank.page_width.isReadOnly() and blank.page_height.isReadOnly()
    assert blank.options()["blank"] == pytest.approx(
        dict(width=210 * 72 / 25.4, height=297 * 72 / 25.4, count=1)
    )
    blank.paper.setCurrentText("Letter")
    blank.orientation.setCurrentText("Landscape")
    assert blank.options()["blank"] == pytest.approx(dict(width=792, height=612, count=1))
    blank.paper.setCurrentText("Custom")
    assert not blank.page_width.isReadOnly()
    blank.page_width.setText("127")
    blank.page_height.setText("190,5")
    assert blank.orientation.currentText() == "Portrait"
    blank.orientation.setCurrentText("Landscape")
    assert blank.options()["blank"] == pytest.approx(dict(width=540, height=360, count=1))
    for value in ("", "-1", "3.5", "nan", "1e3", "5080.1"):
        blank.page_width.setText(value)
        assert not dialog.go.isEnabled() and "mm" in dialog.status.text()
    blank.page_width.setText("5080")
    for value in ("0", "-1", "1.2", "1001", ""):
        blank.count.setText(value)
        assert not dialog.go.isEnabled()
    blank.count.setText("1000")
    assert dialog.go.isEnabled()
    assert blank.options()["blank"]["width"] == 14400
    dialog.sources.button(1).click()
    assert not dialog.go.isEnabled()
    dialog.sources.button(0).click()
    assert dialog.go.isEnabled() and blank.page_width.text() == "5080"
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert not win.busy and not win.path


def test_destination_never_overwrites_and_picker_cancel_keeps_values(win, tmp_path, monkeypatch):
    path = tmp_path / "existing.pdf"
    path.write_bytes(b"unchanged")
    win.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.blank.count.setText("7")
    for filename in (path, tmp_path / "existing", tmp_path / "other.csv", ""):
        destination(monkeypatch, filename)
        dialog.go.click()
        assert not win.busy and dialog.isVisible()
        assert dialog.blank.count.text() == "7"
    assert path.read_bytes() == b"unchanged"
    dialog.reject()
    offer_open(win, path, dict(path=str(tmp_path / "different.pdf"), count=7))
    assert not QApplication.activeModalWidget() and not win.path
    assert "confirm" in win.note.text()


def test_narrow_header_reserves_space_for_extension(win):
    from apps.window import FileTitle

    title = FileTitle(win)
    metrics = title.fontMetrics()
    for suffix in (".pdf", ".PDF"):
        for extra in ("", "…", "WW…", "Document…"):
            width = metrics.horizontalAdvance(extra + suffix)
            title.resize(width, 30)
            title.show_name("Wide landscape " * 5 + suffix)
            # Qt clamps resize requests to the header's minimum. With Segoe UI
            # the entire extension can be much narrower than that minimum.
            assert title.minimumWidth() == max(50, metrics.horizontalAdvance(suffix))
            assert title.width() == max(width, title.minimumWidth())
            assert title.text().endswith(suffix)
            assert metrics.horizontalAdvance(title.text()) <= title.contentsRect().width()


def test_blank_custom_open_and_header(win, tmp_path, monkeypatch):
    path = tmp_path / ("Wide landscape " * 5 + "copy.pdf")
    destination(monkeypatch, path.with_suffix(""))
    win.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.blank.paper.setCurrentText("Custom")
    dialog.blank.page_width.setText("254")
    dialog.blank.page_height.setText("127")
    dialog.blank.count.setText("3")
    QTest.keyClick(dialog.blank.count, Qt.Key.Key_Return)
    assert win.busy and win.cancel.isVisible() and not win.welcome_create.isEnabled()
    win.create_pdf()
    assert not QApplication.activeModalWidget()
    box = active(QMessageBox)
    assert box.defaultButton() == box.escapeButton() == box.button(QMessageBox.StandardButton.Close)
    assert path.is_file() and not win.path
    reader = PdfReader(path, strict=True)
    assert len(reader.pages) == 3
    for page in reader.pages:
        assert tuple(page.mediabox) == pytest.approx((0, 0, 720, 360))
    box.button(QMessageBox.StandardButton.Open).click()
    wait(lambda: win.ready and win.path == path)
    assert win.state["count"] == 3 and win.create_button.isVisible()
    win.resize(900, 550)
    QTest.qWait(30)
    assert win.title.text().endswith(".pdf") and win.title.toolTip() == str(path)
    assert win.title.fontMetrics().horizontalAdvance(win.title.text()) <= win.title.width()
    win.create_button.click()
    active(CreateChoice).reject()
    assert win.path == path


@pytest.mark.parametrize(
    "keypad", [Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier]
)
def test_image_order_keys_belong_to_the_list(win, monkeypatch, keypad):
    alt = Qt.KeyboardModifier.AltModifier | keypad
    paths = ["first.jpg", "second.jpg"]
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: (paths, "Images"))
    win.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.sources.button(1).click()
    pane = dialog.images
    pane.add.click()
    wait(pane.files.hasFocus)
    pane.add.setFocus()
    wait(pane.add.hasFocus)
    QTest.keyClick(pane.add, Qt.Key.Key_Down, alt)
    QTest.keyClick(pane.add, Qt.Key.Key_Delete, keypad)
    assert pane.options()["images"] == paths
    pane.files.setFocus()
    wait(pane.files.hasFocus)
    for modifier in (Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier):
        QTest.keyClick(pane.files, Qt.Key.Key_Delete, modifier | keypad)
        assert pane.options()["images"] == paths
    QTest.keyClick(pane.files, Qt.Key.Key_Down, alt)
    assert pane.options()["images"] == paths[::-1] and pane.files.currentRow() == 1
    QTest.keyClick(pane.files, Qt.Key.Key_Down, alt)
    assert pane.options()["images"] == paths[::-1] and pane.files.currentRow() == 1
    QTest.keyClick(pane.files, Qt.Key.Key_Up, alt)
    assert pane.options()["images"] == paths and pane.files.currentRow() == 0
    QTest.keyClick(pane.files, Qt.Key.Key_Delete, keypad)
    assert pane.options()["images"] == ["second.jpg"]
    dialog.reject()


def test_header_resizes_for_larger_font(win):
    title = win.title
    title.show_name("Wide landscape " * 5 + "copy.PDF")
    font = title.font()
    font.setPixelSize(44)
    title.setFont(font)
    assert title.minimumWidth() >= title.fontMetrics().horizontalAdvance(".PDF")
    assert title.text().endswith(".PDF")


def test_image_order_uses_selection_even_when_cursor_stays_behind(win, monkeypatch):
    paths = ["first.jpg", "second.jpg", "third.jpg"]
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: (paths, "Images"))
    win.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.sources.button(1).click()
    pane = dialog.images
    pane.add.click()
    files = pane.files
    files.clearSelection()
    assert files.currentRow() == 0
    assert not any(button.isEnabled() for button in (pane.up, pane.down, pane.remove))
    pane.shift(1)
    pane.drop()
    assert pane.options()["images"] == paths
    files.item(2).setSelected(True)
    assert files.currentRow() == 0
    assert pane.up.isEnabled() and not pane.down.isEnabled()
    pane.up.click()
    assert pane.options()["images"] == [paths[0], paths[2], paths[1]]
    files.clearSelection()
    files.item(0).setSelected(True)
    assert files.currentRow() == 1
    pane.remove.click()
    assert pane.options()["images"] == paths[:0:-1]
    dialog.reject()


def test_dark_image_order_and_keyboard_with_independent_reopen(win, tmp_path, monkeypatch):
    win.theme.click()
    dest = tmp_path / "ordered.pdf"
    destination(monkeypatch, dest)
    paths = [tmp_path / "first.jpg", tmp_path / "second.png", tmp_path / "extra.png"]
    Image.new("RGB", (160, 80), "red").save(paths[0], dpi=(144, 144))
    Image.new("RGBA", (80, 160), (0, 0, 255, 128)).save(paths[1])
    Image.new("L", (20, 20), 128).save(paths[2])
    originals = [p.read_bytes() for p in paths]
    monkeypatch.setattr(
        QFileDialog, "getOpenFileNames", lambda *_: (list(map(str, paths)), "Images")
    )
    win.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.sources.button(1).click()
    pane = dialog.images
    assert not dialog.go.isEnabled() and not pane.up.isEnabled()
    pane.add.click()
    assert pane.files.item(1).toolTip() == str(paths[1])
    assert not pane.up.isEnabled() and pane.down.isEnabled()
    pane.down.click()
    wait(pane.files.hasFocus)
    QTest.keyClick(pane.files, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
    assert pane.options()["images"] == list(map(str, paths))
    QTest.keyClick(pane.files, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
    pane.files.setCurrentRow(2)
    QTest.keyClick(pane.files, Qt.Key.Key_Delete)
    assert pane.options()["images"] == [str(paths[1]), str(paths[0])]
    dialog.go.click()
    box = active(QMessageBox)
    QTest.keyClick(box, Qt.Key.Key_Escape)
    assert not win.path and [p.read_bytes() for p in paths] == originals
    with pdfium.PdfDocument(dest) as document:
        assert len(document) == 2
        assert document[0].get_size() == pytest.approx((60, 120))
        assert document[1].get_size() == pytest.approx((80, 40))
        for i, expected in enumerate(((127, 127, 255), (255, 0, 0))):
            image = document[i].render().to_pil().convert("RGB")
            assert image.getpixel((12, 12)) == pytest.approx(expected, abs=2)


def test_create_and_cancel_open_preserves_pending_letter_spacing(win, tmp_path, monkeypatch):
    current = tmp_path / "current.pdf"
    output = tmp_path / "letter.pdf"
    canvas = Canvas(str(current), pagesize=(420, 150), invariant=True)
    canvas.setFont("Times-Bold", 18)
    canvas.drawString(35, 72, "Proof Green copy")
    canvas.showPage()
    canvas.save()
    before = current.read_bytes()
    win.open_file(current)
    wait(lambda: win.ready)
    win.switch.click()
    win.canvas.selected = [w for w in win.canvas.data["words"] if w[4] == "Green"]
    win.replace_text()
    choice = active(TextChoice)
    choice.spacing.setText("-0.25")
    choice.preview.click()
    wait(choice.go.isEnabled)
    choice.go.click()
    wait(lambda: win.ready and win.state["revision"] == 1)
    selection = list(win.canvas.selected)
    prompts = []

    def keep(*args):
        prompts.append(args[1])
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", keep)
    destination(monkeypatch, output)
    win.create_button.click()
    dialog = active(CreateChoice)
    dialog.blank.paper.setCurrentText("Letter")
    dialog.blank.orientation.setCurrentText("Landscape")
    dialog.go.click()
    box = active(QMessageBox)
    assert win.state["dirty"] and win.path == current and not prompts
    box.button(QMessageBox.StandardButton.Open).click()
    assert prompts == ["Unsaved changes"]
    assert win.state["revision"] == 1 and win.canvas.selected == selection
    assert current.read_bytes() == before and win.path == current
    assert tuple(PdfReader(output, strict=True).pages[0].mediabox) == (0, 0, 792, 612)
    win.replace_text()
    reopened = active(TextChoice)
    assert reopened.spacing.text() == "-0.25"
    reopened.reject()
    win.undo.click()
    wait(lambda: win.ready and win.state["revision"] == 2)


def test_cancel_during_creation_leaves_no_pdf(win, tmp_path, monkeypatch):
    output = tmp_path / "cancelled.pdf"
    destination(monkeypatch, output)
    win.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.blank.count.setText("1000")
    dialog.go.click()
    assert win.busy and win.cancel.isVisible()
    win.cancel.click()
    wait(lambda: not win.busy)
    assert "cancel" in win.note.text().lower()
    assert win.welcome_create.isEnabled() and not win.path
    assert not list(tmp_path.iterdir())


def test_image_list_limit_does_not_truncate_or_lose_existing_selection(win, monkeypatch):
    win.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.sources.button(1).click()
    pane = dialog.images
    paths = ["a.png"]
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: (paths.copy(), "Images"))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    pane.add.click()
    paths[:] = ["b.jpg"] * 1000
    pane.add.click()
    assert warnings and pane.options()["images"] == ["a.png"]
    pane.remove.click()
    assert not dialog.go.isEnabled() and pane.files.count() == 0
    pane.add.click()
    assert pane.files.count() == 1000 and not pane.add.isEnabled()
    assert pane.files.item(999).text().startswith("1000")
