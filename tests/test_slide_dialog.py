from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from pptx import Presentation
from PySide6.QtCore import QRect, QTimer
from PySide6.QtWidgets import QFileDialog, QLabel

from apps import create_choice
from apps.extract_choice import ExtractChoice
from tests.test_desktop import wait
from tests.test_extract_choice import ensure_visible, parent
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_odp import send as send_odp
from tests.test_powerpoint import send as send_pptx
from tests.test_powerpoint import source as make_pdf
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("dark", [True, False])
@pytest.mark.parametrize("fmt", ["pptx", "odp"])
def test_slide_worker(app, shell, tmp_path, monkeypatch, dark, fmt):
    window = shell.current()
    if window.dark != dark:
        window.theme.click()
    dialog = create_choice.CreateChoice(window)
    dialog.show()
    source = tmp_path / f"source.{fmt}"
    original = tmp_path / "original.pdf"
    make_pdf(original)
    send = send_odp if fmt == "odp" else send_pptx
    send(original, source)
    before = source.read_bytes()
    output = tmp_path / "source.pdf"
    target = tmp_path / f"copy.{fmt}"
    called = []
    monkeypatch.setattr(
        create_choice, "offer_open", lambda win, path, result: called.append((path, result))
    )

    def pick_file(parent, title, directory, filters):
        assert title == "Choose PPTX or ODP slides" and filters == "Slide files (*.pptx *.odp)"
        return str(source), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", pick_file)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(output), ""))
    tab = dialog.sources.button(8)
    assert tab.accessibleName() == "PPTX or ODP"
    tab.click()
    dialog.pptx.browse.click()
    wait(lambda: dialog.go.isEnabled())
    assert f"One {fmt.upper()} file" in dialog.status.text()
    for widget in dialog.pptx.findChildren(QLabel):
        if widget.isVisible():
            ensure_visible(widget)
    dialog.go.click()
    wait(lambda: called and not window.busy)
    assert Path(called[0][0]) == output and called[0][1]["count"] == 5
    (doc,) = shell.open_paths(output)
    ready(doc)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(target), ""))
    notices = []
    monkeypatch.setattr(doc, "notify", notices.append)

    def select_pages():
        modal = app.activeModalWidget()
        if isinstance(modal, ExtractChoice):
            modal.set_pages(4, 5)
            modal.go.click()
        elif modal:
            modal.reject()

    QTimer.singleShot(0, select_pages)
    menu = doc.build_export_menu()
    next(a for a in menu.actions() if a.text() == fmt.upper()).trigger()
    wait(lambda: not doc.busy)
    assert source.read_bytes() == before
    if fmt == "pptx":
        assert len(Presentation(target).slides) == 2
    else:
        with ZipFile(target) as z:
            slides = ET.fromstring(z.read("content.xml")).findall(".//{*}presentation/{*}page")
            assert len(slides) == 2
            assert slides[1].find(".//{*}image") is not None
    assert any(
        "5" in message and "pictures" in message and str(target) in message for message in notices
    )


@pytest.mark.parametrize("width,height", [(360, 390), (400, 500)])
@pytest.mark.parametrize("fmt", ["pptx", "odp"])
def test_compact_slides(app, fmt, width, height):
    owner = parent(100000, index=99999)
    owner.screen = lambda: SimpleNamespace(availableGeometry=lambda: QRect(0, 0, width, height))
    dialog = ExtractChoice(owner, fmt=fmt)
    dialog.show()
    try:
        app.processEvents()
        assert dialog.width() < width and dialog.height() < height
        assert "Covered text" in dialog.detail.text()
        for widget in dialog.findChildren(QLabel):
            if widget.isVisible():
                ensure_visible(widget)
    finally:
        dialog.reject()
        owner.close()
