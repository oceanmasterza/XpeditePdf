"""Offscreen Markdown controls and dispatch, with no native pickers or PDF workers."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QLabel

from apps import extract_choice
from apps.command_palette import ALIASES
from apps.create_choice import CreateChoice
from apps.extract_choice import ExtractChoice
from apps.window import Window
from tests.test_extract_choice import app as app
from tests.test_extract_choice import ensure_visible, parent


@pytest.fixture
def owner(app, tmp_path):
    view = parent(5, index=3)
    view.path = tmp_path / "Original.pdf"
    view.job = Mock()
    view.notify = Mock()
    view.export_as = lambda fmt: Window.export_as(view, fmt)
    view.output_path = lambda fmt, tag: Window.output_path(view, fmt, tag)
    yield view
    view.close()
    view.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("size", [9, 10, 12, 14])
@pytest.mark.parametrize("dark", [False, True])
def test_nine_sources_keep_labels_and_controls_visible(app, size, dark):
    view = parent(dark=dark)
    view.setStyleSheet(view.styleSheet().replace("10pt", f"{size}pt"))
    d = CreateChoice(view)
    d.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    d.show()
    try:
        for i, pane in enumerate(
            (d.blank, d.images, d.words, d.csv, d.xml, d.text, d.markdown, d.svg, d.pptx)
        ):
            tab = d.sources.button(i)
            tab.setFocus()
            QTest.keyClick(tab, Qt.Key.Key_Space)
            app.processEvents()
            assert d.stack.currentWidget() is pane
            assert d.width() <= 616 and d.height() <= 436
            assert (
                d.rect().contains(tab.geometry()) and tab.width() >= tab.minimumSizeHint().width()
            )
            assert (
                tab.width()
                >= tab.fontMetrics().horizontalAdvance(tab.text()) + tab.iconSize().width() + 4
            )
            for widget in [d.status, *pane.findChildren(QLabel)]:
                if widget.isVisible():
                    ensure_visible(widget)
        assert tab.text() == tab.accessibleName() == "PPTX or ODP"
        assert (
            d.sources.button(6).text() == d.sources.button(6).accessibleName() == "MD, EPUB, HTML"
        )
        assert d.markdown.path.isReadOnly() and "Markdown" in d.markdown.path.accessibleName()
        assert "Markdown" in d.markdown.browse.accessibleName()
        notice = " ".join(w.text() for w in d.markdown.findChildren(QLabel)).casefold()
        for phrase in (
            "utf-8 markdown",
            "headings",
            "lists",
            "emphasis",
            "tables",
            "code",
            "http(s) links",
            "images and raw html are unsupported",
            "static epub 3",
            "embedded pictures in chapter order",
            "layout and styles may change",
            "utf-8 html",
            "embedded png or jpeg",
            "no scripts, custom styles or external content",
        ):
            assert phrase in notice
    finally:
        d.reject()
        view.close()
        view.deleteLater()


def test_markdown_local_picker_and_exact_dispatch(owner, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = CreateChoice(owner)
    d.show()
    d.sources.button(6).click()
    source = tmp_path / "Résumé.v1.MD"
    source.write_text("# Local", encoding="utf-8")
    wrong = source.with_suffix(".txt")
    wrong.write_text("Notes")
    get = Mock()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", get)
    for bad in ("", str(wrong), "absent.md", r"\\example.invalid\folder\a.md"):
        get.return_value = bad, ""
        d.markdown.browse.click()
        assert not d.go.isEnabled()
    get.return_value = source.name, ""
    d.markdown.browse.click()
    assert "*.md" in get.call_args.args[3] and d.go.isEnabled()
    assert d.markdown.options() == {"markdown": str(source)}
    output = source.with_suffix(".pdf")
    save = Mock(return_value=(str(output), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    output.write_bytes(b"keep")
    d.go.click()
    owner.job.assert_not_called()
    assert output.read_bytes() == b"keep" and Path(save.call_args.args[2]) == output
    save.return_value = str(tmp_path / "New"), ""
    d.go.click()
    assert owner.job.call_args.args[0] == "create"
    assert owner.job.call_args.kwargs == {
        "markdown": str(source),
        "path": str(tmp_path / "New.pdf"),
    }


@pytest.mark.parametrize("compact", [True, False])
@pytest.mark.parametrize("dark", [True, False])
def test_export_range_disclosure_and_keyboard(app, compact, dark):
    view = parent(100000, dark, index=99999)
    screen = QRect(0, 0, 360, 390) if compact else QRect(0, 0, 1024, 720)
    view.screen = lambda: SimpleNamespace(availableGeometry=lambda: screen)
    d = ExtractChoice(view, fmt="md")
    d.show()
    try:
        app.processEvents()
        assert d.windowTitle() == "Export to Markdown"
        assert d.first.hasFocus() and "Markdown (.md)" in d.go.accessibleDescription()
        detail = QAccessible.queryAccessibleInterface(d.detail).text(QAccessible.Text.Name)
        assert "Hidden or covered text" in detail and "visible full HTTP(S) URLs" in detail
        assert any("Images are omitted" in w.text() for w in d.findChildren(QLabel))
        for first, last in ((1, 100000), (100000, 1), (0, 2)):
            d.set_pages(first, last)
            app.processEvents()
            assert d.go.isEnabled() == (1 <= first <= last)
            assert d.width() <= screen.width() - 24 and d.height() <= screen.height() - 42
            for widget in [
                d.first,
                d.last,
                d.current,
                d.all_pages,
                d.go,
                d.cancel,
                *d.findChildren(QLabel),
            ]:
                if widget.isVisible():
                    ensure_visible(widget)
        d.current.click()
        QTest.keyClick(d.first, Qt.Key.Key_Return)
        assert d.selection == dict(first=99999, last=100000)
    finally:
        d.reject()
        view.close()
        view.deleteLater()


@pytest.mark.parametrize("via", ["menu", "dialog", "changed", "cancel"])
def test_export_format_range_and_stale_picker(owner, tmp_path, monkeypatch, via):
    target = tmp_path / "Chosen.md"

    def interval(dialog):
        assert dialog.windowTitle() == "Export to Markdown"
        dialog.set_pages(2, 4)
        dialog.accept()
        return QDialog.DialogCode.Accepted

    def save(parent, title, suggested, filters, **kwargs):
        assert Path(suggested) == tmp_path / "Original - export.md" and "*.md" in filters
        if via == "changed":
            owner.state["revision"] += 1
        return ("" if via == "cancel" else str(target)), filters

    monkeypatch.setattr(extract_choice.ExtractChoice, "exec", interval)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    assert ALIASES["MD"] == "markdown"
    if via == "menu":
        menu = Window.build_export_menu(owner)
        next(a for a in menu.actions() if a.text() == "MD").trigger()
    else:
        picker = Mock(return_value=("MD", True))
        monkeypatch.setattr(QInputDialog, "getItem", picker)
        Window.export_dialog(owner)
        assert (
            picker.call_args.args[3][-8:]
            == ["MD", "SVG", "PPTX", "ODS", "ODT", "ODP", "EPUB", "HTML"]
            and "Markdown" in picker.call_args.args[2]
        )
    if via in ("cancel", "changed"):
        owner.job.assert_not_called()
    else:
        assert owner.job.call_args.args[0] == "export"
        assert owner.job.call_args.kwargs == dict(fmt="md", first=1, last=4, path=str(target))
