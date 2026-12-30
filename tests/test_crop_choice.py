"""Image crop controls and independent page-rotation spot checks."""

import os
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pymupdf as pdf
import pytest
from PySide6.QtCore import QEvent, QPoint, QRectF, Qt
from PySide6.QtGui import QAccessible, QFontDatabase, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from apps.crop_choice import CropChoice, show, snapshot
from apps.image_choice import Placement, placements
from apps.theme import style
from core import editing
from core.engine import Session


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    if (
        app.platformName() == "offscreen"
        and os.name == "nt"
        and "Segoe UI" not in QFontDatabase.families()
    ):
        for font in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
            assert (
                QFontDatabase.addApplicationFont(
                    str(Path(os.environ["SystemRoot"]) / "Fonts" / font)
                )
                >= 0
            )
    return app


@pytest.fixture
def host(app):
    window = QWidget()
    window.ready = True
    window.busy = window.dark = False
    window.path = "generated.pdf"
    window.index = 2
    window.model = SimpleNamespace(epoch=5)
    window.bridge = SimpleNamespace(dead=False)
    window.state = dict(revision=2, reason="")
    raster = QImage(920, 690, QImage.Format.Format_RGB32)
    raster.fill(Qt.GlobalColor.white)
    window.canvas = SimpleNamespace(data=dict(index=2, image=raster, size=[460, 345], rotation=0))
    window.edits = []
    window.notices = []
    window.edit = lambda action, **kw: window.edits.append((action, kw))
    window.notify = window.notices.append
    style(window, False)
    yield window
    window.close()
    window.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def row():
    return Placement(27, 6, QRectF(10, 40, 400, 200), "800 × 400", "")


def choose(host, row):
    dialog = show(host, row)
    assert isinstance(dialog, CropChoice)
    QApplication.processEvents()
    return dialog


def test_keyboard_exact_and_stays_single(host, row):
    d = choose(host, row)
    assert not d.go.isEnabled()
    for field, label in zip(d.fields, ("Left", "Top", "Right", "Bottom")):
        name = QAccessible.queryAccessibleInterface(field).text(QAccessible.Text.Name)
        assert name == label + " trim (%)"
    first, second, third, last = d.fields
    assert first.hasFocus()
    QTest.keyClicks(first, "5.6")
    QTest.keyClick(first, Qt.Key.Key_Tab)
    assert second.hasFocus()
    QTest.keyClicks(second, "2,7")
    QTest.keyClick(second, Qt.Key.Key_Up)
    QTest.keyClick(second, Qt.Key.Key_PageUp)
    QTest.keyClick(d, Qt.Key.Key_R, Qt.KeyboardModifier.AltModifier)
    assert third.hasFocus()
    QTest.keyClicks(third, "17")
    QTest.keyClick(third, Qt.Key.Key_Tab)
    QTest.keyClicks(last, "14")
    QTest.keyClick(last, Qt.Key.Key_Down)
    assert d.preview.trim == [56, 38, 170, 139]
    assert "77.4%" in d.status.text() and "82.3%" in d.status.text()
    QTest.keyClick(last, Qt.Key.Key_Return)
    assert host.edits == [("crop_image", dict(xref=27, occurrence=6, trim=[56, 38, 170, 139]))]


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("raw", ["", "10.01", "a", "-1", "100", "99.99", "1e1"])
def test_error_and_warning_remain_visible(host, row, dark, raw):
    host.dark = dark
    style(host, dark)
    d = choose(host, row)
    d.resize(352, 420)
    d.fields[0].setText(raw)
    QApplication.processEvents()
    assert "recoverable" in d.warning.text() and "redact" in d.warning.text()
    assert not d.go.isEnabled() and d.preview.trim is None
    assert d.warning.height() >= d.warning.heightForWidth(d.warning.width())
    assert d.status.height() >= d.status.heightForWidth(d.status.width())
    QTest.keyClick(d.fields[0], Qt.Key.Key_Return)
    d.accept()
    assert not host.edits and d.isVisible() and d.fields[0].text() == raw
    d.reset.click()
    assert d.preview.trim == [0] * 4 and not d.go.isEnabled()
    d.set_trim([1, 0, 0, 0])
    QTest.keyClick(d, Qt.Key.Key_Escape)
    assert not host.edits


@pytest.mark.parametrize("dim", [0, 1])
def test_nonempty_only(host, row, dim):
    d = choose(host, row)
    d.fields[dim].setText("99.9")
    assert d.go.isEnabled() and d.preview.kept().isValid()
    d.fields[dim + 2].setText("0.1")
    assert "less than 100%" in d.status.text() and not d.go.isEnabled()
    d.accept()
    assert not host.edits
    d.fields[dim + 2].setText("0")
    d.accept()
    assert host.edits[0][1]["trim"][dim] == 999


