"""Visual signature on synthetic pages. No personal handwriting."""

import pytest
from PIL import ImageChops
from pypdf import PdfReader
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from apps.signature import NOTICE, Signature
from tests.test_freehand import make, raw, render
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_sticky_dialog import host as host
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait


def opened(editor, app, path):
    editor.open_file(path)
    wait(lambda: editor.ready and not editor.busy)
    menu = editor.build_pages_menu()
    next(a for a in menu.actions() if a.text().startswith("Add visual signature")).trigger()
    wait(lambda: isinstance(app.activeModalWidget(), Signature))
    d = app.activeModalWidget()
    assert not d.go.isEnabled()
    return d


@pytest.mark.parametrize("rotation,unit", [(0, 1), (90, 2), (180, 0.5), (270, 1)])
def test_place_signature(tmp_path, editor, app, rotation, unit):
    source = make(tmp_path, rotation, unit)
    before = source.read_bytes()
    d = opened(editor, app, source)
    pad = d.pad
    area = pad.paper()

    def pt(x, y):
        return (area.topLeft() + QPointF(x * area.width(), y * area.height())).toPoint()

    button = Qt.MouseButton.LeftButton
    QTest.mousePress(pad, button, pos=pt(0.1, 0.7))
    QTest.mouseMove(pad, pt(0.3, 0.2))
    QTest.mouseMove(pad, pt(0.55, 0.65))
    QTest.mouseRelease(pad, button, pos=pt(0.9, 0.5))
    assert d.go.isEnabled()
    d.undo.click()
    assert not d.go.isEnabled()
    d.redo.click()
    d.ink.setCurrentIndex(1)
    d.span.setValue(60)
    paper = d.preview.paper()
    QTest.mouseClick(d.preview, button, pos=paper.center().toPoint())
    size = [d.preview.page.width(), d.preview.page.height()]
    assert d.left.value() == pytest.approx(size[0] / 2 - 30, abs=1)
    assert d.top.value() == pytest.approx(size[1] / 2 - 10, abs=1)
    d.left.setValue(12)
    d.top.setValue(20)
    d.comment.setText("Synthetic initials")
    expected = [[14 + x * 56 / 360, 30 + (y - 60) * 56 / 360] for x, y in pad.strokes[0]]
    if rotation == 0:
        assert d.grab().save(str(tmp_path / "pad.png"))
    d.go.click()
    wait(lambda: editor.ready and not editor.busy and editor.state["dirty"])
    out = tmp_path / "marked.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    assert source.read_bytes() == before
    reader = PdfReader(out, strict=True)
    assert "/AcroForm" not in reader.trailer["/Root"]
    (ref,) = reader.pages[0]["/Annots"]
    annot = ref.get_object()
    assert annot["/Subtype"] == "/Ink" and annot["/F"] == 4
    assert annot["/Contents"] == NOTICE + " Synthetic initials"
    (points,) = annot["/InkList"]
    assert list(map(float, points)) == pytest.approx(
        [v for x, y in expected for v in raw(x, y, rotation, unit)], abs=0.005
    )
    delta = ImageChops.difference(render(source, size), render(out, size)).getbbox()
    assert (
        delta
        and delta[0] >= 12 * 4
        and delta[1] >= 20 * 4
        and delta[2] <= 72 * 4
        and delta[3] <= 40 * 4
    )
    assert (
        ImageChops.difference(render(source, size), render(out, size, annots=False)).getbbox()
        is None
    )


def test_keyboard_cancel_and_stale(host, app):
    from apps.signature import start
    from tests.test_drawing_dialog import REPLY

    start(host)
    assert not host.calls
    host.editor = True
    host.edit = lambda *args, **kwargs: host.edits.append(kwargs)
    start(host)
    host.answer(REPLY)
    QTest.qWait(15)
    d = app.activeModalWidget()
    assert isinstance(d, Signature)
    for key in (Qt.Key.Key_Space, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Space):
        QTest.keyClick(d.pad, key)
    assert d.go.isEnabled()
    d.comment.setText("   ")
    assert not d.go.isEnabled()
    d.comment.setText("Test")
    d.go.click()
    assert d.pending and not d.pad.isEnabled() and d.comment.isReadOnly()
    d.cancel.click()
    assert host.cancelled == 1 and d.isVisible()
    d.failed("Edit cancelled.", False)
    assert d.pad.isEnabled() and d.go.isEnabled() and d.comment.text() == "Test"
    assert d.preview.strokes == host.edits[0]["strokes"]
    host.state["revision"] += 1
    d.go.click()
    assert d.expired and not d.go.isEnabled() and len(host.edits) == 1
    d.reject()


def test_cancel_signature(tmp_path, editor, app):
    source = make(tmp_path)
    before = source.read_bytes()
    d = opened(editor, app, source)
    for key in (Qt.Key.Key_Space, Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Space):
        QTest.keyClick(d.pad, key)
    assert d.go.isEnabled()
    d.cancel.click()
    wait(lambda: not app.activeModalWidget())
    assert not editor.state["dirty"] and source.read_bytes() == before
