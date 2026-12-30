"""Real Windows Qt inputs and worker; dialogs supply deterministic fixture paths."""

import time
from pathlib import Path

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from apps.window import Window


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


def wait(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting for desktop state"
        QTest.qWait(12)


@pytest.fixture
def window(app, monkeypatch):
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    win = Window()
    win.show()
    QTest.qWait(70)
    yield win
    win.bridge.stop()
    win.hide()
    win.deleteLater()
    assert not errors, errors


def click(button):
    assert button.isEnabled() and button.isVisible()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def test_reader_to_editor(window, source, tmp_path, monkeypatch):
    win = window
    path = tmp_path / "rotated.pdf"
    original = source.read_bytes()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(source), "PDF"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(path), "PDF"))
    Path("build").mkdir(exist_ok=True)
    win.grab().save("build/start.png")
    click(win.open_button)
    wait(lambda: win.ready)
    assert win.index == 0 and win.state["count"] == 3
    click(win.next)
    wait(lambda: win.ready and win.index == 1)
    win.scale(1)
    wait(lambda: win.ready and win.zoom > 1.5)
    win.paper.verticalScrollBar().setValue(50)
    canvas = win.canvas
    word = next(w for w in canvas.data["words"] if w[4] == "library")
    point = QPoint(
        round((word[0] + word[2]) * win.zoom / 2), round((word[1] + word[3]) * win.zoom / 2)
    )
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point)
    assert canvas.text() == "library"
    click(win.highlight)
    wait(lambda: win.ready and win.state["dirty"])

    def position():
        return (
            win.index,
            win.zoom,
            win.paper.verticalScrollBar().value(),
            canvas.text(),
            win.state.copy(),
        )

    before = position()
    assert before[2] > 0 and before[3] == "library"
    win.grab().save("build/reader.png")
    click(win.switch)
    QTest.qWait(80)
    assert win.editor and before == position()
    win.grab().save("build/editor.png")
    click(win.rotate)
    wait(lambda: win.ready and canvas.data["rotation"] == 90)
    click(win.undo)
    wait(lambda: win.ready and canvas.data["rotation"] == 0)
    click(win.redo)
    wait(lambda: win.ready and canvas.data["rotation"] == 90)
    click(win.save_button)
    wait(lambda: path.exists() and not win.busy)
    assert not win.state["dirty"]
    assert win.close()
    reader = PdfReader(path, strict=True)
    assert reader.pages[1].rotation == 90
    assert reader.pages[1]["/Annots"][0].get_object()["/Subtype"] == "/Highlight"
    assert source.read_bytes() == original
    reopened = Window(True)
    try:
        reopened.show()
        reopened.open_file(path)
        wait(lambda: reopened.ready)
        reopened.goto(1)
        wait(lambda: reopened.ready)
        assert reopened.canvas.data["rotation"] == 90
        reopened.toggle_theme()
        QTest.qWait(100)
        reopened.grab().save("build/reopened.png")
    finally:
        reopened.close()


def test_drag_highlight_search(window, source):
    win = window
    win.open_file(source)
    wait(lambda: win.ready)
    win.show_find()
    QTest.keyClicks(win.search, "report 3")
    QTest.keyClick(win.search, Qt.Key.Key_Return)
    wait(lambda: win.index == 2 and win.ready)
    assert win.canvas.hits
    words = win.canvas.data["words"]

    def center(value):
        x, y, r, b, *_ = next(w for w in words if w[4] == value)
        return QPoint(int((x + r) * win.zoom / 2), int((y + b) * win.zoom / 2))

    QTest.mousePress(win.canvas, Qt.MouseButton.LeftButton, pos=center("The"))
    QTest.mouseRelease(win.canvas, Qt.MouseButton.LeftButton, pos=center("today."))
    assert win.canvas.text() == "The library is open today."
    click(win.highlight)
    wait(lambda: win.state["dirty"] and win.ready)