def test_drag_corner_and_shading(host, row):
    d = choose(host, row)
    p = d.preview
    box = p.box()
    start = box.topLeft().toPoint()
    stop = start + QPoint(round(box.width() * 0.2), round(box.height() * 0.3))
    QTest.mousePress(p, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(p, stop)
    QTest.mouseRelease(p, Qt.MouseButton.LeftButton, pos=stop)
    left, top, right, bottom = d.amounts()
    assert 197 <= left <= 203 and 296 <= top <= 304 and not right and not bottom
    assert d.status.text() and d.preview.trim == d.amounts()
    capture = p.grab().toImage()
    ratio = capture.devicePixelRatio()
    inside = (p.kept().center() * ratio).toPoint()
    outside = ((box.topLeft() + QPoint(8, 8)) * ratio).toPoint()
    assert capture.pixelColor(inside).red() > 230 and capture.pixelColor(outside).red() < 160
    d.reject()


@pytest.mark.parametrize(
    "changed", ["index", "path", "revision", "epoch", "busy", "dead", "readonly", "canvas"]
)
def test_stale_placement_never_applies(host, row, changed):
    d = choose(host, row)
    d.set_trim([0, 0, 80, 0])
    if changed == "index":
        host.index += 1
    if changed == "path":
        host.path = "changed.pdf"
    if changed == "revision":
        host.state["revision"] += 1
    if changed == "epoch":
        host.model.epoch += 1
    if changed == "busy":
        host.busy = True
    if changed == "dead":
        host.bridge.dead = True
    if changed == "readonly":
        host.state["reason"] = "Protected"
    if changed == "canvas":
        host.canvas.data = None
    d.accept()
    assert not host.edits and host.notices and not d.isVisible()


def test_reject_unsupported_without_invoking_worker(host, row):
    for change in (
        dict(blocked="Restricted"),
        dict(occurrence=None),
        dict(bounds=QRectF(-1, 0, 60, 60)),
        dict(bounds=QRectF(0, 0, 460.2, 45)),
        dict(bounds=QRectF(0, 0, 0.1, 20)),
        dict(bounds=QRectF(0, float("inf"), 20, 40)),
    ):
        assert show(host, replace(row, **change)) is None
    assert len(host.notices) == 6 and not host.edits


def test_bounded_snapshot_is_independent(host):
    image = QImage(2048, 1280, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.red)
    snap = snapshot(dict(image=image, size=[1024, 640]), QRectF(0, 0, 1024, 640))
    image.fill(Qt.GlobalColor.blue)
    assert snap.width() == 1024 and snap.height() == 640
    assert snap.pixelColor(122, 250).red() == 255


@pytest.mark.parametrize("angle,colors", [(0, "rgby"), (90, "bryg"), (180, "ybgr"), (270, "gyrb")])
@pytest.mark.parametrize("unit", [1, 2])
def test_real_rotated_page_shows_displayed_edges(host, tmp_path, angle, colors, unit):
    path = tmp_path / "rotate.pdf"
    rgb = {"r": (255, 0, 0), "g": (0, 255, 0), "b": (0, 0, 255), "y": (255, 255, 0)}
    source = (
        b"".join(bytes(rgb[k]) * 18 for k in "rg") * 12
        + b"".join(bytes(rgb[k]) * 18 for k in "by") * 12
    )
    with pdf.open() as doc:
        page = doc.new_page(width=360, height=240)
        pix = pdf.Pixmap(pdf.csRGB, 36, 24, source, 0)
        page.insert_image((48, 34, 228, 154), pixmap=pix)
        page.set_cropbox((12, 16, 331, 215))
        doc.xref_set_key(page.xref, "UserUnit", str(unit))
        page.set_rotation(angle)
        doc.save(path)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        data, raster = session.render(0, 1.35, native=True)
        data["image"] = QImage(
            raster.samples, raster.width, raster.height, raster.stride, QImage.Format.Format_RGB888
        ).copy()
        [row] = placements(editing.images(session.doc[0]), data["size"])
    host.canvas.data = data
    host.index = 0
    d = choose(host, row)
    snap = d.preview.image
    for color, (x, y) in zip(colors, ((1, 1), (3, 1), (1, 3), (3, 3))):
        actual = snap.pixelColor(x * snap.width() // 4, y * snap.height() // 4).getRgb()[:3]
        assert actual == rgb[color]
    d.set_trim([111, 222, 333, 444])
    d.accept()
    assert host.edits == [
        ("crop_image", dict(xref=row.xref, occurrence=0, trim=[111, 222, 333, 444]))
    ]
    assert path.read_bytes() == original
