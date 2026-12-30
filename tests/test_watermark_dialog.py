"""Offscreen range controls and live Editor replay for watermarks."""

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QTimer

from apps.theme import style
from apps.watermark import RemoveRunningText, Watermark
from core.number_options import validate
from tests.test_desktop import wait
from tests.test_extract_choice import app as app
from tests.test_number_pages_dialog import editor as editor
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("width", [356, 672])
@pytest.mark.parametrize("dialog_class", [Watermark, RemoveRunningText])
def test_controls(editor, app, dark, width, dialog_class):
    editor.dark = dark
    style(editor, dark)
    dialog = dialog_class(editor, 15, 4)
    dialog.resize(width, dialog.preferred_height)
    dialog.show()
    try:
        app.processEvents()
        assert dialog.width() <= width
        assert not dialog.scroll.horizontalScrollBar().maximum()
        assert dialog.go.isEnabled()
        dialog.first.setText("16")
        assert not dialog.go.isEnabled()
        dialog.first.setText("2")
        if dialog_class is Watermark:
            for text in ("", "  ", "x" * 41, "abc\x7f", "caf\xe9"):
                dialog.watermark.setText(text)
                assert not dialog.go.isEnabled()
            dialog.watermark.setText("Review {draft}")
            for opacity in ("-1", "4", "61", "1.1", "300000000000"):
                dialog.opacity.setText(opacity)
                assert not dialog.go.isEnabled()
            dialog.opacity.setText("60")
            dialog.angle.setCurrentIndex(2)
            expected = dict(watermark="Review {draft}", angle=45, opacity=60)
            assert "Review" in dialog.sample.accessibleDescription()
        else:
            dialog.category.setCurrentIndex(2)
            assert dialog.go.accessibleName() == "Remove footer"
            expected = dict(remove="footer")
        assert dialog.go.isEnabled()
        dialog.go.click()
        assert dialog.selection == dict(first=1, last=15, **expected)
    finally:
        dialog.reject()
        dialog.deleteLater()


@pytest.mark.parametrize(
    "bad",
    [
        dict(watermark=5),
        dict(opacity=True),
        dict(angle=False),
        dict(angle=15),
        dict(opacity=20.0),
        dict(remove="header"),
    ],
)
def test_invalid_worker_options(bad):
    record = dict(
        kind="number_pages", page=0, first=0, last=1, watermark="Draft", angle=30, opacity=20
    )
    with pytest.raises(ValueError):
        validate(record | bad, 1)


def test_live_editor_workflow(shell, source, tmp_path, monkeypatch):
    original = source.read_bytes()
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    ready(win)

    def apply(cls, command):
        execute = cls.exec

        def drive(dialog):
            dialog.first.setText("2")
            QTimer.singleShot(0, dialog, dialog.go.click)
            return execute(dialog)

        monkeypatch.setattr(cls, "exec", drive)
        menu = win.build_pages_menu()
        try:
            action = next(item for item in menu.actions() if item.text() == command + "\u2026")
            assert action.isEnabled()
            action.trigger()
        finally:
            menu.deleteLater()
        ready(win)

    apply(Watermark, "Watermark")
    assert win.state["dirty"]
    apply(RemoveRunningText, "Remove running text")
    win.undo.click()
    ready(win)
    marked = tmp_path / "watermarked.pdf"
    win.save(marked)
    wait(lambda: marked.exists() and not win.busy)
    with PdfReader(marked, strict=True) as reader:
        assert ["DRAFT" in p.extract_text() for p in reader.pages] == [False, True, True]
    win.redo.click()
    ready(win)
    clean = tmp_path / "restored.pdf"
    win.save(clean)
    wait(lambda: clean.exists() and not win.busy)
    with PdfReader(clean, strict=True) as reader:
        assert all("DRAFT" not in p.extract_text() for p in reader.pages)
    assert source.read_bytes() == original
