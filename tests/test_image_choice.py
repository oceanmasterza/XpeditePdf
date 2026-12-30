"""Scope safety, rotated placement selection and independent output verification."""

from io import BytesIO
from time import monotonic
from types import SimpleNamespace

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QWidget

from apps.image_choice import ImageChoice, show
from apps.theme import style
from apps.window import Window


def wait(check):
    deadline = monotonic() + 8
    while not check():
        assert monotonic() < deadline, "Timed out waiting for image selection"
        QTest.qWait(10)


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    application.setStyle("Fusion")
    return application


@pytest.fixture
def images():
    rect = [40, 70, 120, 170]
    return [
        dict(
            xref=33,
            width=1600,
            height=2000,
            rect=rect,
            placements=[
                dict(occurrence=0, rect=rect),
                dict(occurrence=9, rect=[210, 150, 290, 250]),
            ],
        ),
        dict(
            xref=892,
            width=115,
            height=118,
            rect=[30, 325, 150, 445],
            placements=[],
            reason="Masked image <b>cannot</b> be isolated.",
        ),
    ]


@pytest.fixture
def host(app, monkeypatch):
    window = QWidget()
    window.ready = True
    window.busy = window.dark = False
    window.index = 2
    window.path = "synthetic.pdf"
    window.state = dict(revision=3, reason="")
    window.model = SimpleNamespace(epoch=5)
    image = QImage(660, 1000, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.white)
    window.canvas = SimpleNamespace(data=dict(image=image, size=[330, 500], index=2))
    window.edits = []
    window.notices = []
    window.notify = window.notices.append
    window.edit = lambda kind, **opts: window.edits.append((kind, opts))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: ("blue.png", "PNG"))
    style(window, False)
    window.show()
    yield window
    window.close()
    window.deleteLater()
    QTest.qWait(10)


def warning(app):
    wait(lambda: isinstance(app.activeModalWidget(), QMessageBox))
    box = app.activeModalWidget()
    cancel = box.button(QMessageBox.StandardButton.Cancel)
    assert box.defaultButton() == box.escapeButton() == cancel
    assert "every use" in box.text() and "other pages" in box.informativeText()
    return box


def confirm(app):
    box = warning(app)
    next(b for b in box.buttons() if b.text() == "Replace every use").click()


@pytest.mark.parametrize("row", [0, 1])
def test_select_single_preserves_worker_identifier(host, images, row):
    dialog = show(host, images)
    wait(dialog.table.hasFocus)
    assert dialog.go.isEnabled() and dialog.single.isChecked()
    assert dialog.table.accessibleName() and dialog.preview.accessibleName()
    assert dialog.table.model().rowCount() == 3
    assert dialog.table.model().index(0, 1).data() == "1,600 × 2,000"
    assert dialog.table.model().index(1, 2).data() == "210.0, 150.0"
    assert dialog.table.model().index(1, 3).data() == "80.0 × 100.0"
    if row == 1:
        QTest.keyClick(dialog.table, Qt.Key.Key_Down)
    assert dialog.preview.current == row
    QTest.keyClick(dialog.table, Qt.Key.Key_Tab)
    assert dialog.single.hasFocus()
    QTest.keyClick(dialog.single, Qt.Key.Key_Return)
    assert host.edits == [("image", dict(path="blue.png", xref=33, occurrence=(0, 9)[row]))]


def test_explicit_all_uses_reset_by_target_change(host, images, app):
    dialog = show(host, images)
    dialog.all_uses.click()
    assert dialog.preview.every
    dialog.table.selectRow(1)
    assert not dialog.all_uses.isChecked() and dialog.single.isChecked()
    dialog.all_uses.click()
    dialog.table.selectRow(2)
    assert not dialog.all_uses.isChecked() and not dialog.go.isEnabled()
    dialog.all_uses.click()
    assert dialog.go.isEnabled()
    dialog.go.click()
    assert not host.edits
    confirm(app)
    assert host.edits == [("image", dict(xref=892, path="blue.png"))]


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Escape])
def test_unsupported_never_accepts_all_by_default(host, images, app, key):
    dialog = show(host, images[1:])
    wait(dialog.table.hasFocus)
    assert not dialog.single.isEnabled() and not dialog.single.isChecked()
    assert not dialog.all_uses.isChecked() and not dialog.go.isEnabled()
    assert "Masked" in dialog.explanation.text()
    assert dialog.explanation.textFormat() == Qt.TextFormat.PlainText
    dialog.accept()
    assert not host.edits
    QTest.keyClick(dialog.table, Qt.Key.Key_Tab)
    assert dialog.all_uses.hasFocus() and not dialog.all_uses.isChecked()
    QTest.keyClick(dialog.all_uses, Qt.Key.Key_Space)
    dialog.go.click()
    QTest.keyClick(warning(app), key)
    wait(lambda: app.activeModalWidget() is dialog)
    assert not host.edits
    dialog.reject()


