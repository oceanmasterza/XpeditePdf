"""End-to-end static dimension review, Ink geometry and independent rendering."""

import os
from contextlib import closing
from pathlib import Path
from threading import Event

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core.dimension import dimension
from core.engine import Session
from core.measurement import METRES, drawing_scale
from tests.test_desktop import wait
from tests.test_freehand import check_pixels, make, raw, render
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("unit", METRES)
@pytest.mark.parametrize(
    "points",
    [[(30, 40), (130, 40)], [(130, 40), (30, 40)], [(80, 45), (80, 195)], [(40, 90), (110, 130)]],
)
def test_direction_and_units(points, unit):
    scale = drawing_scale(1, 50)
    args = dimension(points, scale, unit, (180, 240))
    assert args == dimension(points[::-1], scale, unit, (180, 240))
    assert "1:50 " in args["comment"] and f" {unit}\n" in args["comment"]
    for result, expected in zip(args["strokes"][0], sorted(points), strict=True):
        assert result == pytest.approx(expected)
    assert len(args["strokes"]) > 4


def test_edge_flip():
    points = [(20, 8), (120, 8)]
    with pytest.raises(ValueError, match="edge"):
        dimension(points, 0.1, "m", (160, 120))
    assert dimension(points, 0.1, "m", (160, 120), True)["comment"].startswith("Distance 10 m")
    with pytest.raises(ValueError, match="longer"):
        dimension([(20, 30), (22, 30)], 0.1, "m", (160, 120))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("unit", [1, 2])
def test_saved_dimension(tmp_path, rotation, unit):
    source = make(tmp_path, rotation, unit)
    before = source.read_bytes()
    target = tmp_path / "Marked.pdf"
    extent = (160 * unit, 240 * unit) if rotation % 180 else (240 * unit, 160 * unit)
    opts = dimension([(20, 60), (120, 60)], 0.1, "m", extent)
    with closing(Session(source)) as session:
        session.edit("freehand", 0, Event(), None, **opts)
        session.save(target, Event())
    assert source.read_bytes() == before
    with closing(PdfReader(target, strict=True)) as reader:
        (ref,) = reader.pages[0]["/Annots"]
        ink = ref.get_object()
        assert ink["/Subtype"] == "/Ink" and ink["/F"] == 4
        assert ink["/Contents"] == opts["comment"]
        for line, stroke in zip(ink["/InkList"], opts["strokes"], strict=True):
            assert list(line) == pytest.approx(
                [v for x, y in stroke for v in raw(x, y, rotation, unit)], abs=0.001
            )
    plain = render(source, extent)
    assert render(target, extent, annots=False).tobytes() == plain.tobytes()
    marked = render(target, extent)
    check_pixels(plain, marked, opts["strokes"], 1, opts["colour"])
    with closing(pdfium.PdfDocument(target)) as document, closing(document[0]) as page:
        with closing(
            page.render(scale=4 * unit, optimize_mode="print", draw_annots=True)
        ) as bitmap:
            printed = bitmap.to_pil().convert("RGB")
            check_pixels(plain, printed, opts["strokes"], 1, opts["colour"])
    if folder := os.getenv("PDF_TEST_MEASURE_SCREENSHOTS"):
        marked.save(Path(folder) / f"ink-{rotation}-{unit}.png")


@pytest.mark.parametrize("editor", [False, True])
def test_review_dimension_and_save(shell, tmp_path, editor):
    source = make(tmp_path, 90, 2)
    target = tmp_path / "Copy.pdf"
    original = source.read_bytes()
    (doc,) = shell.open_paths(source)
    ready(doc)
    if editor:
        doc.switch.click()
    dialog = doc.measure_drawing()
    wait(lambda: QApplication.activeModalWidget() is dialog)
    dialog.method.setCurrentIndex(1)
    dialog.length.setValue(50)
    dialog.apply.click()
    dialog.add((60, 140))
    dialog.add((260, 140))
    assert not dialog.go.isEnabled()
    dialog.preview.click()
    assert dialog.go.isEnabled()
    label = dialog.artwork["comment"]
    assert "1:50 " in label
    if folder := os.getenv("PDF_TEST_MEASURE_SCREENSHOTS"):
        QTest.qWait(80)
        assert dialog.grab().save(str(Path(folder) / f"dimension-{editor}.png"))
    dialog.go.click()
    wait(lambda: doc.ready and not doc.busy and doc.state["dirty"])
    doc.undo.click()
    wait(lambda: doc.ready and not doc.busy and not doc.state["dirty"])
    doc.redo.click()
    wait(lambda: doc.ready and not doc.busy and doc.state["dirty"])
    doc.save(target)
    wait(lambda: target.exists() and not doc.busy)
    with closing(PdfReader(target, strict=True)) as reader:
        (ref,) = reader.pages[0]["/Annots"]
        assert ref.get_object()["/Contents"] == label
    assert original == source.read_bytes()


