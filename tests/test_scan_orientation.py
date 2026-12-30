"""Check review, dismiss, stale results and the entire Editor rotation path."""

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QTransform
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu

from apps.scan_orientation import Preview, Review
from tests.ocr.targets import SAMPLES
from tests.ocr.test_orientation import _pixels, _scan
from tests.test_desktop import click, wait
from tests.test_workspace import ready, shell

__all__ = ["shell"]


@pytest.fixture
def scan(shell, tmp_path, monkeypatch):
    path = tmp_path / "Quarter turn.pdf"
    with pdf.open(stream=_scan(SAMPLES["eng"]), filetype="pdf") as doc:
        doc[0].set_rotation(90)
        doc.new_page()
        doc.save(path)
    win = shell.current()
    win.open_file(path)
    ready(win)
    click(win.switch)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: ("English", True))
    return win, path


def review():
    wait(lambda: isinstance(QApplication.activeModalWidget(), Review))
    return QApplication.activeModalWidget()


def test_suggest_review_undo_and_save(scan, tmp_path, monkeypatch):
    win, path = scan
    source = path.read_bytes()

    class Menu(QMenu):
        def exec(self, *args):
            next(a for a in self.actions() if a.text() == "Check scan orientation…").trigger()

    monkeypatch.setattr("apps.window.QMenu", Menu)
    win.pages()
    dialog = review()
    assert dialog.angle == 270 and not win.state["dirty"]
    assert dialog.close_button.isDefault() and not dialog.apply.isDefault()
    before, after = dialog.findChildren(Preview)
    assert after.image == before.image.transformed(QTransform().rotate(270))
    QTest.keyClick(dialog, Qt.Key.Key_Return)
    wait(lambda: QApplication.activeModalWidget() is None)
    assert not win.state["dirty"] and win.canvas.data["rotation"] == 90
    win.scan_orientation()
    click(review().apply)
    wait(lambda: win.ready and win.canvas.data["rotation"] == 0)
    assert win.state["dirty"]
    win.scan_orientation()
    upright = review()
    assert upright.apply is None
    click(upright.close_button)
    click(win.undo)
    wait(lambda: win.ready and win.canvas.data["rotation"] == 90)
    click(win.redo)
    wait(lambda: win.ready and win.canvas.data["rotation"] == 0)
    copy = tmp_path / "Upright.pdf"
    win.save(copy)
    wait(lambda: copy.exists() and not win.busy)
    assert not win.state["dirty"] and path.read_bytes() == source
    proof = PdfReader(copy, strict=True)
    assert len(proof.pages) == 2 and proof.pages[0].rotation == 0
    assert not proof.pages[0].extract_text()
    assert _pixels(copy.read_bytes(), 0) == _pixels(source, 270)


@pytest.mark.parametrize("timing", ["immediate", "active", "queued"])
def test_cancel_language_and_interrupt_then_check_blank(scan, monkeypatch, timing):
    win, _ = scan
    with monkeypatch.context() as patcher:
        patcher.setattr(QInputDialog, "getItem", lambda *args: ("", False))
        win.scan_orientation()
        assert not win.busy and win.orientation_request is None
    if timing != "immediate":
        win.navigation.pause()
        wait(lambda: win.bridge.current is None)
    if timing == "queued":
        # Force display work ahead of orientation without pumping events.
        win.bridge.submit("prefetch", lambda data: None, index=1, zoom=1.0)
    win.scan_orientation()
    assert win.busy
    if timing == "queued":
        win.cancel.click()
        assert win.bridge.cancel_pending
    else:
        if timing == "active":
            assert win.bridge.active == "orientation"
        click(win.cancel)
    wait(lambda: not win.busy)
    assert win.orientation_request is None and not win.state["dirty"]
    assert QApplication.activeModalWidget() is None
    assert not win.bridge.dead, win.note.toolTip()
    assert not win.bridge.cancel_pending
    assert win.index == 0 and win.state["count"] == 2
    assert win.tools.isEnabled(), win.note.toolTip()
    assert win.next.isEnabled(), win.note.toolTip()
    assert "cancelled" in win.note.toolTip().lower()
    click(win.next)
    wait(lambda: win.ready and win.index == 1)
    win.scan_orientation()
    blank = review()
    assert blank.apply is None and len(blank.findChildren(Preview)) == 1
    click(blank.close_button)
    assert not win.state["dirty"]


def test_cancel_after_final_raster_arrives(scan, monkeypatch):
    win, _ = scan
    pending = []
    monkeypatch.setattr(win.bridge, "submit", lambda action, done, **kw: pending.append(done))
    monkeypatch.setattr(win.bridge, "interrupt", lambda: None)
    win.scan_orientation()
    assert win.busy and win.orientation_request is not None
    click(win.cancel)
    pending.pop()({})
    assert not win.busy and win.orientation_request is None
    assert not win.state["dirty"] and "cancelled" in win.note.toolTip()
    assert QApplication.activeModalWidget() is None
    assert win.next.isEnabled() and win.next.isVisible()


def test_stale_results_cannot_rotate_a_different_page(scan, monkeypatch):
    win, path = scan
    pending = []
    result = dict(image=QImage(10, 10, QImage.Format.Format_RGB888), clockwise=90, state="review")
    result["image"].fill(Qt.GlobalColor.white)
    monkeypatch.setattr(win, "job", lambda action, done, *a, **k: pending.append(done))
    for obj, name, value in (
        (win, "index", 1),
        (win, "path", path.with_name("Other.pdf")),
        (win.model, "epoch", win.model.epoch + 1),
        (win, "editor", False),
        (win, "state", dict(win.state, revision=win.state["revision"] + 1)),
    ):
        win.scan_orientation()
        with monkeypatch.context() as patcher:
            patcher.setattr(obj, name, value)
            pending.pop()(result)
            assert QApplication.activeModalWidget() is None
    win.scan_orientation()
    win.scan_orientation()
    pending.pop(0)(result)
    assert QApplication.activeModalWidget() is None
    pending.pop()(result)
    dialog = review()
    with monkeypatch.context() as patcher:
        patcher.setattr(win, "index", 1)
        click(dialog.apply)
    assert not pending and not win.state["dirty"] and "changed" in win.note.text()
