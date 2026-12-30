"""A hidden toolbar can wait for first display without changing its icon or role."""

from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QPixmapCache
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.theme import GlyphButton, icon
from apps.workspace import Workspace
from tests.test_desktop import wait


@pytest.mark.parametrize("dark_first", [True, False])
def test_lazy_buttons_mode_theme_and_tabs(source, dark_first):
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    quit_on_close = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)
    shell = Workspace()

    def visible(doc):
        controls = [button for button in doc.findChildren(GlyphButton) if button.isVisible()]
        assert controls
        for control in controls:
            white = control.objectName() in ("primary", "headerButton")
            ink = "#ffffff" if white else "#e2e8ed" if doc.dark else "#23364a"
            assert control.rendered == (control.property("glyph"), ink)
            assert not control.icon().isNull() and control.accessibleName()
            size = QSize(18, 18)
            assert (
                control.icon().pixmap(size).toImage()
                == icon(*control.rendered).pixmap(size).toImage()
            )
        if doc.rotate.isVisible():
            glyph, color = doc.rotate.rendered
            QPixmapCache.remove(f"XpeditePdf/icon/20/{color}/{glyph}")
            pixels = doc.rotate.icon().pixmap(60, 60).toImage()
            opaque = [
                c.name()
                for y in range(pixels.height())
                for x in range(pixels.width())
                if (c := pixels.pixelColor(x, y)).alpha() == 255
            ]
            assert len(opaque) > 10 and set(opaque) == {color}

    try:
        first = shell.current()
        assert first.rotate.icon().isNull()
        if dark_first:
            first.toggle_theme()
        shell.show()
        QTest.qWait(60)
        visible(first)
        assert first.rotate.icon().isNull()
        a, b = shell.open_paths([source, source])
        assert first is a
        wait(lambda: a.ready)
        a.show_find()
        assert a.search.isVisible()
        visible(first)
        a.escape()
        a.toggle_editor()
        QTest.qWait(40)
        assert a.rotate.isVisible() and a.switch.rendered[0] == "book-open"
        visible(a)
        a.toggle_editor()
        a.toggle_theme()
        a.toggle_editor()
        QTest.qWait(40)
        visible(a)
        assert not b.rotate.isVisible() and b.rotate.icon().isNull()
        shell.tabs.setCurrentWidget(b)
        wait(lambda: b.ready)
        b.toggle_editor()
        visible(b)
        shell.tabs.setCurrentWidget(a)
        visible(a)
        assert a.dark != b.dark
    finally:
        shell.close()
        shell.deleteLater()
        app.processEvents()
        app.setQuitOnLastWindowClosed(quit_on_close)


def test_cached_icons_respect_size_and_colour(monkeypatch):
    app = QApplication.instance() or QApplication([])
    calls = []
    read = Path.read_text

    def count(path, *args, **kw):
        if path.name == "book-open.svg":
            calls.append(path.name)
        return read(path, *args, **kw)

    monkeypatch.setattr(Path, "read_text", count)
    for size in (16, 22):
        for colour in ("#134679", "#678912"):
            QPixmapCache.remove(f"XpeditePdf/icon/{size}/{colour}/book-open")
            a = icon("book-open", colour, size)
            b = icon("book-open", colour, size)
            assert not a.isNull()
            assert a.pixmap(size).toImage() == b.pixmap(size).toImage()
    assert len(calls) == 4
    app.processEvents()
