"""Find pages with the real Windows Qt bridge and compact synthetic cases."""

from sys import getsizeof

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from reportlab.pdfgen.canvas import Canvas

from apps.search_pages import FindPages, PageMatches
from apps.window import Window
from benchmarks.large import make_pdf
from tests.test_create_choice import active, wait
from tests.test_workspace import shell as shell


@pytest.fixture
def win(monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    window = Window()
    window.resize(900, 570)
    window.show()
    yield window
    if app.activeModalWidget():
        app.activeModalWidget().reject()
    window.bridge.stop(discard=True)
    window.hide()
    window.deleteLater()
    QTest.qWait(15)
    assert not errors


def reports(win, tmp_path):
    path = tmp_path / "records.pdf"
    document = Canvas(str(path), pagesize=(420, 270), invariant=True)
    for i in range(6):
        document.setFillColorRGB(i / 10, 0.3, 0.4)
        document.rect(0, 0, 420, 270, stroke=0, fill=1)
        document.setFillColorRGB(1, 1, 1)
        document.setFont("Helvetica", 18)
        document.drawString(24, 190, f"Sheet {i + 1}")
        document.drawString(24, 100, "Report first Report" if i in (1, 2, 4) else "Draft")
        document.showPage()
    document.save()
    win.open_file(path)
    wait(lambda: win.ready)
    win.show_find()
    wait(win.search.hasFocus)
    return path


@pytest.mark.parametrize("continuous", [False, True])
def test_keyboard_reader_editor_and_exact_repeated_query(win, tmp_path, continuous):
    path = reports(win, tmp_path)
    before = path.read_bytes()
    if continuous:
        win.toggle_editor()
        win.toggle_theme()
        win.toggle_flow()
        wait(lambda: win.ready and win.flow is not None)
        win.show_find()
    assert not win.find_pages_button.isEnabled()
    QTest.keyClicks(win.search, "Report")
    assert win.find_pages_button.accessibleName() == "Find pages"
    QTest.keyClick(win.search, Qt.Key.Key_Return)
    wait(lambda: win.ready and not win.busy and win.index == 1)
    assert len(win.canvas.hits) == 2
    win.search.setFocus()
    QTest.keyClick(win.search, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    dialog = active(FindPages)
    assert dialog.summary.text() == "3 matching pages"
    assert list(dialog.matches.pages) == [1, 2, 4]
    assert win.index == 1 and dialog.target == 1
    wait(lambda: dialog.results.hasFocus() and not dialog.preview.pixmap().isNull())
    # A repeated query must not skip the current page when it was chosen explicitly.
    QTest.keyClick(dialog.results, Qt.Key.Key_Return)
    wait(lambda: win.ready and not win.busy and not QApplication.activeModalWidget())
    assert win.index == 1 and len(win.canvas.hits) == 2
    assert win.select_result.isEnabled()
    wait(win.search.hasFocus)
    QTest.keyClick(win.search, Qt.Key.Key_Return)
    wait(lambda: win.ready and not win.busy and win.index == 2)
    win.find_pages_button.click()
    dialog = active(FindPages)
    wait(dialog.results.hasFocus)
    QTest.keyClick(dialog.results, Qt.Key.Key_End)
    assert dialog.target == 4
    wait(lambda: not dialog.preview.pixmap().isNull())
    image = dialog.preview.pixmap().toImage()
    assert image.pixelColor(5, 5).red() == pytest.approx(102, abs=2)
    QTest.keyClick(dialog.results, Qt.Key.Key_Home)
    assert dialog.target == 1
    QTest.keyClick(dialog.results, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
    assert dialog.start.hasFocus()
    dialog.start.setText("6")
    assert not dialog.go.isEnabled() and dialog.model.rowCount() == 0
    dialog.start.setText("4")
    assert dialog.go.isEnabled() and dialog.model.rowCount() == 1 and dialog.target == 4
    QTest.keyClick(dialog.start, Qt.Key.Key_Return)
    wait(lambda: win.ready and not win.busy and win.index == 4)
    assert len(win.canvas.hits) == 2 and win.last_query == "Report"
    win.select_result.click()
    assert win.canvas.text() == "Report"
    assert not win.state["dirty"] and before == path.read_bytes()


def test_double_click_cancel_and_no_result(win, tmp_path):
    reports(win, tmp_path)
    win.search.setText(" Report ")
    win.find_pages_button.click()
    dialog = active(FindPages)
    wait(dialog.results.hasFocus)
    cell = dialog.results.visualRect(dialog.model.index(2, 0)).center()
    QTest.mouseClick(dialog.results.viewport(), Qt.MouseButton.LeftButton, pos=cell)
    QTest.mouseDClick(dialog.results.viewport(), Qt.MouseButton.LeftButton, pos=cell)
    wait(lambda: win.ready and not win.busy and win.index == 4)
    previous = list(win.canvas.hits)
    assert len(previous) == 2
    win.find_pages()
    dialog = active(FindPages)
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert win.index == 4 and win.canvas.hits == previous
    win.search.setText("No such text")
    win.find_pages()
    wait(lambda: not win.busy)
    assert win.index == 4 and not win.canvas.hits
    assert "No matching pages" in win.note.text() and not QApplication.activeModalWidget()


def test_repeated_shortcut_before_and_after_modal_focus_transfer(win, tmp_path):
    reports(win, tmp_path)
    win.search.setText("Report")
    for key, wait_for_focus in (
        (Qt.Key.Key_Return, True),
        (Qt.Key.Key_Return, False),
        (Qt.Key.Key_Enter, True),
    ):
        if wait_for_focus:
            wait(win.search.hasFocus)
        QTest.keyClick(win.search, key, Qt.KeyboardModifier.ControlModifier)
        wait(lambda: not win.busy)
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, FindPages) and win.index == 0
        dialog.reject()


def test_keyboard_search_returns_to_active_workspace(shell, tmp_path):
    win = shell.current()
    reports(win, tmp_path)
    win.search.setText("Report")
    for key, page in ((Qt.Key.Key_Escape, 0), (Qt.Key.Key_Return, 1)):
        QTest.keyClick(win.search, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        dialog = active(FindPages)
        wait(dialog.results.hasFocus)
        QTest.keyClick(dialog.results, key)
        wait(lambda: win.ready and not win.busy and win.index == page)
        # With a document embedded in tabs, focusWidget() on the owner alone
        # can still point at the field while no window receives keyboard input.
        wait(
            lambda: (
                QApplication.activeWindow() is shell and QApplication.focusWidget() is win.search
            )
        )
        assert not QApplication.activeModalWidget()


def test_cancel_while_navigating_then_scan_more_than_one_full_chunk(win, tmp_path):
    path = tmp_path / "many.pdf"
    make_pdf(path, 4100)
    before = path.read_bytes()
    win.open_file(path)
    wait(lambda: win.ready)
    win.show_find()
    win.search.setText("Field")
    win.find_pages()
    assert win.searching and win.busy and win.cancel.isVisible()
    win.goto(4000)
    win.cancel.click()
    wait(lambda: win.ready and not win.busy and win.canvas.data["index"] == 4000)
    assert not win.searching and "cancel" in win.note.text().lower()
    assert not QApplication.activeModalWidget()
    win.find_pages()
    dialog = active(FindPages)
    assert dialog.model.rowCount() == 4100 and dialog.target == 4000
    assert list(dialog.matches.pages) == list(range(4100))
    dialog.cancel.click()
    assert win.index == 4000 and before == path.read_bytes()


def test_no_early_dialog_cancel_final_reply_failure_and_stale_selection(win, tmp_path, monkeypatch):
    reports(win, tmp_path)
    calls = []
    submit = win.bridge.submit

    def capture(action, callback, **opts):
        if action == "find":
            calls.append((callback, opts))
        else:
            submit(action, callback, **opts)

    monkeypatch.setattr(win.bridge, "submit", capture)
    win.search.setText("Report")
    win.find_pages()
    assert calls[-1][1] == dict(
        index=0, direction=1, query="Report", all_pages=True, slice_ms=45, offset=0
    )
    calls[-1][0](dict(pages=[1], total=6, resume=2))
    assert win.busy and win.searching and not QApplication.activeModalWidget()
    assert calls[-1][1]["offset"] == 2
    calls[-1][0](dict(pages=[], total=6, resume=4))
    assert calls[-1][1]["offset"] == 4
    win.cancel_job()
    calls[-1][0](dict(pages=[4], total=6))
    assert not QApplication.activeModalWidget() and not win.busy and not win.searching
    win.find_pages()
    win.bridge.failed.emit("Cancelled by worker")
    assert not win.busy and not win.searching and win.search_row.isEnabled()
    win.find_pages()
    calls[-1][0](dict(pages=[1], total=6))
    dialog = active(FindPages)
    assert dialog.summary.text() == "1 matching page"
    win.search.setText("Draft")
    assert not QApplication.activeModalWidget()
    win.find_pages()
    calls[-1][0](dict(pages=[0, 3, 5], total=6))
    dialog = active(FindPages)
    win.state["revision"] += 1
    dialog.go.click()
    assert not win.busy and not QApplication.activeModalWidget()
    assert "changed" in win.note.text() and win.index == 0


@pytest.mark.parametrize(
    "reply",
    [
        dict(pages=[0], total=5),
        dict(pages=[2, 2], total=6),
        dict(pages=[False], total=6),
        dict(pages=[0], total=6, resume=0),
        dict(pages=[4], total=6, resume=4),
        dict(pages=[6], total=6),
    ],
)
def test_invalid_chunks_raise_without_adding_rows(win, reply):
    win.state = dict(count=6, revision=0)
    matches = PageMatches(win, "Report")
    with pytest.raises(ValueError):
        matches.extend(reply)
    assert not matches.pages


def test_100k_virtual_results_keep_one_compact_array(win, tmp_path):
    win.state = dict(count=100_000, revision=0)
    win.path = tmp_path / "model-only.pdf"
    win.model.refresh(100_000)
    win.model.suspended = True
    query = "<b>Report</b>"
    win.search.setText(query)
    matches = PageMatches(win, query)
    for i in range(0, matches.total, 2048):
        end = min(i + 2048, matches.total)
        resume = dict(resume=end) if end < matches.total else {}
        matches.extend(dict(total=matches.total, pages=list(range(i, end)), **resume))
    assert getsizeof(matches.pages) < 450_000
    matches.show(win)
    dialog = active(FindPages)
    assert dialog.query.textFormat() == Qt.TextFormat.PlainText
    assert dialog.model.pages is matches.pages and dialog.model.rowCount() == 100_000
    assert len(dialog.findChildren(QWidget)) < 75
    QTest.keyClick(dialog.results, Qt.Key.Key_End)
    assert dialog.target == 99_999
    assert dialog.caption.text() == "Page 100,000 of 100,000"
    dialog.start.setText("99998")
    assert dialog.model.rowCount() == 3 and dialog.target == 99_997
    win.model.refresh(100_000)
    assert not QApplication.activeModalWidget()


def test_flow_scroll_during_search_loads_visible_neighbours(win, tmp_path, monkeypatch):
    path = tmp_path / "scroll.pdf"
    make_pdf(path, 120)
    win.open_file(path)
    wait(lambda: win.ready)
    win.toggle_flow()
    wait(lambda: win.ready and bool(win.flow.pages))
    win.show_find()
    win.search.setText("ID000120")
    submit = win.bridge.submit
    requests = []

    def capture(action, callback, **opts):
        if action == "find":
            requests.append((callback, opts))
        else:
            submit(action, callback, **opts)

    monkeypatch.setattr(win.bridge, "submit", capture)
    win.find(1)
    assert requests[0][1]["slice_ms"] == 45
    win.goto(42)
    wait(lambda: win.ready and win.index == 42)
    win.flow.scroll_by(round(win.zoom * 792) - win.flow.viewport().height() // 2)
    requests[-1][0](dict(total=120, resume=12))
    assert requests[-1][1]["slice_ms"] == 12 and requests[-1][1]["offset"] == 12
    wait(
        lambda: (
            len(win.flow.wanted()) >= 2
            and all(i in win.flow.pages and win.flow.pages[i].data for i in win.flow.wanted())
        )
    )
    assert win.searching and win.busy
    QTest.qWait(105)
    requests[-1][0](dict(total=120, resume=24))
    assert requests[-1][1]["slice_ms"] == 45 and requests[-1][1]["offset"] == 24
    win.cancel_job()
    requests[-1][0](dict(total=120, resume=36))
    assert not win.searching and not win.busy and len(requests) == 3


@pytest.mark.parametrize(
    "blocked", [None, "queued", "distant", "cancel", "stationary", "late_cancel", "superseded"]
)
def test_search_scroll_preview_preserves_foreground_work(win, tmp_path, monkeypatch, blocked):
    path = tmp_path / "search-motion.pdf"
    make_pdf(path, 120)
    original = path.read_bytes()
    win.open_file(path)
    wait(lambda: win.ready)
    win.toggle_flow()
    wait(lambda: win.ready and bool(win.flow.pages))
    win.show_find()
    win.search.setText("ID000120")
    wait(lambda: not win.bridge.current and not win.bridge.queue)
    win.cache.pop(win.flow.key_for(1), None)
    calls = []
    submit = win.bridge.submit

    def capture(action, callback, **opts):
        if action in ("find", "prefetch"):
            calls.append((action, callback, opts))
        else:
            submit(action, callback, **opts)

    monkeypatch.setattr(win.bridge, "submit", capture)
    win.find(1)
    if blocked != "stationary":
        win.flow.scroll_by(20)
    assert win.flow.wanted() == [0]
    if blocked == "queued":
        win.bridge.queue[("render",)] = ({"action": "render"}, None)
    if blocked == "distant":
        win.navigation.distant = True
    if blocked == "cancel":
        win.cancel_job()
    calls[0][1](dict(total=120, resume=12))
    win.bridge.queue.pop(("render",), None)
    if blocked in (None, "late_cancel", "superseded"):
        assert [action for action, _, _ in calls] == ["find", "prefetch", "find"]
        _, store, options = calls[1]
        assert options["index"] == 1
        if blocked:
            if blocked == "late_cancel":
                win.cancel_job()
            else:
                win.navigation.pause()
            store(dict(win.canvas.data, index=1))
            assert win.flow.key_for(1) not in win.cache
        else:
            submit("prefetch", store, **options)
            wait(lambda: win.flow.key_for(1) in win.cache)
            assert win.cache[win.flow.key_for(1)]["index"] == 1
        assert win.index == 0 and win.canvas.data["index"] == 0
    else:
        assert [action for action, _, _ in calls] == ["find"] * (1 if blocked == "cancel" else 2)
    if win.searching:
        if not win.stop_search:
            win.cancel_job()
        calls[-1][1](dict(total=120, resume=24))
    assert not win.searching and not win.busy
    assert path.read_bytes() == original