@pytest.mark.parametrize("continuous", [False, True])
def test_keyboard_select_match_cycle_and_rotation(window, tmp_path, continuous):
    from benchmarks.typeproof import generate

    source = generate(tmp_path)
    original = source.read_bytes()
    window.open_file(source)
    wait(lambda: window.ready)
    if continuous:
        click(window.scroll_mode)
        wait(lambda: window.ready and window.flow is not None)
    window.show_find()
    window.search.setText("Oct")
    QTest.keyClick(window.search, Qt.Key.Key_Return)
    wait(lambda: window.ready and window.select_result.isEnabled() and not window.busy)
    click(window.select_result)
    assert not window.canvas.selected
    window.search.setText("October")
    assert not window.select_result.isEnabled()
    for index in (0, 1):
        QTest.keyClick(window.search, Qt.Key.Key_Return)
        wait(
            lambda: (
                window.index == index and window.ready and not window.busy and window.canvas.hits
            )
        )
        assert window.canvas.data["rotation"] == 90 * index
        expected = [w for w in window.canvas.data["words"] if w[4] == "October"]
        assert len(expected) == 2
        for word in [*expected, expected[0]]:
            window.select_result.setFocus()
            QTest.keyClick(window.select_result, Qt.Key.Key_Space)
            assert window.canvas.selected == [word]
            assert window.highlight.isEnabled()
            center = QPoint(
                round((word[0] + word[2]) * window.zoom / 2),
                round((word[1] + word[3]) * window.zoom / 2),
            )
            view = window.paper.viewport()
            assert view.rect().contains(window.canvas.mapTo(view, center))
    assert source.read_bytes() == original and not window.state["dirty"]


def test_print_range_through_qt_pdf_device(printer_thread, window, source, tmp_path):
    import pypdfium2 as pdfium
    from PySide6.QtPrintSupport import QPrinter

    from apps.printing import PrintJob

    window.open_file(source)
    wait(lambda: window.ready)
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    path = tmp_path / "print-device.pdf"
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(path))
    printer.setResolution(144)
    job = PrintJob(window, printer, range(1, 3))
    job.start()
    wait(lambda: window.print_job is None and not window.busy)
    assert job.position == 2
    with pdfium.PdfDocument(path) as out:
        assert len(out) == 2
        for page in range(2):
            bitmap = out[page].render()
            raster = bitmap.to_pil().convert("RGB")
            colors = (
                raster.getdata()
                if not hasattr(raster, "get_flattened_data")
                else raster.get_flattened_data()
            )
            green = sum(1 for r, g, b in colors if g > 100 and b < 30 and r < 30)
            assert green > 10000 if page == 0 else green == 0


def test_ocr_command_and_find(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QPushButton

    from tests.ocr.targets import SAMPLES
    from tests.ocr.test_overlay import scan_pdf

    source = tmp_path / "scan.pdf"
    data, _ = scan_pdf(SAMPLES["eng"])
    source.write_bytes(data)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a: ("English", True))
    window.open_file(source)
    wait(lambda: window.ready)
    assert not window.canvas.data["words"]
    click(window.switch)
    click(next(b for b in window.findChildren(QPushButton) if b.text() == "OCR page"))
    wait(lambda: window.ready and window.state["dirty"])
    window.search.setText("Invoice number")
    window.find(1)
    wait(lambda: window.ready and not window.busy and window.canvas.hits)
    output = tmp_path / "ocr.pdf"
    window.save(output)
    wait(lambda: output.exists() and not window.busy)
    assert "Invoice number" in PdfReader(output).pages[0].extract_text()
    assert data == source.read_bytes()


