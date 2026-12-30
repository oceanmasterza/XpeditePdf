"""EPUB and HTML round trips and layout checks with deterministic picker choices."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QRect, QTimer
from PySide6.QtWidgets import QFileDialog, QLabel, QMessageBox

from apps.create_choice import CreateChoice
from apps.extract_choice import ExtractChoice
from tests.test_create_choice import active, destination, wait
from tests.test_create_choice import app as app
from tests.test_create_choice import win as win
from tests.test_epub import inspect_book
from tests.test_extract_choice import ensure_visible, parent
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_odt import sample


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("fmt", ["epub", "html"])
def test_reflow_worker_roundtrip(app, win, tmp_path, monkeypatch, dark, fmt):
    if win.dark != dark:
        win.toggle_theme()
    original = tmp_path / "Original.pdf"
    sample(original)
    before = original.read_bytes()
    win.open_file(original)
    wait(lambda: win.ready and win.path == original)

    def export(target, first, last):
        def choose():
            dialog = app.activeModalWidget()
            if isinstance(dialog, ExtractChoice):
                dialog.set_pages(first, last)
                dialog.go.click()
            elif dialog:
                dialog.reject()

        destination(monkeypatch, target)
        menu = win.build_export_menu()
        QTimer.singleShot(0, choose)
        next(a for a in menu.actions() if a.text() == fmt.upper()).trigger()
        wait(lambda: not win.busy and target.exists())

    book = tmp_path / f"Field Notes.{fmt}"
    export(book, 1, 2)
    raw = book.read_bytes()
    if fmt == "html":
        assert b"data:image/png" in raw
        if dark:
            book = book.with_suffix(".HTM")
            book.write_bytes(raw)
    win.create_button.click()
    dialog = active(CreateChoice)
    tab = dialog.sources.button(6)
    assert tab.accessibleName() == "MD, EPUB, HTML"
    tab.click()
    pick = Mock(return_value=(str(book), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", pick)
    dialog.markdown.browse.click()
    assert pick.call_args.args[1] == "Choose Markdown, EPUB or HTML"
    assert "*.md *.epub *.html *.htm" in pick.call_args.args[3]
    assert f"One {fmt.upper()} file" in dialog.status.text()
    target = book.with_suffix(".pdf")
    save = Mock(return_value=(str(target), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    dialog.go.click()
    assert Path(save.call_args.args[2]) == target
    prompt = active(QMessageBox)
    assert win.path == original
    prompt.button(QMessageBox.StandardButton.Open).click()
    wait(lambda: win.ready and win.path == target)
    pdf_before = target.read_bytes()
    one, two = PdfReader(target).pages
    assert "North" in one.extract_text() and "Second" in two.extract_text()
    selected = tmp_path / f"Selected.{fmt}"
    export(selected, 2, 2)
    if fmt == "epub":
        with ZipFile(selected) as z:
            (chapter,) = inspect_book(z)
            contents = " ".join(ET.fromstring(z.read(chapter)).itertext())
    else:
        contents = selected.read_text(encoding="utf-8")
        assert "data:image/" not in contents
    assert "Second" in contents and "North" not in contents
    assert target.read_bytes() == pdf_before
    assert book.read_bytes() == raw and original.read_bytes() == before


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("fmt", ["epub", "html"])
@pytest.mark.parametrize("width,height", [(360, 390), (400, 500), (1024, 720)])
def test_reflow_disclosures_fit(app, dark, width, height, fmt):
    owner = parent(100000, dark, index=99999)
    owner.screen = lambda: SimpleNamespace(availableGeometry=lambda: QRect(0, 0, width, height))
    dialog = ExtractChoice(owner, fmt=fmt)
    dialog.show()
    try:
        assert dialog.windowTitle() == f"Export to {fmt.upper()}"
        assert fmt.upper() in dialog.go.accessibleDescription()
        expected = "one chapter per page" if fmt == "epub" else "a section per page"
        assert any(expected in w.text() for w in dialog.findChildren(QLabel))
        for phrase in ("covered text", "reading order", "Cropped previews", "vector art"):
            assert phrase in dialog.detail.text()
        for first, last in ((1, 100000), (100000, 1), (0, 2)):
            dialog.set_pages(first, last)
            app.processEvents()
            assert dialog.go.isEnabled() == (1 <= first <= last)
            assert dialog.width() <= width - 24 and dialog.height() <= height - 42
            for widget in [dialog.go, dialog.cancel, *dialog.findChildren(QLabel)]:
                if widget.isVisible():
                    ensure_visible(widget)
    finally:
        dialog.reject()
        owner.close()
        owner.deleteLater()
