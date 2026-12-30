from pathlib import Path
from zipfile import ZipFile

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QLabel

from apps import create_choice
from apps.extract_choice import ExtractChoice
from tests.test_desktop import wait
from tests.test_extract_choice import ensure_visible
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_odt import sample as make_pdf
from tests.test_odt import send
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("dark", [True, False])
def test_odt_worker(app, shell, tmp_path, monkeypatch, dark):
    window = shell.current()
    if window.dark != dark:
        window.theme.click()
    dialog = create_choice.CreateChoice(window)
    dialog.show()
    source = tmp_path / "source.odt"
    original = tmp_path / "original.pdf"
    make_pdf(original)
    send(original, source)
    output = tmp_path / "source.pdf"
    target = tmp_path / "copy.odt"
    called = []
    monkeypatch.setattr(
        create_choice, "offer_open", lambda win, path, result: called.append((path, result))
    )
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args, **_kw: (str(source), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(output), ""))
    tab = dialog.sources.button(5)
    assert tab.accessibleName() == "TXT or ODT"
    tab.click()
    dialog.text.browse.click()
    wait(lambda: dialog.go.isEnabled())
    for widget in dialog.text.findChildren(QLabel):
        if widget.isVisible():
            ensure_visible(widget)
    dialog.go.click()
    wait(lambda: called and not window.busy)
    assert Path(called[0][0]) == output and called[0][1]["count"] == 2
    (doc,) = shell.open_paths(output)
    ready(doc)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(target), ""))
    notices = []
    monkeypatch.setattr(doc, "notify", notices.append)

    def select_pages():
        modal = app.activeModalWidget()
        if isinstance(modal, ExtractChoice):
            modal.set_pages(2, 2)
            modal.go.click()
        elif modal:
            modal.reject()

    QTimer.singleShot(0, select_pages)
    menu = doc.build_export_menu()
    next(a for a in menu.actions() if a.text() == "ODT").trigger()
    wait(lambda: not doc.busy)
    with ZipFile(target) as z:
        content = z.read("content.xml")
        assert b"Second" in content and b"North" not in content
    assert any(str(target) in text for text in notices)
