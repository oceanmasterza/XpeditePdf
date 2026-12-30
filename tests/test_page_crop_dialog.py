"""Use the real crop worksheet on synthetic documents, including a full save."""

import os
from contextlib import closing
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from apps.page_crop import CropDialog
from apps.window import Window
from tests.frozen_slides import fixture
from tests.test_desktop import click, wait
from tests.test_ink_notice import _page
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app

LEFT = Qt.MouseButton.LeftButton


def capture(widget, name):
    if directory := os.environ.get("PAGE_CROP_CAPTURE"):
        assert widget.grab().save(str(Path(directory) / (name + ".png")))


@pytest.fixture
def crop(reader, app):
    shell, doc, reply = reader
    shell.show()
    reply(doc, 0)(_page(0))
    doc.crop_page()
    assert not doc.findChildren(CropDialog)  # Reader
    click(doc.switch)
    assert doc.editor
    shell.resize(900, 550)
    app.processEvents()
    yield shell, doc
    for dialog in doc.findChildren(CropDialog):
        if dialog.isVisible():
            dialog.reject()
    app.processEvents()


def start(doc):
    doc.crop_page()
    wait(lambda: isinstance(QApplication.activeModalWidget(), CropDialog))
    dialog = QApplication.activeModalWidget()
    wait(lambda: dialog.view.isVisible())
    return dialog


@pytest.mark.parametrize("dark", [False, True])
def test_controls_precision_and_cancel(crop, monkeypatch, dark):
    shell, doc = crop
    monkeypatch.setattr(doc, "edit", pytest.fail)
    if dark:
        doc.toggle_theme()
    dialog = start(doc)
    QTest.qWait(15)
    assert dialog.windowTitle() == "Crop page"
    assert not dialog.apply.isEnabled() and dialog.view.retained() == dialog.view.sheet()
    assert dialog.width() <= shell.width() and dialog.height() <= shell.height()
    for field, label in zip(dialog.fields, ("Left", "Top", "Right", "Bottom"), strict=True):
        assert (
            QAccessible.queryAccessibleInterface(field).text(QAccessible.Text.Name)
            == label + " margin"
        )
        assert field.tenths() == 0 and field.isVisible() and field.isEnabled()
    click(dialog.preset)
    assert dialog.apply.isEnabled() and dialog.view.margins == [50] * 4
    assert dialog.view.retained().width() == pytest.approx(0.9 * dialog.view.sheet().width())
    dialog.fields[0].setText("10.3")
    assert dialog.view.margins == [103, 50, 50, 50]
    dialog.fields[2].setText("89.6")
    assert not dialog.apply.isEnabled() and "12 pt" in dialog.dimensions.text()
    dialog.fields[2].setText("95.0")
    assert not dialog.apply.isEnabled()
    click(dialog.reset)
    assert not dialog.apply.isEnabled() and all(f.tenths() == 0 for f in dialog.fields)
    click(dialog.cancel)
    assert not doc.state["dirty"]


@pytest.mark.parametrize(
    "x,y,change",
    [
        (0, 0, [100, 100, 0, 0]),
        (1, 1, [0, 0, 100, 100]),
        (1, 0.5, [0, 0, 100, 0]),
        (0.5, 0, [0, 100, 0, 0]),
    ],
)
def test_drag_uses_displacement_and_current_margins(crop, monkeypatch, x, y, change):
    _, doc = crop
    edits = []
    monkeypatch.setattr(doc, "edit", lambda kind, **kw: edits.append((kind, kw)))
    dialog = start(doc)
    click(dialog.preset)
    view = dialog.view
    keep = view.retained()
    pos = (keep.topLeft() + QPointF(x * keep.width(), y * keep.height())).toPoint()
    sheet = view.sheet()
    delta = QPointF((1 - 2 * x) * sheet.width() / 10, (1 - 2 * y) * sheet.height() / 10)
    QTest.mousePress(view, LEFT, pos=pos)
    QTest.mouseMove(view, pos + delta.toPoint())
    QTest.mouseRelease(view, LEFT, pos=pos + delta.toPoint())
    assert view.margins == pytest.approx([50 + n for n in change], abs=4)
    assert view.margins == [f.tenths() for f in dialog.fields]
    click(dialog.apply)
    assert edits == [("crop_page", {"margins": view.margins})]


@pytest.mark.parametrize(
    "reason", ["index", "epoch", "revision", "read_only", "inactive", "editor"]
)
def test_stale_dialog_does_not_apply_to_new_view(crop, monkeypatch, reason):
    shell, doc = crop
    seen = []
    monkeypatch.setattr(doc, "edit", lambda *_a, **_kw: seen.append(True))
    dialog = start(doc)
    click(dialog.preset)
    if reason == "index":
        doc.index = 1
    elif reason == "epoch":
        doc.model.epoch += 1
    elif reason == "revision":
        doc.state["revision"] += 1
    elif reason == "read_only":
        doc.state["reason"] = "Now read only."
    elif reason == "inactive":
        shell.open_paths(["Other tab.pdf"])
    else:
        doc.editor = False
    dialog.accept()
    assert not seen


