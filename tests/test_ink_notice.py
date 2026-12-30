"""Page-local warnings through actual tab, flow and single-page controllers."""

import os
from pathlib import Path

import pymupdf as pdf
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAccessible, QImage
from PySide6.QtTest import QTest

from apps.bridge import Bridge
from apps.window import Window
from apps.workspace import Workspace
from tests.test_desktop import click, wait
from tests.test_ink import _ticket
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app

MESSAGE = "Nonprinting ink may be visible. Check this page in another viewer."


@pytest.fixture
def reader(app, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    requests = {}

    def submit(bridge, action, callback, **options):
        if action == "open":
            callback(
                dict(count=5, revision=0, dirty=False, reason="", can_copy=True, can_print=True)
            )
        elif action in ("render", "prefetch", "thumb"):
            requests[bridge, action, options["index"]] = callback
        else:
            pytest.fail(f"Unexpected job {action}")

    def reply(doc, index, action="render"):
        return requests.pop((doc.bridge, action, index))

    monkeypatch.setattr(Bridge, "submit", submit)
    shell = Workspace()
    shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    shell.resize(900, 590)
    shell.show()
    (doc,) = shell.open_paths([tmp_path / "Dispatch ticket.pdf"])
    app.processEvents()
    yield shell, doc, reply
    for tab in shell.documents():
        assert tab.bridge.worker is None
        tab.busy = False
        tab.state["dirty"] = False
    shell.close()
    shell.deleteLater()
    QTest.qWait(5)


def _page(index, *, warning=False, size=(460, 250)):
    image = QImage(*size, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.white)
    data = dict(image=image, size=list(size), index=index, words=[])
    if warning:
        data["ink_warning"] = True
    return data


def test_latest_page_only_and_cached_return(reader, app):
    _, doc, reply = reader
    reply(doc, 0)(_page(0))
    doc.navigation.preload(1)
    reply(doc, 1, "prefetch")(_page(1, warning=True))
    assert doc.ink_notice is None
    doc.goto(1)
    app.processEvents()
    notice = doc.ink_notice
    assert notice.isVisible() and notice.text().startswith("Page 2 ")
    assert MESSAGE in notice.text() and notice.textFormat() == Qt.TextFormat.PlainText
    interface = QAccessible.queryAccessibleInterface(notice)
    assert interface.text(QAccessible.Text.Name) == notice.text()
    doc.canvas.selected = [[1, 2, 30, 18, "Ticket"]]
    doc.canvas.selection.emit()
    doc.switch.click()
    assert doc.editor and doc.replace.isEnabled() and notice.isVisible()
    doc.notify("Other warnings stay visible.")
    doc.controls()
    assert notice.isVisible() and doc.note.text() == "Other warnings stay visible."
    doc.goto(2)
    assert not doc.ready and notice.isHidden()
    delayed = reply(doc, 2)
    doc.goto(3)
    reply(doc, 3)(_page(3))
    delayed(_page(2, warning=True))
    assert doc.index == 3 and notice.isHidden()
    doc.goto(1)
    assert doc.ready and notice.isVisible()
    doc.goto(0)
    assert doc.ready and notice.isHidden() and not notice.accessibleName()


def test_same_key_new_epoch_and_inactive_tab(reader, app):
    shell, first, reply = reader
    old = reply(first, 0)
    first.revision(dict(first.state), preserve=False)
    old(_page(0, warning=True))
    assert not first.ready and first.ink_notice is None
    (second,) = shell.open_paths(["Another tab.pdf"])
    reply(second, 0)(_page(0))
    reply(first, 0)(_page(0, warning=True))
    app.processEvents()
    assert shell.current() is second and second.ink_notice is None
    assert not first.ink_notice.isVisible()
    shell.tabs.setCurrentWidget(first)
    assert first.ink_notice.isVisible()
    shell.tabs.setCurrentWidget(second)
    assert not first.ink_notice.isVisible() and second.ink_notice is None


def test_polite_announcement_only_when_the_warning_changes(reader, monkeypatch):
    _, doc, reply = reader
    spoken = []
    monkeypatch.setattr(QAccessible, "isActive", lambda: True)
    monkeypatch.setattr(
        QAccessible,
        "updateAccessibility",
        lambda event: spoken.append((event.politeness(), event.message())),
    )
    reply(doc, 0)(_page(0, warning=True))
    doc.controls()
    doc.switch.click()
    polite = QAccessible.AnnouncementPoliteness.Polite
    assert spoken == [(polite, doc.ink_notice.text())]
    doc.goto(1)
    reply(doc, 1)(_page(1, warning=True))
    assert len(spoken) == 2 and spoken[-1] == (polite, doc.ink_notice.text())
    assert spoken[-1][1].startswith("Page 2 ")


def test_continuous_neighbour_and_scroll_back(reader, app):
    _, doc, reply = reader
    reply(doc, 0)(_page(0))
    doc.toggle_flow()
    flow = doc.flow
    flow.fill()
    reply(doc, 1, "prefetch")(_page(1, warning=True))
    assert 1 in flow.pages and doc.index == 0 and doc.ink_notice is None
    flow.move_to(flow.geometry_map.top(1))
    app.processEvents()
    assert doc.index == 1 and doc.ink_notice.isVisible()
    flow.move_to(0)
    app.processEvents()
    assert doc.index == 0 and doc.ink_notice.isHidden()
    flow.activate(1)
    assert doc.index == 1 and doc.ink_notice.isVisible()
    doc.toggle_flow()
    assert doc.flow is None and doc.ink_notice.isVisible()


@pytest.mark.parametrize("continuous", [False, True])
def test_page_up_reaches_bottom_when_notice_resizes_view(reader, continuous):
    _, doc, reply = reader
    reply(doc, 0)(_page(0, size=(520, 810)))
    if continuous:
        doc.toggle_flow()
    doc.goto(2)
    reply(doc, 2)(_page(2, size=(520, 810)))
    for index in (1, 0):
        doc.turn(-1)
        if index:
            reply(doc, 1)(_page(1, warning=True, size=(520, 810)))
        QTest.qWait(10)
        assert doc.ready and doc.index == index
        assert doc.ink_notice.isVisible() == bool(index)
        assert doc.canvas.geometry().bottom() == doc.paper.viewport().rect().bottom()


def test_scroll_to_end_of_document_with_warning_on_last_page(reader):
    _, doc, reply = reader
    reply(doc, 0)(_page(0, size=(520, 810)))
    doc.toggle_flow()
    bar = doc.flow.verticalScrollBar()
    bar.setValue(bar.maximum())
    reply(doc, 4)(_page(4, warning=True, size=(520, 810)))
    QTest.qWait(10)
    assert doc.index == 4 and bar.value() == bar.maximum()
    assert doc.canvas.geometry().bottom() == doc.paper.viewport().rect().bottom()


@pytest.mark.parametrize("dark", [False, True])
def test_minimum_layout_theme_and_access(reader, app, dark):
    shell, doc, reply = reader
    shell.resize(900, 550)
    with pdf.open(stream=_ticket(True)) as source:
        pix = source[0].get_pixmap(matrix=pdf.Matrix(2, 2))
        image = QImage(
            pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
        ).copy()
    reply(doc, 0)(_page(0, warning=True, size=(260, 130)) | dict(image=image))
    if dark:
        doc.toggle_theme()
    for editor in (False, True):
        if editor:
            doc.switch.click()
            doc.show_find()
        QTest.qWait(20)
        notice = doc.ink_notice
        assert doc.editor == editor and doc.dark == dark
        assert notice.isVisible() and notice.width() == doc.width() <= shell.width()
        assert notice.fontMetrics().horizontalAdvance(notice.text()) + 30 <= notice.width()
        assert notice.height() >= notice.fontMetrics().height() + 10
        assert doc.paper.viewport().height() > doc.canvas.height()
        assert doc.paper.geometry().top() > notice.geometry().bottom()
        assert doc.note.isVisible() and doc.details.text() == "Original preserved"
        assert doc.comments.isVisible() and doc.comments.isEnabled()
        assert doc.open_button.isEnabled() and doc.next.isEnabled()
        if editor:
            assert doc.search_row.geometry().bottom() < notice.geometry().top()
            assert doc.edit_tools.isVisible() and doc.scan_button.isEnabled()
        if folder := os.environ.get("INK_NOTICE_CAPTURE"):
            name = f"ink-{'dark' if dark else 'light'}-{'editor' if editor else 'reader'}.png"
            assert shell.grab().save(str(Path(folder) / name))


def test_real_worker_warning_and_handoff_in_both_themes(app, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Dispatch tickets.pdf"
    with pdf.open() as pair:
        for spot in (True, False):
            with pdf.open(stream=_ticket(spot)) as ticket:
                pair.insert_pdf(ticket)
        pair.save(path)
    original = path.read_bytes()
    win = Window()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.resize(900, 550)
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)

    def check_page(index):
        wait(
            lambda: errors or win.bridge.dead or (win.ready and not win.busy and win.index == index)
        )
        assert not errors and not win.bridge.dead, errors
        assert win.canvas.data["index"] == index
        assert win.ink_notice.isVisible() == (index == 0)
        if index == 0:
            assert win.canvas.data["ink_warning"] is True
            assert MESSAGE in win.ink_notice.text()
        else:
            assert "ink_warning" not in win.canvas.data

    try:
        win.show()
        win.open_file(path)
        check_page(0)
        worker = win.bridge.worker
        state = win.state.copy()
        for dark in (False, True):
            if dark:
                click(win.theme)
            assert win.dark == dark and not win.editor
            check_page(0)
            x, y, r, b, *_ = next(w for w in win.canvas.data["words"] if w[4] == "Ticket")
            point = QPoint(round((x + r) * win.zoom / 2), round((y + b) * win.zoom / 2))
            QTest.mouseClick(win.canvas, Qt.MouseButton.LeftButton, pos=point)
            assert win.canvas.text() == "Ticket" and win.highlight.isEnabled()
            click(win.switch)
            assert win.editor and win.replace.isEnabled() and win.canvas.text() == "Ticket"
            check_page(0)
            if folder := os.environ.get("INK_NOTICE_CAPTURE"):
                wait(lambda: len(win.model.cache) == 2)
                name = f"ink-worker-{'dark' if dark else 'light'}.png"
                assert win.grab().save(str(Path(folder) / name))
            click(win.next)
            check_page(1)
            assert win.editor and win.rotate.isEnabled()
            click(win.prev)
            check_page(0)
            click(win.switch)
            check_page(0)
            assert not win.editor and win.state == state
            assert win.bridge.worker is worker and worker.proc.is_alive()
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()
    assert path.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))