def test_ocr_range_editor_results_and_split(window, tmp_path, monkeypatch):
    from PySide6.QtCore import QTimer

    from apps.recognition import OcrRange, OcrResults
    from apps.split_choice import SplitChoice
    from tests.ocr.test_range import mixed_pdf

    source = mixed_pdf(tmp_path / "mixed.pdf")
    initial = source.read_bytes()
    window.resize(900, 550)
    window.open_file(source)
    wait(lambda: window.ready)
    click(window.switch)
    QTest.qWait(80)
    Path("build").mkdir(exist_ok=True)
    window.grab().save("build/range-editor.png")
    click(window.batch_scan)
    wait(lambda: isinstance(QApplication.activeModalWidget(), OcrRange))
    dialog = QApplication.activeModalWidget()
    assert dialog.first.text() == "1" and dialog.last.text() == "5"
    assert min(dialog.first.width(), dialog.last.width()) > 45
    dialog.grab().save("build/range-config.png")
    dialog.first.setText("4")
    dialog.last.setText("2")
    assert not dialog.go.isEnabled()
    dialog.last.setText("5")
    dialog.first.setText("")
    assert not dialog.go.isEnabled()
    dialog.first.setText("1")
    dialog.checks["eng"].click()
    assert not dialog.go.isEnabled()
    dialog.checks["eng"].click()
    dialog.checks["spa"].click()
    assert dialog.language() == "eng+spa"
    click(dialog.go)
    wait(lambda: isinstance(QApplication.activeModalWidget(), OcrResults))
    results = QApplication.activeModalWidget()
    results.grab().save("build/range-results.png")
    model = results.table.model()
    assert model.rowCount() == 5
    assert "Existing text" in model.index(0, 1).data()
    assert "Blank" in model.index(2, 1).data()
    assert "/ 100" in model.index(3, 2).data()
    assert results.page_index() == 1
    results.table.selectRow(3)
    click(results.inspect)
    wait(lambda: window.index == 3 and window.ready and window.state["dirty"])
    assert "Invoice" in [w[4] for w in window.canvas.data["words"]]
    click(window.undo)
    wait(lambda: window.ready and not window.state["dirty"])
    assert not window.canvas.data["words"]
    click(window.redo)
    wait(lambda: window.ready and window.state["dirty"])
    assert window.canvas.data["words"]
    click(window.theme)
    click(window.batch_scan)
    wait(lambda: isinstance(QApplication.activeModalWidget(), OcrRange))
    click(QApplication.activeModalWidget().go)
    wait(lambda: isinstance(QApplication.activeModalWidget(), OcrResults))
    results = QApplication.activeModalWidget()
    results.grab().save("build/range-dark.png")
    assert "5 skipped" in results.summary
    results.reject()
    assert window.state["revision"] == 3

    def split_every_two():
        choice = QApplication.activeModalWidget()
        assert isinstance(choice, SplitChoice)
        choice.values.setText("2")
        choice.folder.setText("parts")
        choice.go.click()

    QTimer.singleShot(0, split_every_two)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    window.split_pages()
    folder = tmp_path / "parts"
    wait(lambda: not window.busy and folder.exists())
    assert window.state["dirty"]
    files = sorted(folder.glob("*.pdf"))
    parts = [PdfReader(p, strict=True) for p in files]
    assert [len(item.pages) for item in parts] == [2, 2, 1]
    for part in parts[:2]:
        assert "Invoice number 7821" in part.pages[1].extract_text()
    assert initial == source.read_bytes()


def test_pdf_activity_through_desktop_worker(window, source, tmp_path, monkeypatch):
    from PySide6.QtCore import QTimer

    from apps.extract_choice import ExtractChoice
    from core import storage

    if not storage._protected_staging(tmp_path):
        pytest.skip("Requires fixed NTFS")
    dest = tmp_path / "checked.pdf"
    original = source.read_bytes()
    window.open_file(source)
    wait(lambda: window.ready)
    click(window.switch)
    messages = []
    display = window.notify

    def record(message):
        messages.append(message)
        display(message)

    def select():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, ExtractChoice)
        dialog.set_pages(2, 3)
        dialog.go.click()

    monkeypatch.setattr(window, "notify", record)
    monkeypatch.setattr(window, "output_path", lambda *_: str(dest))
    QTimer.singleShot(0, select)
    window.export_as("pdf")
    wait(lambda: not window.busy)
    assert dest.exists(), window.note.text()
    assert any(m.startswith("Writing PDF") and "KiB" in m for m in messages)
    assert "Checking PDF   0 / 2 pages" in messages
    assert messages.count("Finishing PDF…") == 1
    assert messages[-1] == "Exported " + str(dest)
    with PdfReader(dest, strict=True) as probe:
        assert len(probe.pages) == 2 and "Field report 2" in probe.pages[0].extract_text()
    assert source.read_bytes() == original
    window.pdf_activity(("write", 2**33, 0))
    assert messages[-1] == "Exported " + str(dest)


