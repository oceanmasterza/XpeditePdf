"""Blank and repeat review through the Editor, for both live and delayed jobs."""

import os
from pathlib import Path
from weakref import ref

import pymupdf as pdf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.bridge import Bridge
from apps.page_review import Report, _trim
from apps.review_rows import PreparedReview, ReviewRows
from core.review_rows import EMPTY, PAIR, WHITE
from tests.test_desktop import wait
from tests.test_ink_notice import _page
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def capture(dialog, name):
    if folder := os.getenv("PDF_TEST_REVIEW"):
        dialog.grab().save(str(Path(folder) / f"review-{name}.png"))


@pytest.mark.parametrize("dark", [False, True])
def test_edits_reopen_compare_and_keyboard(shell, tmp_path, dark):
    source = tmp_path / "Issue 3.pdf"
    with pdf.open() as doc:
        for heading in ("Survey", None, "Field notes"):
            page = doc.new_page(width=320, height=440)
            if heading:
                page.draw_rect((0, 0, 320, 120), fill=(0.15, 0.37, 0.5), color=None)
                page.insert_text((30, 75), heading, fontsize=25, color=(1, 1, 1))
                page.insert_text((30, 170), "DATE     29 DECEMBER 2026", fontsize=12)
                page.draw_rect((30, 198, 290, 202), fill=(0.16, 0.65, 0.61), color=None)
        doc.save(source)
    original = source.read_bytes()
    (win,) = shell.open_paths(source)
    ready(win)
    win.switch.click()
    if dark:
        win.toggle_theme()
    win.goto(2)
    ready(win)
    win.edit("duplicate")
    ready(win)
    assert win.state["dirty"] and win.state["count"] == 4
    state = win.state.copy()
    win.review_pages()
    wait(lambda: win.review_dialog is not None)
    dialog = win.review_dialog
    wait(lambda: not dialog.panels[0].pixmap().isNull())
    assert dialog.isVisible() and dialog.table.hasFocus()
    assert not dialog.earlier.isEnabled() and not dialog.panels[1].isVisible()
    report = win.page_report
    assert list(report.rows) == [(1, "empty", -1), (3, "repeat", 2)]
    capture(dialog, f"{dark}-blank")
    dialog.resize(861, 472)
    QTest.keyClick(dialog.table, Qt.Key.Key_Down)
    wait(lambda: all(not p.pixmap().isNull() for p in dialog.panels))
    assert report.selected == 1 and dialog.earlier.isEnabled()
    assert dialog.panels[0].pixmap().toImage() == dialog.panels[1].pixmap().toImage()
    assert dialog.table.horizontalScrollBar().maximum() == 0
    capture(dialog, f"{dark}-paired")
    QTest.keyClick(dialog.table, Qt.Key.Key_Tab)
    assert dialog.go.hasFocus()
    QTest.keyClick(dialog.go, Qt.Key.Key_Tab)
    assert dialog.earlier.hasFocus()
    QTest.keyClick(dialog.earlier, Qt.Key.Key_Space)
    ready(win)
    assert win.review_dialog is None and win.index == 2 and win.state == state
    win.review_pages()
    assert win.page_report is report and win.review_dialog.table.currentIndex().row() == 1
    QTest.keyClick(win.review_dialog.table, Qt.Key.Key_Return)
    ready(win)
    assert win.index == 3 and win.state == state
    win.edit("undo")
    ready(win)
    assert win.page_report is None and win.state["count"] == 3
    assert not win.state["dirty"] and source.read_bytes() == original


def result(total=5, revision=0, rows=None, skipped=0, extra=0):
    if rows is None:
        rows = [(1, EMPTY), (2, WHITE), (4, 0)]
    raw = b"".join(PAIR.pack(*row) for row in rows)
    return PreparedReview(total, revision, skipped, extra, ReviewRows(raw))


@pytest.mark.parametrize("data", [None, {}, {"rows": []}, result(total=6), result(revision=2)])
def test_unprepared_or_stale_result(data):
    with pytest.raises(ValueError):
        Report.read((5, 0), data)


@pytest.fixture
def queued(reader, monkeypatch):
    shell, win, reply = reader
    reply(win, 0)(_page(0))
    win.switch.click()
    sent = []

    def receive(bridge, action, callback, **args):
        sent.append((action, callback, args))

    monkeypatch.setattr(Bridge, "submit", receive)
    return shell, win, sent


def test_guard_cancel_and_stale_results(queued, monkeypatch):
    _, win, sent = queued
    win.switch.click()
    win.review_pages()
    assert not sent
    win.switch.click()
    win.state["can_copy"] = False
    win.review_pages()
    assert not sent
    win.state["can_copy"] = True
    win.review_pages()
    win.review_pages()
    assert len(sent) == 1 and win.busy and sent[0][0] == "page_review"
    cancel = []
    monkeypatch.setattr(win.bridge, "interrupt", lambda: cancel.append(True))
    win.cancel_job()
    sent.pop()[1](result())
    assert cancel and not win.busy and "cancelled" in win.note.text()
    assert win.review_dialog is win.page_report is None
    win.review_pages()
    sent.pop()[1](result(revision=1))
    assert "Incomplete" in win.note.text() and win.page_report is None
    win.review_pages()
    win.open_generation += 1
    sent.pop()[1](result())
    assert win.review_dialog is win.page_report is None