@pytest.mark.parametrize("selected", [0, 2])
def test_blocked_resource_explains_both_scopes_before_file_dialog(
    host, images, selected, monkeypatch
):
    def unexpected(*_):
        pytest.fail("Blocked image prompted for a replacement file")

    monkeypatch.setattr(QFileDialog, "getOpenFileName", unexpected)
    reason = "Tagged PDF. Replacing this image could break an accessible label."
    images[0 if selected == 0 else 1]["blocked"] = reason
    dialog = show(host, images)
    dialog.table.selectRow(selected)
    assert dialog.explanation.text() == reason
    assert not any(w.isEnabled() for w in (dialog.single, dialog.all_uses, dialog.go))
    dialog.all_uses.click()
    dialog.accept()
    assert not host.edits
    dialog.table.selectRow(0 if selected == 2 else 2)
    assert dialog.all_uses.isEnabled()
    dialog.all_uses.click()
    assert dialog.go.isEnabled()
    dialog.table.selectRow(selected)
    assert not dialog.go.isEnabled() and not dialog.all_uses.isChecked()
    dialog.reject()


def test_picking_a_box_and_cancelling_file_dialog(host, images, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: ("", ""))
    dialog = show(host, images)
    dialog.resize(1024, 550)
    QTest.qWait(10)
    pos = dialog.preview.box(1).center().toPoint()
    QTest.mouseClick(dialog.preview, Qt.MouseButton.LeftButton, pos=pos)
    assert dialog.table.currentIndex().row() == dialog.preview.current == 1
    dialog.go.click()
    assert not host.edits and dialog.isVisible()
    dialog.table.clearSelection()
    assert not dialog.go.isEnabled()
    dialog.reject()


@pytest.mark.parametrize("change", ["page", "document"])
def test_worker_callback_for_previous_page_cannot_open_picker(host, images, change):
    pending = []
    host.job = lambda action, done, title, index: pending.append((action, done, index))
    Window.image_dialog(host)
    action, done, index = pending.pop()
    assert (action, index) == ("images", 2)
    if change == "page":
        host.index += 1
    else:
        host.model.epoch += 1
    done(dict(images=images))
    assert "changed" in host.notices[-1] and not host.findChildren(ImageChoice)


@pytest.mark.parametrize("change", ["reopened", "worker"])
def test_invalidated_crop_target(host, images, change):
    dialog = show(host, images)
    if change == "worker":
        host.bridge = SimpleNamespace(dead=True)
    else:
        host.model.epoch += 1
    dialog.crop.click()
    assert "changed" in host.notices[-1] and not host.edits


def test_document_changed_while_confirming_global_edit(host, images, app):
    dialog = show(host, images)
    dialog.all_uses.click()
    dialog.go.click()
    warning(app)
    host.state["revision"] += 1
    confirm(app)
    assert not host.edits and "changed" in host.notices[-1]


@pytest.mark.parametrize("bad", [None, False, -1, "3", 0.1])
def test_invalid_occurrence_does_not_fall_back_to_all(host, images, bad):
    images[0]["placements"][0]["occurrence"] = bad
    assert show(host, images) is None
    assert not host.edits and "verify" in host.notices[-1]


def shared(path):
    """Two uses in a rotated view and one on another page of the same PDF."""
    stream = BytesIO()
    Image.new("RGB", (120, 80), "green").save(stream, format="PNG")
    with pdf.open() as document:
        first = document.new_page(width=420, height=600)
        first.insert_text((36, 40), "Maintenance guide", fontsize=16)
        bounds = pdf.Rect(36, 70, 156, 150)
        xref = first.insert_image(bounds, stream=stream.getvalue())
        first.insert_image(pdf.Rect(240, 70, 360, 150), xref=xref)
        first.set_rotation(90)
        document.new_page(width=420, height=600).insert_image(bounds, xref=xref)
        document.save(path)
    return path


def colors(path):
    with pdfium.PdfDocument(path) as doc:
        for i, points in enumerate(([(490, 96), (490, 300)], [(96, 110)])):
            page = doc[i]
            bitmap = page.render()
            try:
                image = bitmap.to_pil().convert("RGB")
                yield from (image.getpixel(point) for point in points)
            finally:
                bitmap.close()
                page.close()


