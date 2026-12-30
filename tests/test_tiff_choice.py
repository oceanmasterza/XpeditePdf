"""TIFF file grouping in Create PDF and page ranges in Editor export."""

import pypdfium2 as pdfium
import pytest
from PIL import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox, QPushButton
from reportlab.pdfgen.canvas import Canvas

from apps.create_choice import CreateChoice
from apps.window import Window
from tests.test_create_choice import active, destination, wait
from tests.tile_samples import tiled


@pytest.fixture
def editor(monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    window = Window(editor=True)
    window.show()
    yield window
    if app.activeModalWidget():
        app.activeModalWidget().reject()
    window.bridge.stop(discard=True)
    window.hide()
    window.deleteLater()
    QTest.qWait(10)
    assert not errors


def images(editor):
    editor.welcome_create.click()
    dialog = active(CreateChoice)
    dialog.sources.button(1).click()
    return dialog


@pytest.mark.parametrize("suffix", [".tif", ".TIFF"])
def test_file_count_switches_without_reading_inputs(editor, tmp_path, monkeypatch, suffix):
    paths = iter(["cover.jpeg", "scan" + suffix, "end.png"])

    def select(parent, title, folder, formats):
        assert title == "Add images in page order"
        assert all(
            pattern in formats
            for pattern in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.tif ", "*.tiff")
        )
        return [str(tmp_path / next(paths))], ""

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", select)
    monkeypatch.setattr(Image, "open", lambda *_: pytest.fail("GUI opened an image"))
    dialog = images(editor)
    pane = dialog.images
    assert "TIFF" in dialog.status.text() and not dialog.go.isEnabled()
    pane.add.click()
    assert dialog.status.text() == "1 page   ·   Choose a new PDF filename."
    pane.add.click()
    assert dialog.status.text() == "2 files   ·   One page per TIFF frame."
    pane.add.click()
    assert dialog.status.text().startswith("3 files")
    pane.files.setCurrentRow(1)
    pane.remove.click()
    assert dialog.status.text() == "2 pages   ·   Choose a new PDF filename."
    assert editor.bridge.proc is None


@pytest.mark.parametrize("layout", ["strips", "tiles"])
def test_create_mixed_files_keeps_tiff_frames_together(editor, tmp_path, monkeypatch, layout):
    cover, scans, end = tmp_path / "cover.jpg", tmp_path / "scans.TIF", tmp_path / "end.png"
    output = tmp_path / "mixed.pdf"
    Image.new("RGB", (160, 80), "red").save(cover, dpi=(144, 144))
    with (
        Image.new("RGB", (180, 120), "green") as first,
        Image.new("RGB", (120, 180), "blue") as last,
    ):
        if layout == "tiles":
            scans.write_bytes(tiled([first, last], codec="tiff_lzw", dpi=(144, 144)))
        else:
            first.save(scans, save_all=True, append_images=[last], dpi=(144, 144))
    Image.new("L", (80, 60), 128).save(end)
    originals = {path: path.read_bytes() for path in (cover, scans, end)}
    monkeypatch.setattr(
        QFileDialog, "getOpenFileNames", lambda *_: ([str(scans), str(cover), str(end)], "")
    )
    destination(monkeypatch, output)
    editor.theme.click()
    dialog = images(editor)
    pane = dialog.images
    pane.add.click()
    wait(pane.files.hasFocus)
    QTest.keyClick(pane.files, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
    assert pane.options()["images"] == list(map(str, originals))
    assert pane.files.item(1).toolTip() == str(scans)
    assert dialog.status.text().startswith("3 files")
    dialog.go.click()
    wait(lambda: not editor.busy)
    assert output.exists(), editor.note.text()
    active(QMessageBox).button(QMessageBox.StandardButton.Close).click()
    assert "4 pages" in editor.note.toolTip() and not editor.path
    assert originals == {path: path.read_bytes() for path in originals}
    with pdfium.PdfDocument(output) as saved:
        assert len(saved) == 4
        sizes = [(80, 40), (90, 60), (60, 90), (60, 45)]
        colours = [(255, 0, 0), (0, 128, 0), (0, 0, 255), (128, 128, 128)]
        for i, (size, colour) in enumerate(zip(sizes, colours, strict=True)):
            page = saved[i]
            assert page.get_size() == pytest.approx(size)
            sample = page.render().to_pil().convert("RGB").getpixel((8, 8))
            assert sample == pytest.approx(colour, abs=2)


def test_tiff_range_exports_edited_pages_in_one_rgb_file(editor, tmp_path, monkeypatch):
    source, target = tmp_path / "panels.pdf", tmp_path / "range.tiff"
    canvas = Canvas(str(source), invariant=True)
    for size, colour in (
        ((60, 30), (1, 0, 0)),
        ((80, 40), (0, 1, 0)),
        ((120, 60), (0, 0, 1)),
        ((90, 45), (0, 0, 0)),
    ):
        canvas.setPageSize(size)
        canvas.setFillColorRGB(*colour)
        canvas.rect(0, 0, *size, stroke=0, fill=1)
        canvas.showPage()
    canvas.save()
    before = source.read_bytes()
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.goto(1)
    wait(lambda: editor.ready)
    editor.rotate.click()
    wait(lambda: editor.ready and editor.state["revision"] == 1)
    editor.goto(0)
    wait(lambda: editor.ready)
    items, ranges, destinations, messages = [], [], [], []

    def choose():
        # Advance the real format and page-number dialogs, including their
        # displayed choices and bounds. Only the OS filename dialog is stubbed.
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QInputDialog):
            if dialog:
                dialog.reject()
            return
        if dialog.inputMode() == QInputDialog.InputMode.TextInput:
            items.append((dialog.labelText(), dialog.comboBoxItems()))
            dialog.setTextValue("TIFF")
        else:
            ranges.append((dialog.labelText(), dialog.intMinimum(), dialog.intMaximum()))
            dialog.setIntValue(2 if len(ranges) == 1 else 3)
        if len(ranges) < 2:
            QTimer.singleShot(5, choose)
        dialog.accept()

    def choose_target(parent, title, stem, formats, **kwargs):
        destinations.append((stem, formats))
        return str(target), "TIFF"

    notify = editor.notify

    def record(message):
        messages.append(message)
        notify(message)

    monkeypatch.setattr(editor, "notify", record)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose_target)
    QTimer.singleShot(5, choose)
    next(b for b in editor.findChildren(QPushButton) if b.text() == "Export").click()
    assert "TIFF" in items[0][1] and "144 dpi RGB" in items[0][0]
    assert ranges == [("First page", 1, 4), ("Last page", 2, 4)]
    assert destinations == [(str(tmp_path / "panels - export.tiff"), "TIFF (*.tiff)")]
    wait(lambda: not editor.busy)
    assert target.exists(), editor.note.text()
    assert "Exporting TIFF   1 / 2" in messages
    assert "Checking TIFF   0 / 2" in messages and "Checking TIFF   2 / 2" in messages
    assert source.read_bytes() == before and editor.state["dirty"] and editor.index == 0
    with Image.open(target) as image:
        assert image.format == "TIFF" and image.n_frames == 2
        for i, (size, colour) in enumerate((((80, 160), (0, 255, 0)), ((240, 120), (0, 0, 255)))):
            image.seek(i)
            assert image.size == size and image.mode == "RGB"
            assert image.info["dpi"] == pytest.approx((144, 144))
            assert image.getpixel((12, 12)) == colour


def test_range_cancellation_and_existing_current_page_formats(editor, monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(editor, "job", lambda action, callback, title, **opts: sent.append(opts))
    monkeypatch.setattr(editor, "page_range", lambda: None)
    monkeypatch.setattr(
        editor, "output_path", lambda extension, tag: str(tmp_path / f"page.{extension}")
    )
    editor.index = 4
    editor.export_as("tiff")
    assert not sent
    for fmt in ("png", "jpeg", "webp"):
        editor.export_as(fmt)
        assert sent[-1] == dict(first=4, last=5, fmt=fmt, path=str(tmp_path / f"page.{fmt}"))


def test_progress_phase_labels_only_apply_to_tiff_export(editor):
    editor.job_title = "Exporting"
    editor.progress(3, 4)
    assert editor.note.text() == "Exporting   3 / 4"
    editor.job_title = "Exporting TIFF"
    editor.progress(3, 4)
    assert editor.note.text() == "Checking TIFF   1 / 2"