@pytest.mark.parametrize("evict", [False, True])
def test_hidden_review_is_evictable_before_activation(queued, evict, monkeypatch):
    shell, win, sent = queued
    win.review_pages()
    receive = sent.pop()[1]
    next_tab = shell._add(False)
    shell.tabs.setCurrentWidget(next_tab)
    receive(result())
    assert win in shell._dialogs and win.page_report and win.review_dialog is None
    previous = ref(win.page_report)
    if evict:
        monkeypatch.setattr("apps.page_review.CACHE_BYTES", 24)
        next_tab.page_report = Report.read((5, 0), result())
        _trim(next_tab)
        assert win.page_report is None and previous() is None
        assert next_tab.page_report is not None
    shell.tabs.setCurrentWidget(win)
    wait(lambda: win not in shell._dialogs)
    if evict:
        assert win.review_dialog is None and "expired" in win.note.text()
        win.review_pages()
        assert sent[-1][0] == "page_review"
    else:
        assert win.review_dialog and win.page_report is previous()
        win.review_dialog.reject()


def test_visible_report_gets_priority_over_newer_background_rows(queued, monkeypatch):
    shell, win, sent = queued
    monkeypatch.setattr("apps.page_review.CACHE_BYTES", 48)
    earlier = shell._add(False)
    later = shell._add(False)
    shell.tabs.setCurrentWidget(win)
    win.review_pages()
    sent.pop()[1](result())
    earlier.page_report = Report.read((5, 0), result())
    later.page_report = Report.read((5, 0), result())
    _trim(later)
    assert win.page_report and later.page_report and earlier.page_report is None
    win.review_dialog.reject()


def test_preview_order_tabs_and_closed_requests(queued):
    shell, win, sent = queued
    win.review_pages()
    sent.pop()[1](result())
    view = win.review_dialog
    wait(lambda: bool(sent))
    name, late, _ = sent.pop()
    assert name == "slide"
    QTest.keyClick(view.table, Qt.Key.Key_End)
    wait(lambda: bool(sent))
    image = QImage(20, 35, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.blue)
    late(dict(index=1, revision=0, image=image))
    assert view.panels[0].pixmap().isNull()
    name, display, opts = sent.pop()
    assert name == "slide" and opts["index"] == 4
    display({"error": "read interrupted"})
    assert view.panels[0].text() == "Preview unavailable"
    name, second, opts = sent.pop()
    assert name == "slide" and opts["index"] == 0
    shell.tabs.setCurrentWidget(shell._add(False))
    assert win.review_dialog is None
    QTest.qWait(20)
    second(dict(index=0, revision=0, image=image))
    assert win.index == 0
    shell.tabs.setCurrentWidget(win)
    win.review_pages()
    assert win.review_dialog is not None
    win.state["revision"] += 1
    win.review_dialog.accept()
    assert win.index == 0 and win.review_dialog is None


def test_large_virtual_report(queued):
    _, win, sent = queued
    win.state["count"] = 100_000
    win.review_pages()
    data = result(total=100_000, rows=((n, EMPTY) for n in range(92_000)), extra=0, skipped=8_000)
    sent.pop()[1](data)
    view = win.review_dialog
    assert view.model.rowCount() == 92_000
    assert "92,000" in view.summary.text() and "8,000 skipped" in view.summary.text()
    QTest.keyClick(view.table, Qt.Key.Key_End)
    assert view.table.currentIndex().row() == 91_999
    capture(view, "large")
    view.reject()
    assert win.review_dialog is None and not win.busy


@pytest.mark.parametrize("skipped", [0, 5])
def test_no_suggestions(queued, skipped):
    _, win, sent = queued
    win.review_pages()
    sent.pop()[1](result(rows=[], skipped=skipped))
    view = win.review_dialog
    assert ("No pages assessed" if skipped else "No candidates") in view.summary.text()
    capture(view, f"none-{skipped}")
    assert QApplication.activeModalWidget() is view
    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert win.review_dialog is None and not sent


@pytest.mark.parametrize("closed", [False, True])
def test_review_during_model_reset(queued, closed):
    _, win, sent = queued
    win.review_pages()
    sent.pop()[1](result())
    dialog = win.review_dialog
    wait(lambda: bool(sent))
    _, old, _ = sent.pop()
    if closed:
        dialog.reject()
    win.revision(dict(win.state, revision=1), False)
    assert win.review_dialog is win.page_report is None
    assert not win.ready
    old({"error": "too late"})
    name, render, _ = sent.pop()
    assert name == "render"
    render(_page(0))
    assert win.ready and win.index == 0


def test_cancel_worker_mid_review(shell, tmp_path):
    path = tmp_path / "Repeated proofs.pdf"
    with pdf.open() as doc:
        for _ in range(300):
            doc.new_page().insert_text((55, 65), "Field notes")
        doc.save(path)
    original = path.read_bytes()
    (win,) = shell.open_paths(path)
    ready(win)
    win.switch.click()
    progress = []

    def observe(done, total):
        if total == 300 and win.busy and not win.cancelling:
            progress.append(done)
            if done > 0:
                win.cancel_job()

    win.bridge.progress.connect(observe)
    win.review_pages()
    ready(win)
    win.bridge.progress.disconnect(observe)
    assert progress[0] == 0 < progress[-1] < 300
    assert win.review_dialog is win.page_report is None
    assert "cancel" in win.note.text().lower() and not win.state["dirty"]
    win.goto(299)
    ready(win)
    assert win.index == 299 and path.read_bytes() == original
