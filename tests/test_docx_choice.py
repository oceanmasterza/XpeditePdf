"""Exercise real Word export dialogs and an edited range without opening a file picker."""

import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QLabel

from apps.extract_choice import ExtractChoice
from apps.window import Window
from tests.test_create_choice import wait
from tests.test_extract_choice import app as app
from tests.test_extract_choice import ensure_visible, parent
from tests.test_tiff_choice import editor as editor


@pytest.fixture
def owner(app):
    view = parent(100000, index=99999)
    view.export_as = lambda fmt: Window.export_as(view, fmt)
    view.output_path = lambda fmt, tag: Window.output_path(view, fmt, tag)
    view.page_range = lambda: pytest.fail("Expected one inclusive page-range dialog")
    yield view
    view.close()
    view.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("compact", [False, True])
def test_docx_notice_and_controls_fit(app, compact, dark):
    view = parent(100000, dark, index=99999)
    screen = QRect(0, 0, 360, 390) if compact else QRect(0, 0, 1024, 720)
    view.screen = lambda: SimpleNamespace(availableGeometry=lambda: screen)
    dialog = ExtractChoice(view, fmt="docx")
    dialog.show()
    try:
        app.processEvents()
        assert dialog.windowTitle() == "Export to Word"
        assert dialog.diagram.isVisible() != compact
        assert dialog.first.hasFocus() and dialog.first.selectedText() == "1"
        assert dialog.status.text() == "100,000 pages selected"
        assert "DOCX" in dialog.go.accessibleDescription()
        assert dialog.warning.text() == "Review before sharing."
        detail = QAccessible.queryAccessibleInterface(dialog.detail).text(QAccessible.Text.Name)
        for term in (
            "Hidden or covered text",
            "Reflow",
            "fonts",
            "layout",
            "reading order",
            "Picture previews may repeat text",
            "Standalone vector art is omitted",
        ):
            assert term in detail
        labels = dialog.findChildren(QLabel)
        assert any(
            "editable Word document" in w.text() and "invisible OCR" in w.text() for w in labels
        )
        for first, last in ((1, 100000), (100000, 1), (0, 2), (1, 1)):
            dialog.set_pages(first, last)
            app.processEvents()
            assert dialog.go.isEnabled() == (1 <= first <= last)
            assert dialog.width() <= screen.width() - 24
            assert dialog.height() <= screen.height() - 42
            for control in (
                *labels,
                dialog.first,
                dialog.last,
                dialog.current,
                dialog.all_pages,
                dialog.go,
                dialog.cancel,
            ):
                if not control.isHidden():
                    ensure_visible(control)
                    area = QRect(control.mapTo(dialog, QPoint()), control.size())
                    assert dialog.rect().contains(area)
            assert not dialog.grab().isNull()
    finally:
        dialog.reject()
        view.close()


def test_docx_format_range_and_edited_page_order(app, editor, source, tmp_path, monkeypatch):
    original = source.read_bytes()
    target = tmp_path / "Selected pages.docx"
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit("move", target=2)
    wait(lambda: editor.ready and editor.state["revision"] == 1)
    initial_page = editor.index
    formats, ranges, paths = [], [], []

    def interval():
        dialog = app.activeModalWidget()
        if isinstance(dialog, ExtractChoice):
            ranges.append((dialog.windowTitle(), dialog.interval()))
            dialog.set_pages(1, 2)
            QTest.keyClick(dialog.first, Qt.Key.Key_Return)
        elif dialog:
            dialog.reject()

    def format_dialog():
        dialog = app.activeModalWidget()
        if isinstance(dialog, QInputDialog):
            formats.append((dialog.textValue(), dialog.comboBoxItems(), dialog.labelText()))
            if "DOCX" in dialog.comboBoxItems():
                dialog.setTextValue("DOCX")
                QTimer.singleShot(0, interval)
                dialog.accept()
                return
        if dialog:
            dialog.reject()

    def destination(parent, title, stem, formats, **options):
        paths.append((title, stem, formats))
        return str(target), formats

    monkeypatch.setattr(QFileDialog, "getSaveFileName", destination)
    QTimer.singleShot(0, format_dialog)
    editor.export_dialog()
    assert formats == [
        (
            "PDF",
            [
                "PDF",
                "PNG",
                "JPEG",
                "TIFF",
                "TXT",
                "JSON",
                "DOCX",
                "XLSX",
                "CSV",
                "WebP",
                "MD",
                "SVG",
                "PPTX",
                "ODS",
                "ODT",
                "ODP",
                "EPUB",
                "HTML",
            ],
            "PNG, JPEG, SVG and lossless WebP export the current page. "
            "XLSX, ODS and CSV review one ruled table on the current page.\n"
            "PDF, DOCX, ODT, PPTX, ODP, EPUB, HTML, Markdown (MD), TIFF, TXT and JSON use a page range.\n"
            "TIFF saves 144 dpi RGB page images with lossless compression.",
        )
    ]
    assert ranges == [("Export to Word", (1, 3))]
    suggested = str(tmp_path / f"{source.stem} - export.docx")
    assert paths == [("Choose a new filename", suggested, "DOCX (*.docx)")]
    wait(lambda: not editor.busy)
    assert target.exists(), editor.note.text()
    assert source.read_bytes() == original and editor.state["dirty"]
    assert editor.index == initial_page and editor.state["revision"] == 1
    with ZipFile(target) as archive:
        body = ET.fromstring(archive.read("word/document.xml"))
        text = "".join(node.text or "" for node in body.iterfind(".//{*}t"))
        assert "Field report 1" not in text
        assert text.index("Field report 2") < text.index("Field report 3")
        assert len(body.findall(".//{*}drawing")) == 1


@pytest.mark.parametrize("step", ["format", "range", "picker"])
@pytest.mark.parametrize("change", ["cancel", "epoch", "revision", "path", "index", "busy", "dead"])
def test_docx_cancel_or_changed_document_at_each_modal_step(owner, monkeypatch, step, change):
    opened, notices = [], []
    owner.notify = notices.append
    owner.job = lambda *args, **opts: pytest.fail("Unexpected export")

    def advance(stage):
        opened.append(stage)
        if stage != step:
            return True
        if change == "cancel":
            return False
        if change == "epoch":
            owner.model.epoch += 1
        elif change == "revision":
            owner.state["revision"] += 1
        elif change == "path":
            owner.path = Path("Other.pdf")
        elif change == "index":
            owner.index -= 1
        elif change == "busy":
            owner.busy = True
        else:
            owner.bridge.dead = True
        return True

    def select(dialog):
        if not advance("range"):
            return QDialog.DialogCode.Rejected
        dialog.set_pages(2, 4)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(QInputDialog, "getItem", lambda *_: ("DOCX", advance("format")))
    monkeypatch.setattr(ExtractChoice, "exec", select)
    owner.output_path = lambda *_: "New.docx" if advance("picker") else ""
    Window.export_dialog(owner)
    ordered = ["format", "range", "picker"]
    assert opened == ordered[: ordered.index(step) + 1]
    assert notices == (
        [] if change == "cancel" else ["The document changed. Choose the pages again."]
    )