@pytest.mark.parametrize("every", [False, True])
@pytest.mark.parametrize("extension", ["png", "webp"])
def test_editor_rotated_choice_and_independent_pdfium_reopen(
    tmp_path, monkeypatch, app, every, extension
):
    source = shared(tmp_path / "shared.pdf")
    before = source.read_bytes()
    dest = tmp_path / "result.pdf"
    replacement = tmp_path / f"blue.{extension}"
    Image.new("RGB", (60, 40), "blue").save(replacement, lossless=True)
    alerts = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: alerts.append(box.text()))

    def select(_parent, _title, _suggestion, formats):
        assert f"*.{extension}" in formats
        return str(replacement), extension.upper()

    monkeypatch.setattr(QFileDialog, "getOpenFileName", select)
    window = Window(editor=True)
    window.show()
    try:
        window.open_file(source)
        wait(lambda: window.ready)
        if every:
            window.theme.click()
        window.image_dialog()
        wait(lambda: isinstance(app.activeModalWidget(), ImageChoice))
        dialog = app.activeModalWidget()
        assert dialog.table.model().rowCount() == 2
        # Use the expected physical position independently of placement parsing.
        paper = dialog.preview.paper()
        point = QPoint(
            round(paper.left() + 490 * paper.width() / 600),
            round(paper.top() + 300 * paper.height() / 420),
        )
        QTest.mouseClick(dialog.preview, Qt.MouseButton.LeftButton, pos=point)
        assert dialog.preview.current == 1 and dialog.single.isChecked()
        if every:
            dialog.all_uses.click()
        dialog.go.click()
        if every:
            assert window.state["revision"] == 0
            confirm(app)
        wait(lambda: window.ready and window.state["revision"] == 1)
        window.undo.click()
        wait(lambda: window.ready and window.state["revision"] == 2)
        window.redo.click()
        wait(lambda: window.ready and window.state["revision"] == 3)
        window.save(dest)
        wait(lambda: not window.busy and dest.exists())
    finally:
        if app.activeModalWidget():
            app.activeModalWidget().reject()
        window.bridge.stop(discard=True)
        window.hide()
        window.deleteLater()
    blue, green = (0, 0, 255), (0, 128, 0)
    assert not alerts and source.read_bytes() == before
    assert list(colors(source)) == [green, green, green]
    assert list(colors(dest)) == ([blue, blue, blue] if every else [green, blue, green])


def test_crop_only_on_single_valid_placement(host, images, app):
    from apps.crop_choice import CropChoice

    images[1]["blocked"] = "Must preserve this image."
    d = show(host, images)
    assert d.crop.isEnabled()
    d.all_uses.click()
    assert not d.crop.isEnabled()
    d.open_crop()
    assert d.isVisible() and not host.edits
    d.table.selectRow(2)
    assert not d.go.isEnabled() and not d.crop.isEnabled()
    d.table.selectRow(1)
    assert d.crop.isEnabled()
    d.crop.click()
    wait(lambda: isinstance(app.activeModalWidget(), CropChoice))
    child = app.activeModalWidget()
    child.fields[1].setText("10")
    child.go.click()
    assert host.edits == [("crop_image", dict(xref=33, occurrence=9, trim=[0, 100, 0, 0]))]


def test_editor_crop_save_undo_redo_and_reopen(tmp_path, monkeypatch, app):
    from PySide6.QtWidgets import QPushButton

    from apps.crop_choice import CropChoice
    from tests.test_crop import TRIM, fixture, verify

    src, dest = tmp_path / "input.pdf", tmp_path / "cropped.pdf"
    fixture(src, 90)
    original = src.read_bytes()
    alerts = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: alerts.append(box.text()))
    window = Window(editor=True)
    window.show()
    try:
        window.open_file(src)
        wait(lambda: window.ready)
        action = next(b for b in window.findChildren(QPushButton) if b.text() == "Edit image")
        for cancel in (True, False):
            action.click()
            wait(lambda: isinstance(app.activeModalWidget(), ImageChoice))
            chooser = app.activeModalWidget()
            chooser.table.selectRow(1)
            assert chooser.crop.isEnabled()
            chooser.crop.click()
            wait(lambda: isinstance(app.activeModalWidget(), CropChoice))
            d = app.activeModalWidget()
            assert d.row.occurrence == 1
            d.set_trim(TRIM)
            if cancel:
                QTest.keyClick(d, Qt.Key.Key_Escape)
                wait(lambda: app.activeModalWidget() is None)
                assert window.state["revision"] == 0 and not window.state["dirty"]
            else:
                d.go.click()
        wait(lambda: window.ready and window.state["revision"] == 1)
        window.undo.click()
        wait(lambda: window.ready and window.state["revision"] == 2)
        window.redo.click()
        wait(lambda: window.ready and window.state["revision"] == 3)
        window.save(dest)
        wait(lambda: not window.busy and dest.exists())
    finally:
        if app.activeModalWidget():
            app.activeModalWidget().reject()
        window.bridge.stop(discard=True)
        window.hide()
        window.deleteLater()
    assert not alerts and src.read_bytes() == original
    verify(src, dest, 90)