@pytest.mark.parametrize("block", ["reviewable", "shared_layer"])
def test_session_ocr_is_explained_before_picking_margins(crop, monkeypatch, block):
    _, doc = crop
    errors = []
    monkeypatch.setattr(doc, "show_error", errors.append)
    doc.canvas.data[block] = True
    doc.crop_page()
    assert len(errors) == 1 and "Crop before running OCR" in errors[0]
    assert not doc.findChildren(CropDialog)


@pytest.mark.parametrize("value", ["100.0", "99.91", "-1", "1e5", "1.85", "1,000", "3.", ""])
def test_invalid_entry_remains_visible_until_corrected(crop, monkeypatch, value):
    _, doc = crop
    changes = []
    monkeypatch.setattr(doc, "edit", lambda kind, **args: changes.append((kind, args)))
    dialog = start(doc)
    dialog.fill([50] * 4)
    field = dialog.fields[0]
    field.setFocus()
    field.selectAll()
    QTest.keyClick(field, Qt.Key.Key_Backspace)
    QTest.keyClicks(field, value)
    QTest.keyClick(field, Qt.Key.Key_Return)
    assert not changes and not dialog.apply.isEnabled() and dialog.isVisible()
    QTest.keyClick(field, Qt.Key.Key_Tab)
    assert field.text() == value and "Left margin" in dialog.dimensions.text()
    field.setText("5,3")
    assert dialog.apply.isEnabled()
    QTest.keyClick(field, Qt.Key.Key_Up)
    QTest.keyClick(field, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert field.text() == "4.4" and field.tenths() == 44
    QTest.keyClick(field, Qt.Key.Key_Return)
    assert changes == [("crop_page", {"margins": [44, 50, 50, 50]})]


def test_short_screen(crop):
    _, doc = crop
    dialog = start(doc)
    dialog.resize(690, 399)
    QTest.qWait(15)
    assert dialog.height() == 399
    for above, below in zip(dialog.fields, dialog.fields[1:]):
        assert above.geometry().bottom() + 2 < below.geometry().top()
        assert above.height() >= above.fontMetrics().height() + 6
    assert dialog.fields[-1].geometry().bottom() < dialog.preset.geometry().top()
    capture(dialog, "compact")


def open_from_menu(win):
    result = []

    def choose():
        popup = QApplication.activePopupWidget()
        if isinstance(popup, QMenu):
            for action in popup.actions():
                if action.text() == "Crop page…":
                    result.append(True)
                    popup.close()
                    action.trigger()
                    return
            popup.close()

    QTimer.singleShot(60, choose)
    win.pages()
    assert result
    wait(lambda: isinstance(QApplication.activeModalWidget(), CropDialog))
    return QApplication.activeModalWidget()


@pytest.mark.parametrize("dark", [True, False])
def test_real_worker_pages_menu_rotation_undo_save_and_independent_reopen(
    app, tmp_path, monkeypatch, dark
):
    source, output = tmp_path / "Slides.pdf", tmp_path / "New crop.pdf"
    raw = fixture()
    source.write_bytes(raw)
    win = Window(True)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)
    win.resize(900, 550)

    def ready(revision):
        wait(lambda: errors or win.ready and not win.busy and win.state["revision"] == revision)
        assert not errors

    try:
        win.show()
        if dark:
            win.toggle_theme()
        win.open_file(source)
        ready(0)
        click(win.rotate)
        ready(1)
        before = win.canvas.data
        assert before["rotation"] == 90 and before["size"] == [576, 432]
        dialog = open_from_menu(win)
        click(dialog.preset)
        assert dialog.apply.isEnabled()
        dialog.fill([125, 0, 250, 125])
        assert "360.0" in dialog.dimensions.text() and "378.0" in dialog.dimensions.text()
        QTest.qWait(20)
        capture(dialog, "crop-dark" if dark else "crop-light")
        click(dialog.apply)
        ready(2)
        assert win.canvas.data["size"] == [360, 378]
        assert not win.canvas.selected
        click(win.undo)
        ready(3)
        assert win.canvas.data["size"] == [576, 432]
        click(win.redo)
        ready(4)
        assert win.canvas.data["size"] == [360, 378]
        win.save(output)
        wait(lambda: errors or output.exists() and not win.busy and not win.state["dirty"])
        assert not errors
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        QTest.qWait(10)
    assert source.read_bytes() == raw and not list(tmp_path.rglob("*.dpapi"))
    with closing(PdfReader(output, strict=True)) as saved:
        assert len(saved.pages) == 3 and saved.pages[0].rotation == 90
        assert tuple(saved.pages[0].mediabox) == (0, 0, 432, 576)
        assert tuple(saved.pages[0].cropbox) == (0, 72, 378, 432)
    with (
        closing(pdfium.PdfDocument(source)) as original,
        closing(pdfium.PdfDocument(output)) as result,
    ):
        with closing(original[0]) as a, closing(a.render(scale=2, rotation=90)) as bmp:
            expected = bmp.to_pil().crop((144, 0, 864, 756))
        with closing(result[0]) as b, closing(b.render(scale=2)) as bmp:
            assert (
                bmp.to_pil().size == expected.size and bmp.to_pil().tobytes() == expected.tobytes()
            )
