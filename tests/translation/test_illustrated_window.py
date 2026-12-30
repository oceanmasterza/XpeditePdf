"""Exercise the real Reader, document worker and optional local en-es pack."""

import base64
import io
import re
import time

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog

from apps import review_translation
from apps.window import Window
from core.translation import available


@pytest.fixture
def reader(tmp_path, source, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    if not available("en-es"):
        pytest.skip("Install the optional en-es pack")
    app = QApplication.instance() or QApplication([])
    original = source.read_bytes()
    win = Window()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)

    def wait():
        deadline = time.monotonic() + 40
        while win.busy or not win.ready:
            assert not win.bridge.dead and not errors, errors
            assert time.monotonic() < deadline, win.note.toolTip()
            QTest.qWait(12)
        assert not errors, errors

    try:
        win.show()
        win.open_file(source)
        wait()
        assert win.translate.isEnabled()
        yield win, wait
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()
    assert not errors and source.read_bytes() == original


def choose(monkeypatch, win, path=None, bounds=None, *, stale=False):
    choices = []
    suggestions = []
    numbers = iter(bounds or ())
    selected = bool(win.canvas.selected)

    def item(_window, _title, _prompt, items, *_):
        choices.append(items)
        return items[2 if len(choices) == 2 and path else 0], True

    def save(_window, _title, suggestion, *_args, **_kwargs):
        suggestions.append(suggestion)
        if stale:
            win.canvas.reset()
        return str(path), "HTML"

    monkeypatch.setattr(QInputDialog, "getItem", item)
    monkeypatch.setattr(QInputDialog, "getInt", lambda *_: (next(numbers), True))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    win.translate.click()
    assert len(choices) == 2 and next(numbers, None) is None
    assert choices[0][0] == "English to Spanish"
    assert choices[1] == [
        "Selected text" if selected else "Current page",
        "Page range or whole document to bilingual HTML",
        "Bilingual HTML with page images",
        "Glossary for this document…",
    ]
    assert suggestions == ([str(win.path.with_suffix("")) + " - illustrated.html"] if path else [])
    if stale:
        assert (
            not win.busy and win.note.toolTip() == "The page or selection changed. Translate again."
        )
        return
    assert win.busy and win.note.toolTip() == "Translating…"
    assert win.cancel.isVisible() and not win.translate.isEnabled()


def snapshot(win):
    return (
        win.path,
        win.index,
        win.zoom,
        win.model.epoch,
        win.state.copy(),
        win.canvas.data["image"].cacheKey(),
        win.canvas.text(),
    )


def check_output(path, numbers):
    html = path.read_text(encoding="utf-8")
    sections = re.findall(r"<section>(.*?)</section>", html, re.S)
    for section, number in zip(sections, numbers, strict=True):
        assert f"<h2>Page {number}</h2>" in section
        assert "The library is open today." in section and "biblioteca" in section.casefold()
        (png,) = re.findall(r'<img\b[^>]*src="data:image/png;base64,([^"]+)"', section)
        with Image.open(io.BytesIO(base64.b64decode(png, validate=True))) as image:
            image.load()
            assert image.format == "PNG" and image.mode == "RGB"
            if number == 2:
                # Page two was rotated only in the active editing session.
                assert image.size == (1584, 1224)
                red, green, blue = image.getpixel((940, 320))
                assert green > 100 and red < 25 and blue < 25
            else:
                assert image.size == (1224, 1584)


def test_illustrated_range_and_whole_document_use_the_working_revision(
    reader, tmp_path, monkeypatch
):
    win, wait = reader
    win.goto(1)
    wait()
    win.edit("rotate", angle=90)
    wait()
    assert win.canvas.data["rotation"] == 90 and win.state["dirty"]
    win.canvas.selected = [w for w in win.canvas.data["words"] if w[4] == "library"]
    assert win.canvas.text() == "library"
    before = snapshot(win)
    recovery = tmp_path / "PDFToRuleThemAll/Recovery"
    (journal,) = recovery.glob("*.dpapi")
    protected = journal.read_bytes()
    jobs, progress = [], []
    submit = win.bridge.submit

    def record(action, callback, **kwargs):
        if action == "bilingual":
            jobs.append(kwargs)
        submit(action, callback, **kwargs)

    monkeypatch.setattr(win.bridge, "submit", record)
    win.bridge.progress.connect(lambda n, total: progress.append((n, total)))
    for first, last in [(2, 3), (1, 3)]:
        target = tmp_path / f"Review {first}–{last}.html"
        choose(monkeypatch, win, target, (first, last))
        assert jobs.pop() == dict(
            path=str(target), first=first - 1, last=last, pair="en-es", illustrated=True
        )
        wait()
        assert win.note.toolTip() == "Exported " + str(target)
        count = last - first + 1
        assert progress == [(n, count) for n in range(1, count + 1)]
        progress.clear()
        check_output(target, range(first, last + 1))
        assert snapshot(win) == before and journal.read_bytes() == protected
    win.edit("undo")
    wait()
    assert not win.state["dirty"] and not journal.exists()


def test_cancel_illustrated_and_reject_stale_text_result(reader, tmp_path, monkeypatch):
    win, wait = reader
    before = snapshot(win)
    target = tmp_path / "cancelled.html"
    choose(monkeypatch, win, target, (1, 3))
    win.cancel.click()
    assert win.note.toolTip() == "Cancelling…"
    wait()
    assert "cancel" in win.note.toolTip().casefold()
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))
    assert snapshot(win) == before and win.translate.isEnabled()

    # A delayed single-selection translation must never replace the review
    # for a new selection after a cancelled export.
    shown = []
    monkeypatch.setattr(review_translation, "show", lambda *args: shown.append(args))
    win.canvas.selected = [w for w in win.canvas.data["words"] if w[4] == "library"]
    assert win.canvas.text() == "library"
    choose(monkeypatch, win)
    win.canvas.selected = []
    wait()
    assert not shown and win.note.toolTip() == "The page or selection changed. Translate again."
    assert snapshot(win) == before and not target.exists()


def test_selection_changed_in_picker_cannot_start_an_illustrated_job(reader, tmp_path, monkeypatch):
    win, _ = reader
    target = tmp_path / "stale.html"
    jobs = []
    monkeypatch.setattr(win, "job", lambda *a, **kw: jobs.append((a, kw)))
    before = snapshot(win)
    win.canvas.selected = [win.canvas.data["words"][0]]
    choose(monkeypatch, win, target, (1, 3), stale=True)
    assert not jobs and not target.exists() and snapshot(win) == before
