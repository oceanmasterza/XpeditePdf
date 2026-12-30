"""PDF-only page selection, no real file pickers or workers."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QRect, Qt, QTimer
from PySide6.QtGui import QAccessible, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from apps.extract_choice import ExtractChoice
from apps.theme import style
from apps.window import Window


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    if (
        app.platformName() == "offscreen"
        and os.name == "nt"
        and "Segoe UI" not in QFontDatabase.families()
    ):
        for font in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
            assert (
                QFontDatabase.addApplicationFont(
                    str(Path(os.environ["SystemRoot"]) / "Fonts" / font)
                )
                >= 0
            )
    return app


def parent(count=5, dark=False, index=3):
    view = QWidget()
    view.state = {"count": count, "revision": 2}
    view.model = SimpleNamespace(epoch=2)
    view.index = min(count - 1, index)
    view.path = Path("Example.pdf")
    view.dark = dark
    view.busy = False
    view.bridge = SimpleNamespace(dead=False)
    style(view, dark)
    return view


def ensure_visible(widget):
    assert widget.isVisible()
    assert widget.rect().width() > 0 and widget.rect().height() > 0
    if widget.hasHeightForWidth():
        assert widget.height() >= widget.heightForWidth(widget.width()), widget.text()


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("count", [1, 5, 100000])
@pytest.mark.parametrize("width", [356, 484])
def test_visible_range_and_accessible_controls(app, dark, count, width):
    owner = parent(count, dark)
    d = ExtractChoice(owner)
    d.resize(width, d.sizeHint().height())
    d.show()
    try:
        app.processEvents()
        assert d.first.text() == "1" and d.last.text() == str(count)
        assert d.width() <= width and d.height() < 412
        assert d.diagram.chosen == (1, count)
        assert d.status.text() == f"{count:,} {'page' if count == 1 else 'pages'} selected"
        assert "cannot redact" in d.warning.text()
        assert "metadata from excluded pages" in d.detail.text()
        for control, name in (
            (d.first, "First page"),
            (d.last, "Last page"),
            (d.current, "Current page"),
            (d.all_pages, "All pages"),
            (d.go, "Choose file…"),
        ):
            accessible = QAccessible.queryAccessibleInterface(control)
            assert accessible.text(QAccessible.Text.Name) == name
            assert control.focusPolicy() & Qt.FocusPolicy.TabFocus
        for contents in ("", "100000000000", "x", "1"):
            d.first.setText(contents)
            app.processEvents()
            for widget in (d.status, d.warning, d.detail, d.cancel, d.go):
                ensure_visible(widget)
            assert d.width() <= width and d.height() < 412
            assert not d.grab().isNull()
    finally:
        d.reject()
        owner.close()


@pytest.mark.parametrize("dark", [False, True])
def test_compact_screen_keeps_warning_visible(app, dark):
    owner = parent(100000, dark, index=99999)
    owner.screen = lambda: SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 360, 390))
    dialog = ExtractChoice(owner)
    dialog.show()
    try:
        dialog.set_pages(100000, 1)
        app.processEvents()
        assert not dialog.diagram.isVisible() and not dialog.go.isEnabled()
        assert dialog.width() <= 336 and dialog.height() <= 340
        for widget in (dialog.status, dialog.warning, dialog.detail, dialog.cancel, dialog.go):
            ensure_visible(widget)
    finally:
        dialog.reject()
        owner.close()


def test_keyboard_precise_range_and_enter(app):
    owner = parent()
    dialog = ExtractChoice(owner)
    dialog.show()
    app.processEvents()
    assert dialog.first.hasFocus()
    QTest.keyClicks(dialog.first, "2")
    QTest.keyClick(dialog.first, Qt.Key.Key_Tab)
    assert dialog.last.hasFocus()
    dialog.last.selectAll()
    QTest.keyClicks(dialog.last, "4")
    assert dialog.status.text() == "3 pages selected"
    assert dialog.diagram.chosen == (2, 4)
    QTest.keyClick(dialog.last, Qt.Key.Key_Return)
    assert dialog.result() == QDialog.DialogCode.Accepted and dialog.selection == dict(
        first=1, last=4
    )
    owner.close()


def test_keyboard_presets_and_escape(app):
    owner = parent(100000, index=47322)
    dialog = ExtractChoice(owner)
    dialog.show()
    app.processEvents()
    QTest.keyClick(dialog, Qt.Key.Key_C, Qt.KeyboardModifier.AltModifier)
    QTest.qWait(140)
    assert dialog.status.text() == "1 page selected"
    assert dialog.interval() == (47323, 47323)
    QTest.keyClick(dialog, Qt.Key.Key_A, Qt.KeyboardModifier.AltModifier)
    QTest.qWait(140)
    assert dialog.interval() == (1, 100000)
    assert dialog.status.text() == "100,000 pages selected"
    QTest.keyClick(dialog, Qt.Key.Key_L, Qt.KeyboardModifier.AltModifier)
    assert dialog.last.hasFocus()
    QTest.keyClick(dialog, Qt.Key.Key_F, Qt.KeyboardModifier.AltModifier)
    assert dialog.first.hasFocus()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible() and dialog.result() == QDialog.DialogCode.Rejected
    assert dialog.selection is None
    owner.close()


@pytest.mark.parametrize(
    "first,last",
    [
        ("", "4"),
        ("2", ""),
        ("0", "2"),
        ("3", "2"),
        ("1", "6"),
        ("-1", "1"),
        ("1.5", "4"),
        ("2,3", "4"),
        ("999999999999", "5"),
        ("1", "0"),
    ],
)
def test_invalid_range_no_clamping_or_default_accept(app, first, last):
    owner = parent()
    dialog = ExtractChoice(owner)
    dialog.show()
    dialog.first.setText(first)
    dialog.last.setText(last)
    app.processEvents()
    assert not dialog.go.isEnabled() and dialog.diagram.chosen is None
    QTest.keyClick(dialog.first, Qt.Key.Key_Return)
    dialog.accept()
    assert dialog.isVisible() and dialog.selection is None
    assert (dialog.first.text(), dialog.last.text()) == (first, last)
    QTest.mouseClick(dialog.current, Qt.MouseButton.LeftButton)
    assert dialog.interval() == (4, 4) and dialog.go.isEnabled()
    QTest.mouseClick(dialog.go, Qt.MouseButton.LeftButton)
    assert dialog.selection == dict(first=3, last=4)
    owner.close()


@pytest.mark.parametrize(
    "choice", ["accept", "cancel", "picker_cancel", "picker_change", "stale", "busy", "dead"]
)
def test_pdf_only_dispatch(app, choice):
    owner = parent()
    calls = []

    def destination(fmt, tag):
        calls.append((fmt, tag))
        if choice == "picker_change":
            owner.state["revision"] += 1
        return "" if choice == "picker_cancel" else "New.pdf"

    owner.output_path = destination
    owner.page_range = lambda: pytest.fail("PDF used the old consecutive prompts")
    owner.job = lambda op, _callback, _message, **options: calls.append((op, options))
    owner.notify = calls.append

    def decide():
        dialog = app.activeModalWidget()
        if choice == "cancel":
            QTest.keyClick(dialog, Qt.Key.Key_Escape)
            return
        if choice == "stale":
            owner.model.epoch += 1
        if choice == "busy":
            owner.busy = True
        if choice == "dead":
            owner.bridge.dead = True
        dialog.set_pages(2, 4)
        QTest.mouseClick(dialog.go, Qt.MouseButton.LeftButton)

    QTimer.singleShot(0, decide)
    Window.export_as(owner, "pdf")
    if choice == "accept":
        assert calls == [
            ("pdf", "export"),
            ("export", dict(fmt="pdf", path="New.pdf", first=1, last=4)),
        ]
    elif choice == "cancel":
        assert not calls
    elif choice == "picker_change":
        assert calls == [("pdf", "export"), "The document changed. Choose the pages again."]
    elif choice == "picker_cancel":
        assert calls == [("pdf", "export")]
    else:
        assert calls == ["The document changed. Choose the pages again."]
    # Simulate returning to the main loop after exec(). Keep this test's
    # callbacks and pending dialog destruction out of the next Qt style reset.
    owner.close()
    owner.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("fmt", ["png", "jpeg", "webp", "tiff", "txt", "json"])
def test_other_format_routes_unchanged(app, fmt):
    owner = parent()
    calls = []

    def pages():
        calls.append("range")
        return dict(first=1, last=4)

    owner.page_range = pages
    owner.output_path = lambda fmt, tag: f"Example.{fmt}"
    owner.job = lambda op, _callback, _message, **options: calls.append(options)
    Window.export_as(owner, fmt)
    image = fmt in ("png", "jpeg", "webp")
    assert calls == ([] if image else ["range"]) + [
        dict(fmt=fmt, path=f"Example.{fmt}", first=3 if image else 1, last=4)
    ]
    owner.close()