def test_pending_activity_does_not_replace_cancellation_status(window, monkeypatch):
    monkeypatch.setattr(window.bridge, "submit", lambda *_a, **_kw: None)
    monkeypatch.setattr(window.bridge, "interrupt", lambda: None)
    window.job("export", lambda _: None, "Preparing PDF")
    window.pdf_activity(("write", 2**33, 0))
    assert window.note.text() == "Writing PDF   8,192.0 MiB"
    window.cancel_job()
    window.pdf_activity(("check", 1, 3))
    window.progress(3, 3)
    assert window.note.text() == "Cancelling…"
    window.busy = False
    window.job("export", lambda _: None, "Preparing PDF")
    window.pdf_activity(("check", 0, 2))
    assert window.note.text() == "Checking PDF   0 / 2 pages"
    window.busy = False


def test_ocr_range_cancel_button(window, tmp_path):
    from apps.recognition import OcrRange
    from tests.ocr.test_range import mixed_pdf

    source = mixed_pdf(tmp_path / "mixed.pdf")
    window.open_file(source)
    wait(lambda: window.ready)
    click(window.switch)
    original = window.state.copy()
    seen = []

    def interrupt(done, total):
        if total // 2 + 2 <= done < total and not seen:
            seen.append(done)
            click(window.cancel)

    window.bridge.progress.connect(interrupt)
    click(window.batch_scan)
    wait(lambda: isinstance(QApplication.activeModalWidget(), OcrRange))
    click(QApplication.activeModalWidget().go)
    wait(lambda: not window.busy and seen)
    assert window.state == original
    assert "cancel" in window.note.text().lower()
    assert not list(tmp_path.rglob("*.dpapi"))
    window.goto(1)
    wait(lambda: window.ready)
    assert not window.canvas.data["words"]


def test_review_word_then_reopen(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    from apps.recognition import WordReview
    from tests.ocr.test_range import mixed_pdf, read_independent

    path = mixed_pdf(tmp_path / "review.pdf")
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: ("English", True))
    window.open_file(path)
    wait(lambda: window.ready)
    window.goto(3)
    wait(lambda: window.ready)
    click(window.switch)
    click(window.scan_button)
    wait(lambda: window.ready and window.scan_button.text() == "Review OCR")
    click(window.scan_button)
    wait(lambda: isinstance(QApplication.activeModalWidget(), WordReview))
    dialog = QApplication.activeModalWidget()
    assert dialog.table.currentIndex().row() == dialog.lowest
    dialog.table.selectRow(2)
    assert dialog.value.text() == "7821" and not dialog.apply.isEnabled()
    dialog.value.setFocus()
    dialog.value.selectAll()
    QTest.keyClicks(dialog.value, "12 34")
    assert not dialog.apply.isEnabled()
    dialog.value.selectAll()
    QTest.keyClicks(dialog.value, "1234")
    assert dialog.apply.isEnabled()
    assert not dialog.crop.pixmap().isNull()
    Path("build").mkdir(exist_ok=True)
    dialog.grab().save("build/word-review.png")
    click(dialog.apply)
    wait(lambda: window.ready and window.state["revision"] == 2)
    assert "1234" in [word[4] for word in window.canvas.data["words"]]
    click(window.undo)
    wait(lambda: window.ready and window.state["revision"] == 3)
    assert "7821" in [word[4] for word in window.canvas.data["words"]]
    click(window.redo)
    wait(lambda: window.ready and window.state["revision"] == 4)
    window.search.setText("Invoice number 1234")
    window.find(1)
    wait(lambda: window.ready and not window.busy and window.canvas.hits)
    output = tmp_path / "corrected.pdf"
    window.save(output)
    wait(lambda: output.is_file() and not window.busy)
    before = list(read_independent(path))
    after = list(read_independent(output))
    assert before[3][0] == after[3][0]
    assert "1234" in after[3][1] and "7821" not in after[3][1]
    assert "Invoice number 1234" in PdfReader(output, strict=True).pages[3].extract_text()


