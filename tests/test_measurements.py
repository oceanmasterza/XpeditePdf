import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.measurements import Measurements
from core.measurement import calibration, measure
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("zoom", [0.25, 1, 5, 128])
@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_plan(zoom, angle):
    def transform(x, y):
        for _ in range(angle // 90):
            x, y = -y, x
        return (x + 200) * zoom, (y + 100) * zoom

    scale = calibration(transform(0, 0), transform(5, 0), 50, "ft")
    points = [transform(x, y) for x, y in [(0, 0), (3, 0), (3, 4), (0, 4)]]
    assert measure(points, scale, "ft") == pytest.approx((140, 1200))
    assert measure(points[::-1], scale, "in") == pytest.approx((1680, 172800))
    assert measure(points[::2], scale, "m")[0] == pytest.approx(15.24)
    assert measure(points[:3], scale, "ft") == pytest.approx((120, 600))


@pytest.mark.parametrize(
    "points",
    [
        [(0, 0), (0, 0)],
        [(0, 0), (2, 2), (3, 3)],
        [(0, 0), (3, 3), (3, 0), (0, 4)],
        [(0, 0), (5, 0), (4, 0), (5, 5), (0, 5)],
        [(0, 0), (1, float("nan"))],
        [(x, 0) for x in range(129)],
    ],
)
def test_invalid_outline(points):
    with pytest.raises(ValueError):
        measure(points, 1, "mm")


@pytest.mark.parametrize("editor", [False, True])
def test_measure_sheet(shell, source, editor):
    original = source.read_bytes()
    (doc,) = shell.open_paths(source)
    ready(doc)
    if editor:
        doc.switch.click()
        doc.rotate.click()
        wait(lambda: doc.ready and doc.state["dirty"])
    before = (doc.bridge.worker, doc.model.epoch, doc.state["revision"], doc.index)
    menu = doc.build_documents_menu()
    action = next(a for a in menu.actions() if a.text() == "Measure drawing…")
    assert action.isEnabled()
    action.trigger()
    wait(lambda: isinstance(QApplication.activeModalWidget(), Measurements))
    dialog = QApplication.activeModalWidget()
    sheet = dialog.sheet

    def click(x, y):
        QTest.mouseClick(sheet, Qt.MouseButton.LeftButton, pos=QPoint(x, y))

    click(10, 20)
    click(110, 20)
    assert not dialog.apply.isEnabled()
    dialog.length.setValue(10)
    dialog.apply.click()
    click(10, 40)
    click(60, 40)
    assert dialog.result.text() == "Distance   5 m"
    dialog.output.setCurrentText("cm")
    assert dialog.result.text() == "Distance   500 cm"
    click(60, 90)
    click(10, 90)
    assert "Area" in dialog.result.text()
    if folder := os.environ.get("PDF_TEST_MEASURE_SCREENSHOTS"):
        QTest.qWait(50)
        assert dialog.grab().save(str(Path(folder) / f"measure-{editor}.png"))
    text = dialog.result.text()
    dialog.zoom(1.25)
    assert dialog.result.text() == text
    dialog.undo.click()
    assert "3 points" in dialog.result.text()
    dialog.clear.click()
    assert dialog.scale and not dialog.points
    click(10, 40)
    click(110, 40)
    measured = float(dialog.result.text().split()[1])
    assert measured == pytest.approx(800, rel=0.005)
    dialog.clear.click()
    click(10, 40)
    click(10, 140)
    assert float(dialog.result.text().split()[1]) == pytest.approx(800, rel=0.005)
    dialog.reset()
    assert not dialog.reference and not dialog.scale
    click(10, 20)
    click(110, 20)
    assert not dialog.apply.isEnabled() and dialog.length.value() == 0
    sheet.extent = (1, 2000)
    dialog.zoom(0)
    height = sheet.height()
    dialog.zoom(1.25)
    assert sheet.height() == pytest.approx(height * 1.25, abs=2)
    dialog.reject()
    assert before == (doc.bridge.worker, doc.model.epoch, doc.state["revision"], doc.index)
    assert source.read_bytes() == original


@pytest.mark.parametrize("rotated", [False, True])
def test_calibrate_two_regions_from_rendered_targets(shell, tmp_path, rotated):
    """Use coloured survey targets as the only source of click coordinates."""
    from PIL import Image
    from PySide6.QtGui import QImage
    from reportlab.pdfgen.canvas import Canvas

    source = tmp_path / "Two drawing scales.pdf"
    page = Canvas(str(source), pagesize=(760, 460), invariant=True)
    targets = []
    for region, (left, scale) in enumerate(((45, 25), (450, 15))):
        page.setFillColorRGB(0, 0, 0)
        page.drawString(left, 420, f"Plot {region + 1}     Reference 10 m")
        points = [(left, 360), (left + 10 * scale, 360)]
        points.extend(
            (left + x * scale, 85 + y * scale) for x, y in ((0, 0), (8, 0), (8, 6), (0, 6))
        )
        page.line(*points[0], *points[1])
        page.rect(left, 85, 8 * scale, 6 * scale)
        for i, (x, y) in enumerate(points):
            colour = (40 + i * 30, 60 + region * 130, 160)
            targets.append(colour)
            page.setFillColorRGB(*(v / 255 for v in colour))
            page.rect(x - 5, y - 5, 10, 10, fill=1, stroke=0)
    page.showPage()
    page.save()
    (doc,) = shell.open_paths(source)
    ready(doc)
    if rotated:
        doc.switch.click()
        doc.rotate.click()
        wait(lambda: doc.ready and doc.state["dirty"])
    dialog = doc.measure_drawing()
    wait(lambda: QApplication.activeModalWidget() is dialog)
    sheet = dialog.sheet
    dialog.zoom(3)
    image = sheet.image.convertToFormat(QImage.Format.Format_RGBA8888)
    pixels = Image.frombytes("RGBA", (image.width(), image.height()), bytes(image.constBits()))
    bands = pixels.split()[:3]

    def locate(colour):
        from PIL import ImageChops

        masks = [
            band.point(lambda x: 255 if abs(x - c) < 4 else 0)
            for band, c in zip(bands, colour, strict=True)
        ]
        bounds = ImageChops.darker(masks[0], ImageChops.darker(*masks[1:])).getbbox()
        assert bounds
        x, y, right, bottom = bounds
        return QPoint(
            round((x + right) * sheet.width() / (2 * image.width())),
            round((y + bottom) * sheet.height() / (2 * image.height())),
        )

    for region in range(2):
        dialog.reset()
        for i, colour in enumerate(targets[region * 6 : region * 6 + 6]):
            QTest.mouseClick(sheet, Qt.MouseButton.LeftButton, pos=locate(colour))
            if i == 1:
                dialog.length.setValue(10)
                dialog.apply.click()
            if i == 3:
                assert float(dialog.result.text().split()[1]) == pytest.approx(8, rel=0.02)
        result = dialog.result.text().split()
        assert float(result[1]) == pytest.approx(28, rel=0.02)
        assert float(result[4]) == pytest.approx(48, rel=0.03)
    dialog.reject()


def test_keyboard_measurement(shell, source):
    (doc,) = shell.open_paths(source)
    ready(doc)
    dialog = doc.measure_drawing()
    sheet = dialog.sheet
    wait(lambda: QApplication.activeModalWidget() is dialog)
    sheet.setFocus()
    wait(sheet.hasFocus)
    QTest.keyClick(sheet, Qt.Key.Key_Space)
    QTest.keyClick(sheet, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClick(sheet, Qt.Key.Key_Space)
    dialog.length.setValue(10)
    dialog.apply.click()
    QTest.keyClick(sheet, Qt.Key.Key_Space)
    QTest.keyClick(sheet, Qt.Key.Key_Left)
    QTest.keyClick(sheet, Qt.Key.Key_Space)
    assert dialog.result.text() == "Distance   1 m"
    QTest.keyClick(sheet, Qt.Key.Key_Backspace)
    assert len(dialog.points) == 1
    dialog.reject()


@pytest.mark.parametrize("paper,actual", [(1, 1), (1, 50), (1, 100), (1, 1250), (2, 1), (0.25, 12)])
def test_drawing_ratio_units(paper, actual):
    from core.measurement import drawing_scale

    scale = drawing_scale(paper, actual)
    assert measure([(0, 0), (72, 0)], scale, "in")[0] == pytest.approx(actual / paper)
    assert measure([(0, 0), (72, 0), (72, 72), (0, 72)], scale, "mm") == pytest.approx(
        (4 * 25.4 * actual / paper, (25.4 * actual / paper) ** 2)
    )


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"), 1e9])
def test_invalid_plan_ratio(bad):
    from core.measurement import drawing_scale

    for pair in ((1, bad), (bad, 1)):
        with pytest.raises(ValueError):
            drawing_scale(*pair)


@pytest.mark.parametrize("rotation,unit", [(0, 1), (90, 1), (180, 2), (270, 2)])
def test_ratio_uses_physical_page_size(shell, tmp_path, rotation, unit):
    import pymupdf as pdf

    source = tmp_path / "Plan.pdf"
    with pdf.open() as plan:
        page = plan.new_page(width=288, height=144)
        page.draw_rect(pdf.Rect(72, 36, 216, 108))
        page.set_rotation(rotation)
        plan.xref_set_key(page.xref, "UserUnit", str(unit))
        plan.save(source)
    raw = source.read_bytes()
    (doc,) = shell.open_paths(source)
    ready(doc)
    dialog = doc.measure_drawing()
    wait(lambda: QApplication.activeModalWidget() is dialog)
    dialog.method.setCurrentIndex(1)
    sheet = dialog.sheet
    assert dialog.paper.isVisible() and not dialog.units.isVisible()
    assert not dialog.apply.isEnabled()
    dialog.add((20, 20))
    assert not dialog.points
    dialog.length.setValue(50)
    dialog.apply.click()
    assert not dialog.method.isEnabled()
    dialog.output.setCurrentText("cm")
    for zoom in (1, 2):
        dialog.zoom(zoom)
        w, h = sheet.width(), sheet.height()
        for x, y in ((0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)):
            QTest.mouseClick(
                sheet, Qt.MouseButton.LeftButton, pos=QPoint(round(x * w), round(y * h))
            )
        result = dialog.result.text().split()
        assert float(result[1]) == pytest.approx(6 * 2.54 * 50 * unit, rel=0.01)
        assert float(result[4]) == pytest.approx(2 * (2.54 * 50 * unit) ** 2, rel=0.015)
        if os.environ.get("PDF_TEST_MEASURE_SCREENSHOTS") and zoom == 1:
            QTest.qWait(60)
            assert dialog.grab().save(
                str(Path(os.environ["PDF_TEST_MEASURE_SCREENSHOTS"]) / f"ratio-{rotation}.png")
            )
        dialog.clear.click()
    dialog.reset()
    assert dialog.method.isEnabled() and not dialog.apply.isEnabled()
    dialog.length.setValue(1250)
    dialog.method.setCurrentIndex(0)
    assert not dialog.length.value() and not dialog.apply.isEnabled()
    dialog.add((22, 33))
    assert not dialog.method.isEnabled()
    dialog.reject()
    assert source.read_bytes() == raw
