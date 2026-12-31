from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible, QAccessibleActionInterface
from PySide6.QtTest import QTest

from apps.visibility import VisibilityDialog
from core.engine import Session
from core.visibility import review
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait
from tests.test_text_fidelity import pixels


def sample(extra=None):
    with pdf.open() as doc:
        a = doc.add_ocg("Roads")
        b = doc.add_ocg("Roads" if extra == "duplicate" else "Rivers", on=False)
        doc.xref_set_key(a, "Usage/Print", "<</PrintState/OFF>>")
        for _ in range(2):
            page = doc.new_page(width=200, height=200)
            page.draw_rect((10, 10, 80, 80), fill=(1, 0, 0), oc=a)
            page.draw_rect((100, 100, 180, 180), fill=(0, 0, 1), oc=b)
        if extra == "view":
            doc.xref_set_key(a, "Usage/View", "<</ViewState/ON>>")
        elif extra and extra != "duplicate":
            doc.xref_set_key(doc.pdf_catalog(), "OCProperties/D/" + extra, f"[{a} 0 R]")
        return doc.tobytes()


def check(path, changed=True):
    props = PdfReader(path, strict=True).trailer["/Root"]["/OCProperties"]
    assert props["/OCGs"][0].get_object()["/Usage"]["/Print"]["/PrintState"] == "/OFF"
    assert props["/D"]["/ON"][0].get_object()["/Name"] == ("Rivers" if changed else "Roads")
    with pdf.open(path) as doc:
        for page in doc:
            pix = page.get_pixmap()
            independent = pixels(path.read_bytes(), page.number)
            for pos in (30, 130):
                assert independent.getpixel((2 * pos, 2 * pos)) == pix.pixel(pos, pos)
            assert pix.pixel(30, 30) == ((255, 255, 255) if changed else (255, 0, 0))
            assert pix.pixel(130, 130) == ((0, 0, 255) if changed else (255, 255, 255))


def test_visibility(tmp_path):
    src = tmp_path / "map.pdf"
    original = sample()
    src.write_bytes(original)
    check(src, False)
    with closing(Session(src)) as session:
        data, before = review(session, 0, Event())
        options = dict(token=data["token"], visible=[False, True])
        _, after = review(session, 0, Event(), options)
        assert before.samples != after.samples and not session.journal.scan()
        session.edit("visibility", 0, Event(), lambda *_: None, **options)
        with pytest.raises(ValueError):
            session.edit("visibility", 0, Event(), lambda *_: None, **options)
    with closing(Session(src)) as session:
        session.recover(session.journal.scan()[0]["id"], Event())
        for step in ("recover", "undo", "redo"):
            if step != "recover":
                session.edit(step, 0, Event(), lambda *_: None)
            out = tmp_path / (step + ".pdf")
            session.save(out, Event())
            check(out, step != "undo")
    assert src.read_bytes() == original


@pytest.mark.parametrize("key", ["Locked", "AS", "RBGroups", "OFF", "duplicate", "view"])
def test_reject(tmp_path, key):
    src = tmp_path / "map.pdf"
    src.write_bytes(sample(key))
    with closing(Session(src)) as session, pytest.raises(ValueError, match="independent"):
        review(session, 0, Event())


@pytest.mark.parametrize("method", ["click", "keyboard", "accessible"])
def test_dialog(tmp_path, app, editor, method):
    def toggle(check):
        if method == "accessible":
            interface = QAccessible.queryAccessibleInterface(check)
            assert interface.role() == QAccessible.Role.CheckBox
            assert interface.state().checked == check.isChecked()
            interface.actionInterface().doAction(QAccessibleActionInterface.toggleAction())
            assert interface.state().checked == check.isChecked()
        elif method == "keyboard":
            check.setFocus()
            QTest.keyClick(check, Qt.Key.Key_Space)
        else:
            check.click()

    src = tmp_path / "map.pdf"
    src.write_bytes(sample())
    editor.open_file(src)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    action = next(a for a in menu.actions() if a.text().startswith("Layer visibility"))
    for cancel in (True, False):
        action.trigger()
        wait(lambda: isinstance(app.activeModalWidget(), VisibilityDialog))
        dialog = app.activeModalWidget()
        assert not dialog.preview.isEnabled()
        toggle(dialog.checks[0])
        assert dialog.values() == [False, False] and dialog.preview.isEnabled()
        dialog.preview.click()
        wait(lambda: not editor.busy)
        assert dialog.go.isEnabled(), dialog.status.text()
        toggle(dialog.checks[1])
        assert dialog.values() == [False, True] and dialog.preview.isEnabled()
        assert not dialog.go.isEnabled()
        if cancel:
            dialog.reject()
            assert not editor.state["dirty"]
            continue
        dialog.preview.click()
        wait(lambda: not editor.busy)
        dialog.go.click()
        wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "new.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    check(out)