def test_kill_worker_recover_and_save(app, source, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    messages = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: messages.append(box.text()))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    initial = source.read_bytes()
    window = Window(True)
    window.show()
    try:
        window.open_file(source)
        wait(lambda: window.ready)
        click(window.rotate)
        wait(lambda: window.ready and window.state["dirty"])
        window.bridge.proc.kill()
        wait(lambda: window.bridge.dead)
        assert not window.busy and not window.open_button.isEnabled()
    finally:
        window.close()
    assert len(messages) == 1 and "process stopped" in messages[0]
    recovered = Window()
    try:
        recovered.show()
        recovered.open_file(source)
        wait(lambda: recovered.ready and recovered.state.get("dirty"))
        assert recovered.canvas.data["rotation"] == 90
        output = tmp_path / "recovered.pdf"
        recovered.save(output)
        wait(lambda: not recovered.busy and output.is_file())
        assert not list(tmp_path.rglob("*.dpapi"))
        assert PdfReader(output).pages[0].rotation == 90
        assert source.read_bytes() == initial
    finally:
        recovered.bridge.stop()
        recovered.hide()
        recovered.deleteLater()


def test_confirm_discard_clears_checkpoint(window, source, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Discard)
    window.open_file(source)
    wait(lambda: window.ready)
    window.edit("rotate", angle=90)
    wait(lambda: window.ready and window.state["dirty"])
    assert len(list(tmp_path.rglob("*.dpapi"))) == 1
    assert window.close()
    assert not list(tmp_path.rglob("*.dpapi"))


def test_editor_text_and_image_commands(window, source, tmp_path, monkeypatch):
    import pypdfium2 as pdfium
    from PIL import Image
    from PySide6.QtWidgets import QPushButton

    original = source.read_bytes()
    blue = tmp_path / "blue.png"
    Image.new("RGB", (135, 98), "blue").save(blue)
    from apps.image_choice import ImageChoice
    from apps.text_choice import TextChoice

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(blue), "PNG"))
    window.open_file(source)
    wait(lambda: window.ready)
    click(window.next)
    wait(lambda: window.ready)
    click(window.switch)
    canvas = window.canvas
    x, y, r, b, *_ = next(w for w in canvas.data["words"] if w[4] == "library")
    point = QPoint(round((x + r) * window.zoom / 2), round((y + b) * window.zoom / 2))
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point)
    click(window.replace)
    wait(lambda: isinstance(QApplication.activeModalWidget(), TextChoice))
    text_dialog = QApplication.activeModalWidget()
    text_dialog.field.setText("school")
    click(text_dialog.preview)
    wait(lambda: text_dialog.go.isEnabled())
    click(text_dialog.go)
    wait(lambda: window.ready and window.state["revision"] == 1)
    assert "school" in [w[4] for w in canvas.data["words"]]
    assert canvas.text() == "school"
    assert canvas.selected == [w for w in canvas.data["words"] if w[4] == "school"]
    click(next(b for b in window.findChildren(QPushButton) if b.text() == "Edit image"))
    wait(lambda: isinstance(QApplication.activeModalWidget(), ImageChoice))
    dialog = QApplication.activeModalWidget()
    assert dialog.single.isChecked()
    click(dialog.go)
    wait(lambda: window.ready and window.state["revision"] == 2)
    click(window.undo)
    wait(lambda: window.ready and window.state["revision"] == 3)
    click(window.redo)
    wait(lambda: window.ready and window.state["revision"] == 4)
    output = tmp_path / "changes.pdf"
    window.save(output)
    wait(lambda: not window.busy and output.is_file())
    with pdfium.PdfDocument(output) as check:
        assert check[1].render().to_pil().convert("RGB").getpixel((140, 320)) == (0, 0, 255)
    text = PdfReader(output, strict=True).pages[1].extract_text()
    assert "school" in text and "library" not in text
    assert original == source.read_bytes()