def test_dimension_recovery(tmp_path):
    source = make(tmp_path, 270, 2)
    original = source.read_bytes()
    target = tmp_path / "Recovered.pdf"
    options = dimension([(60, 120), (160, 220)], drawing_scale(1, 100), "ft", (320, 480), True)
    with closing(Session(source)) as session:
        session.edit("freehand", 0, Event(), None, **options)
        identifier = session.past[0]["identifier"]
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        assert session.recover(entry["id"], Event())["dirty"]
        (mark,) = session.marks(0, Event())["marks"]
        assert mark["identifier"] == identifier and mark["comment"] == options["comment"]
        session.save(target, Event())
    with closing(PdfReader(target, strict=True)) as reader:
        (ref,) = reader.pages[0]["/Annots"]
        ink = ref.get_object()
        assert ink["/NM"] == identifier
        assert ink["/Contents"] == options["comment"]
        assert len(ink["/InkList"]) == len(options["strokes"])
    assert original == source.read_bytes()


def test_pending_cancel_and_stale_review(shell, tmp_path, monkeypatch):
    source = make(tmp_path)
    (doc,) = shell.open_paths(source)
    ready(doc)
    dialog = doc.measure_drawing()
    wait(lambda: QApplication.activeModalWidget() is dialog)
    dialog.add((20, 60))
    dialog.add((120, 60))
    dialog.length.setValue(10)
    dialog.apply.click()
    dialog.add((20, 8))
    dialog.add((120, 8))
    dialog.preview.click()
    assert not dialog.go.isEnabled() and "edge" in dialog.result.text()
    dialog.flip.click()
    assert dialog.go.isEnabled()
    calls = []
    monkeypatch.setattr(doc, "edit", lambda kind, **opts: calls.append((kind, opts)))
    monkeypatch.setattr(doc, "cancel_job", lambda: calls.append("cancel"))
    dialog.go.click()
    assert calls[0][0] == "freehand" and calls[0][1]["draft"] is dialog
    assert dialog.pending and not dialog.reset_button.isEnabled()
    dialog.reject()
    assert calls[-1] == "cancel" and dialog.isVisible()
    dialog.failed("Cancelled", False)
    assert dialog.go.isEnabled() and dialog.reset_button.isEnabled()
    assert dialog.points == [(20, 8), (120, 8)]
    doc.model.epoch += 1
    dialog.go.click()
    assert len(calls) == 2 and "Page changed" in dialog.result.text()
    dialog.output.setCurrentText("ft")
    assert not dialog.go.isEnabled()
    assert not doc.state["dirty"]
    dialog.reject()


@pytest.mark.parametrize(
    "unit,value", [("mm", "1270"), ("m", "1.27"), ("in", "50"), ("ft", "4.16667")]
)
def test_one_inch_at_fifty_to_one(unit, value):
    opts = dimension([(44, 60), (116, 60)], drawing_scale(1, 50), unit, (180, 120))
    assert opts["comment"].splitlines()[0] == f"Distance {value} {unit}"


@pytest.mark.skipif(os.name != "nt", reason="Windows protected recovery")
def test_cancel_dimension_before_publication(app, tmp_path):
    import multiprocessing
    from functools import partial

    from PySide6.QtCore import Qt

    from apps.window import Window
    from core.worker import DocumentWorker
    from tests.test_checkpoint_wait import _hold_checkpoint

    source = make(tmp_path)
    original = source.read_bytes()
    ctx = multiprocessing.get_context("spawn")
    armed, reached, resume = (ctx.Event() for _ in range(3))
    target = partial(_hold_checkpoint, "flushing", armed, reached, resume)
    doc = Window(editor=True, worker=DocumentWorker(target=target))
    doc.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    try:
        doc.show()
        doc.open_file(source)
        ready(doc)
        doc.edit("rotate", angle=90)
        wait(lambda: doc.ready and not doc.busy and doc.state["dirty"])
        before = doc.state.copy()
        (journal,) = tmp_path.rglob("*.dpapi")
        prior = journal.read_bytes()
        d = doc.measure_drawing()
        wait(lambda: app.activeModalWidget() is d)
        d.method.setCurrentIndex(1)
        d.length.setValue(50)
        d.apply.click()
        d.add((30, 60))
        d.add((120, 60))
        d.preview.click()
        draft = d.artwork
        armed.set()
        d.go.click()
        wait(reached.is_set)
        assert d.pending and doc.busy
        QTest.keyClick(d, Qt.Key.Key_Escape)
        assert doc.cancelling
        resume.set()
        wait(lambda: not d.pending and not doc.busy)
        assert d.isVisible() and d.go.isEnabled() and d.artwork == draft
        assert doc.state == before and journal.read_bytes() == prior
        assert not list(journal.parent.glob("*.tmp"))
        d.reject()
        copy = tmp_path / "Unmarked.pdf"
        doc.save(copy)
        wait(lambda: copy.exists() and not doc.busy)
        with closing(PdfReader(copy, strict=True)) as reader:
            assert not reader.pages[0].get("/Annots")
        assert source.read_bytes() == original
    finally:
        resume.set()
        doc.bridge.stop(discard=True)
        doc.hide()
        doc.deleteLater()
        app.processEvents()
