"""A real worker per open document, with independent editing and close decisions."""

from pathlib import Path

import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from apps.workspace import Workspace
from tests.test_desktop import click, wait


@pytest.fixture
def shell(monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Cancel)
    win = Workspace()
    win.show()
    win.activateWindow()
    QTest.qWait(75)
    yield win
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    for top in app.topLevelWidgets():
        if isinstance(top, Workspace):
            for doc in top.documents():
                doc.bridge.stop(discard=True)
                doc.busy = False
            top.close()
    QTest.qWait(35)
    app.setQuitOnLastWindowClosed(True)
    assert not errors, errors


def ready(*docs):
    wait(lambda: all(doc.ready and doc.path and not doc.busy for doc in docs))


@pytest.mark.parametrize("flow", [False, True])
def test_background_tab_releases_old_previews(shell, source, flow):
    a, b = shell.open_paths([source, source])
    ready(a)
    if flow:
        a.toggle_flow()
        ready(a)
    for zoom in (100, 125, 150):
        a.zoom_to(zoom)
        ready(a)
    frame = a.canvas.data["image"].cacheKey()
    position = a.index, a.zoom
    visible = {a.key}
    if flow:
        visible.update(a.flow.key_for(i) for i, page in a.flow.pages.items() if page.data)
    assert set(a.cache) - visible
    before = sum(item["image"].sizeInBytes() for item in a.cache.values())
    shell.tabs.setCurrentWidget(b)
    ready(b)
    after = sum(item["image"].sizeInBytes() for item in a.cache.values())
    assert after < before
    assert a.key in a.cache and set(a.cache) <= visible
    shell.tabs.setCurrentWidget(a)
    ready(a)
    assert (a.index, a.zoom) == position
    assert a.canvas.data["image"].cacheKey() == frame


@pytest.mark.parametrize("editor", [False, True])
def test_new_workspace_ready_before_first_show(shell, editor):
    # Deferred styling must finish synchronously after tab insertion.
    win = Workspace(editor)
    try:
        doc = win.current()
        label = "XpeditePdf Editor" if editor else "XpeditePdf Reader"
        assert doc.brand.text() == doc.windowTitle() == win.windowTitle() == label
        assert doc.switch.text() == ("Read" if editor else "Edit")
        assert doc.styleSheet() and not doc.welcome.isHidden()
        assert doc.open_button.isEnabled() and doc.welcome_create.isEnabled()
        assert doc.tools.isHidden() and doc.edit_tools.isHidden()
        assert not doc.save_button.isEnabled() and not doc.print_button.isEnabled()
        assert doc.bridge.worker is None
        win.show()
        QTest.qWait(50)
        click(doc.theme)
        assert doc.dark and doc.welcome.isVisible() and doc.bridge.worker is None
    finally:
        win.close()


def key(target, key, mod=Qt.KeyboardModifier.ControlModifier):
    QTest.keyClick(target, key, mod)
    QTest.qWait(55)


def rotate(doc):
    if not doc.editor:
        click(doc.switch)
    click(doc.rotate)
    wait(lambda: doc.ready and doc.state["dirty"] and doc.canvas.data["rotation"] == 90)


@pytest.mark.parametrize("flow", [False, True])
def test_view_history_shortcuts_and_branch(shell, source, flow):
    from apps.view_position import capture

    (doc,) = shell.open_paths(source)
    ready(doc)
    if flow:
        doc.toggle_flow()
        ready(doc)
    doc.zoom_to(250)
    ready(doc)
    QTest.qWait(70)
    if flow:
        doc.flow.arrange(500, 140)
    else:
        doc.paper.horizontalScrollBar().setValue(140)
        doc.paper.verticalScrollBar().setValue(500)
    original = capture(doc)
    assert original
    key(doc, Qt.Key.Key_End)
    ready(doc)
    assert doc.index == 2
    doc.zoom_to(100)
    ready(doc)
    key(doc, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    ready(doc)
    assert doc.index == 0 and doc.zoom == 250 / 75
    for axis, expected in zip(capture(doc), original, strict=True):
        assert axis == pytest.approx(expected, abs=0.002)
    key(doc, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
    ready(doc)
    assert doc.index == 2 and doc.zoom == 100 / 75
    doc.revisit()
    ready(doc)
    doc.goto(-1)
    doc.goto(0)
    assert doc.future_views
    doc.page.setText("2")
    doc.jump()
    ready(doc)
    assert doc.index == 1 and not doc.future_views
    rotate(doc)
    assert not doc.past_views and not doc.future_views


def test_view_history_search_and_tabs(shell, source, tmp_path):
    other = tmp_path / "other.pdf"
    other.write_bytes(source.read_bytes())
    a, b = shell.open_paths([source, other])
    ready(a)
    a.zoom_to(250)
    ready(a)
    bar = a.paper.verticalScrollBar()
    bar.setValue(900)
    a.search.setText("library")
    a.find(1)
    wait(lambda: a.ready and not a.busy and a.canvas.hits)
    assert a.index == 0 and bar.value() < 900
    shell.tabs.setCurrentWidget(b)
    ready(b)
    a.revisit()
    assert a.past_views and not b.past_views
    b.turn(1)
    ready(b)
    assert not b.past_views
    shell.tabs.setCurrentWidget(a)
    menu = a.build_documents_menu()
    back = next(x for x in menu.actions() if x.text().startswith("Back to previous"))
    assert back.isEnabled()
    back.trigger()
    ready(a)
    assert a.index == 0 and bar.value() == 900 and not a.canvas.hits
    assert a.future_views and b.index == 1
    a.open_file(other)
    ready(a)
    assert a.path == other and not a.future_views and not a.past_views


def test_continuous_scroll_does_not_record_views(shell, source):
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.toggle_flow()
    ready(doc)
    doc.flow.move_to(doc.flow.geometry_map.top(1))
    ready(doc)
    assert doc.index == 1 and not doc.past_views
    doc.goto(2)
    ready(doc)
    assert len(doc.past_views) == 1


@pytest.mark.parametrize("interrupt", ["tab", "jump", "error", "dpi", "pan", "flow_error"])
def test_view_history_pending_draw(shell, source, monkeypatch, interrupt):
    a, b = shell.open_paths([source, source])
    ready(a)
    if interrupt in ("pan", "flow_error"):
        a.toggle_flow()
        ready(a)
    a.zoom_to(250)
    ready(a)
    a.paper.horizontalScrollBar().setValue(140)
    a.goto(2)
    ready(a)
    if a.flow and 0 in a.flow.pages:
        a.flow.remove(0)
    a.cache.clear()
    waiting = []
    submit = a.bridge.submit

    def defer(action, callback, **options):
        if action == "render" and options["index"] == 0:
            waiting.append((action, callback, options))
        else:
            submit(action, callback, **options)

    monkeypatch.setattr(a.bridge, "submit", defer)
    a.revisit()
    a.revisit()
    assert len(waiting) == 1 and not a.ready and not a.future_views
    assert len(a.past_views) == 1
    action, draw, options = waiting.pop()
    if interrupt == "tab":
        shell.tabs.setCurrentWidget(b)
        ready(b)
        submit(action, draw, **options)
        ready(a)
        assert not a.future_views
        shell.tabs.setCurrentWidget(a)
        assert a.index == 0 and not a.past_views
        assert a.future_views[-1][0] == 2
    elif interrupt == "dpi":
        ratio = a.devicePixelRatioF() * 1.25
        monkeypatch.setattr(a, "devicePixelRatioF", lambda: ratio)
        monkeypatch.setattr(a.bridge, "submit", submit)
        submit(action, draw, **options)
        wait(lambda: a.ready and a.key[-1] == ratio and a.saved_position is None)
        assert a.index == 0 and not a.past_views and a.future_views[-1][0] == 2
        assert abs(a.paper.horizontalScrollBar().value() - 140) <= 1
    elif interrupt in ("error", "flow_error"):
        draw(None)
        ready(a)
        assert a.index == 2 and a.saved_position is None
        assert len(a.past_views) == 1 and not a.future_views
        monkeypatch.setattr(a.bridge, "submit", submit)
        a.revisit()
        ready(a)
        assert a.index == 0 and not a.past_views
    elif interrupt == "pan":
        a.paper.horizontalScrollBar().setValue(200)
        submit(action, draw, **options)
        ready(a)
        assert a.paper.horizontalScrollBar().value() == 200
        assert a.saved_position is None and not a.future_views
    else:
        a.goto(1)
        ready(a)
        draw(None)  # The superseded callback must exit before touching its payload.
        assert a.index == 1 and a.saved_position is None and not a.future_views
        assert len(a.past_views) == 1


def test_view_history_bounded(shell, source):
    (doc,) = shell.open_paths(source)
    ready(doc)
    for index in range(106):
        doc.goto(1 - index % 2)
        ready(doc)
    assert len(doc.past_views) == 100
    assert all(len(entry) == 3 for entry in doc.past_views)


def test_picker_tabs_shortcuts_and_undo(shell, source, tmp_path, monkeypatch):
    other = tmp_path / "Archive & receipt.pdf"
    before = source.read_bytes()
    other.write_bytes(before)
    landing = shell.current()
    assert not shell.tabs.tabBar().isVisible()
    monkeypatch.setattr(
        QFileDialog, "getOpenFileNames", lambda *a, **kw: ([str(source), str(other)], "PDF")
    )
    click(landing.open_button)
    assert len(shell.documents()) == 2
    a, b = shell.documents()
    ready(a)
    assert b.bridge.worker is None and not b.path
    shell.tabs.setCurrentWidget(b)
    ready(a, b)
    shell.tabs.setCurrentWidget(a)
    assert shell.current() is a and a is landing
    assert a.path == source and b.path == other and shell.tabs.tabBar().isVisible()
    assert a.bridge.proc.pid != b.bridge.proc.pid
    a.goto(1)
    ready(a)
    a.scale(1)
    ready(a)
    zoom = a.zoom
    rotate(a)
    assert shell.windowTitle() == f"* {source.name} — XpeditePdf Editor"
    assert a.zoom == zoom and not b.state["dirty"]
    key(a, Qt.Key.Key_Tab)
    assert shell.current() is b
    assert shell.windowTitle() == f"{other.name} — XpeditePdf Reader"
    key(b, Qt.Key.Key_End)
    wait(lambda: b.ready and b.index == 2)
    key(b, Qt.Key.Key_F)
    assert b.search.isVisible() and not a.search.isVisibleTo(a)
    b.search.setText("invoice")
    key(
        b.search,
        Qt.Key.Key_Tab,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    assert shell.current() is a and a.editor and not b.editor
    assert a.state["dirty"] and a.index == 1 and a.zoom == zoom
    assert a.canvas.data["rotation"] == 90 and b.search.text() == "invoice"
    wait(lambda: 1 in a.model.cache)
    shell.grab().save(str(Path("build") / "r01-tabs.png"))
    click(a.undo)
    wait(lambda: a.ready and not a.state["dirty"])
    key(a, Qt.Key.Key_W)
    assert shell.documents() == (b,) and b.index == 2 and not shell.tabs.tabBar().isVisible()
    assert source.read_bytes() == other.read_bytes() == before


def test_close_cancel_is_atomic_then_save_and_reopen(shell, source, tmp_path, monkeypatch):
    before = source.read_bytes()
    a, b = shell.open_paths([source, source])
    ready(a)
    assert b.bridge.worker is None and not b.path
    shell.tabs.setCurrentWidget(b)
    ready(a, b)
    shell.tabs.setCurrentWidget(a)
    rotate(a)
    shell.tabs.setCurrentWidget(b)
    b.goto(2)
    ready(b)
    rotate(b)
    choices = iter([QMessageBox.StandardButton.Discard, QMessageBox.StandardButton.Cancel])
    monkeypatch.setattr(QMessageBox, "question", lambda *_: next(choices))
    assert not shell.close()
    assert set(shell.documents()) == {a, b}
    for doc in (a, b):
        assert doc.state["dirty"] and not doc.bridge.stopping and doc.bridge.proc.is_alive()
    for i, doc in enumerate((a, b)):
        shell.tabs.setCurrentWidget(doc)
        out = tmp_path / f"Copy {i}.pdf"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kw: (str(out), "PDF"))
        click(doc.save_button)
        wait(lambda: out.exists() and not doc.busy)
        with out.open("rb") as stream, PdfReader(stream, strict=True) as saved:
            assert [p.rotation for p in saved.pages] == ([90, 0, 0] if i == 0 else [0, 0, 90])
    assert shell.close()
    assert source.read_bytes() == before


def test_second_window_uses_original_and_separate_position(shell, source):
    (first,) = shell.open_paths([source])
    ready(first)
    first.goto(1)
    ready(first)
    rotate(first)
    second = shell.second_view()
    assert second is not shell and second.isVisible()
    other = second.current()
    ready(other)
    assert other.path == source and other.index == 0 and not other.state["dirty"]
    other.goto(1)
    ready(other)
    assert other.canvas.data["rotation"] == 0
    assert second.close()
    assert shell.isVisible() and first.state["dirty"] and not first.bridge.stopping
    assert not shell.close_tab(0)
    assert shell.current() is first and first.canvas.data["rotation"] == 90


def test_busy_tab_prevents_discard(shell, source, monkeypatch):
    a, b = shell.open_paths([source, source])
    ready(a)
    assert b.bridge.worker is None and not b.path
    shell.tabs.setCurrentWidget(b)
    ready(a, b)
    shell.tabs.setCurrentWidget(a)
    rotate(a)
    asked = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_: asked.append(True) or QMessageBox.StandardButton.Discard
    )
    b.busy = True
    try:
        assert not shell.close()
        assert shell.current() is b
        assert not asked and not a.bridge.stopping and not b.bridge.stopping
    finally:
        b.busy = False
    assert a.state["dirty"]


def test_delayed_recovery_belongs_to_its_source(shell, source, tmp_path, monkeypatch):
    from threading import Event

    from PySide6.QtWidgets import QInputDialog

    from core.engine import Session

    other = tmp_path / "Sibling.pdf"
    other.write_bytes(source.read_bytes())
    # Leave an interrupted edit before opening the two files in a single Qt turn.
    initial = Session(source)
    try:
        initial.edit("rotate", 0, Event(), lambda *_: None, angle=90)
    finally:
        initial.close()
    offered = []

    def choose(parent, title, label, values, *_):
        offered.append((parent, shell.current(), label))
        return values[0], True

    monkeypatch.setattr(QInputDialog, "getItem", choose)
    a, b = shell.open_paths([source, other])
    shell.tabs.setCurrentWidget(b)
    ready(a, b)
    QTest.qWait(100)
    assert not offered and a.model.suspended
    assert not a.navigation.idle.isActive() and a in shell._dialogs
    assert "Result waiting" in shell.tabs.tabToolTip(0)
    assert not b.state["dirty"]
    shell.tabs.setCurrentWidget(a)
    wait(lambda: a.ready and not a.busy and a.state["dirty"])
    assert len(offered) == 1 and offered[0][:2] == (a, a) and str(source) in offered[0][2]
    assert a.canvas.data["rotation"] == 90 and b.canvas.data["rotation"] == 0
    assert b.model.suspended and not b.navigation.later.isActive()
    assert not b.state["dirty"]


def test_unopened_tab_is_lazy_across_relative_directory_change(
    shell, source, tmp_path, monkeypatch
):
    monkeypatch.chdir(source.parent)
    other = tmp_path / "elsewhere"
    other.mkdir()
    a, b, c = shell.open_paths([source.name] * 3)
    ready(a)
    assert b.bridge.worker is c.bridge.worker is None
    monkeypatch.chdir(other)
    assert shell.close_tab(1)
    assert shell.documents() == (a, c)
    shell.tabs.setCurrentWidget(c)
    ready(c)
    assert c.path == source


def test_tab_prompts_discard_no_earlier_session_if_revision_changes(shell, source, monkeypatch):
    a, b = shell.open_paths([source, source])
    ready(a)
    rotate(a)
    shell.tabs.setCurrentWidget(b)
    ready(b)
    rotate(b)
    seen = []

    def answer(doc, title, prompt, *_):
        seen.append(prompt)
        if len(seen) == 2:
            a.state["revision"] += 1
        return QMessageBox.StandardButton.Discard

    monkeypatch.setattr(QMessageBox, "question", answer)
    assert not shell.close()
    assert len(seen) == 2 and "Tab 1 of 2" in seen[0] and "Tab 2 of 2" in seen[1]
    assert all(str(source) in prompt for prompt in seen)
    assert all(not d.bridge.stopping and d.state["dirty"] for d in (a, b))


def test_unacknowledged_discard_shows_path(shell, source, monkeypatch):
    (a,) = shell.open_paths([source])
    ready(a)
    rotate(a)
    report = []
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, prompt: report.append(prompt))
    original = a.bridge.stop

    def uncertain(**options):
        original(**options)
        return False

    monkeypatch.setattr(a.bridge, "stop", uncertain)
    assert shell.close()
    assert len(report) == 1 and str(source) in report[0]


@pytest.mark.parametrize("phase", ["delivery", "apply"])
def test_ocr_words_cannot_cross_pages(shell, tmp_path, source, phase):
    from apps.recognition import WordReview
    from tests.ocr.test_range import mixed_pdf

    path = mixed_pdf(tmp_path / "Two invoices.pdf")
    before = path.read_bytes()
    a, b = shell.open_paths([path, source])
    ready(a)
    click(a.switch)
    a.edit("ocr_range", last=4, language="eng")
    wait(lambda: a.ready and not a.busy and a.state["revision"] == 1)
    a.goto(1)
    ready(a)
    assert a.canvas.data["reviewable"]
    a.scan()
    assert a.busy
    if phase == "delivery":
        shell.tabs.setCurrentWidget(b)
        wait(lambda: a in shell._dialogs and b.ready)
        assert not QApplication.activeModalWidget()
        shell.tabs.setCurrentWidget(a)
        # Navigate in the same event turn, before the queued review is displayed.
        a.goto(3)
    else:
        wait(lambda: isinstance(QApplication.activeModalWidget(), WordReview))
        dlg = QApplication.activeModalWidget()
        dlg.table.selectRow(2)
        assert dlg.value.text() == "7821"
        dlg.value.setFocus()
        dlg.value.selectAll()
        QTest.keyClicks(dlg.value, "1234")
        assert dlg.apply.isEnabled()
        a.goto(3)
        ready(a)
        click(dlg.apply)
    ready(a)
    wait(lambda: a not in shell._dialogs)
    assert a.index == 3 and a.canvas.data["reviewable"]
    modal = QApplication.activeModalWidget()
    if modal is not None:
        modal.reject()
        pytest.fail("A review for another page was displayed.")
    assert "page changed" in a.note.text().lower()
    assert a.state["revision"] == 1 and "7821" in [w[4] for w in a.canvas.data["words"]]
    assert path.read_bytes() == before


def test_duplicate_tab_names_track_paths_order_and_close(shell, source, tmp_path):
    from PySide6.QtWidgets import QTabBar

    subdir = tmp_path / "Old"
    subdir.mkdir()
    other = subdir / source.name
    other.write_bytes(source.read_bytes())
    a, b, c = shell.open_paths([source, other, source])
    ready(a)
    bar = shell.tabs.tabBar()
    bar.moveTab(1, 0)
    assert shell.documents() == (b, a, c)
    for i, path in enumerate((other, source, source)):
        label = bar.accessibleTabName(i)
        assert label.startswith(str(i + 1)) and str(path) in label
        assert label in bar.tabButton(i, QTabBar.ButtonPosition.RightSide).accessibleName()
    assert shell.close_tab(2) and shell.close_tab(0)
    assert bar.accessibleTabName(0) == source.name


def test_queued_original_command_ignores_a_new_active_tab(shell, source, monkeypatch):
    a, b = shell.open_paths([source, source])
    ready(a)
    seen = []
    monkeypatch.setattr(shell, "second_view", lambda: seen.append(shell.current()))
    a.show_documents()
    menu = QApplication.activePopupWidget()
    next(act for act in menu.actions() if act.text().startswith("Open original")).trigger()
    shell.tabs.setCurrentWidget(b)
    ready(b)
    assert not seen


@pytest.mark.parametrize(
    "change", ["page", "selection", "closed", "allowed", "permissions", "revoked"]
)
def test_queued_translation_rechecks_source(shell, source, change, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    from apps import review_translation

    first, second = shell.open_paths([source, source])
    ready(first)
    waiting = []
    shown = []
    real = first.bridge.submit

    def intercept(action, callback, **kw):
        if action == "translate":
            waiting.append(callback)
        else:
            real(action, callback, **kw)

    monkeypatch.setattr(first.bridge, "submit", intercept)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    monkeypatch.setattr(review_translation, "show", lambda *args: shown.append(args))
    if change == "permissions":
        first.state["can_copy"] = False
        first.controls()
        assert not first.translate.isEnabled()
        first.translation()
        assert not waiting and not first.busy
        return
    if change == "selection":
        first.canvas.selected = first.canvas.data["words"][:1]
    first.translation()
    assert first.busy and waiting
    shell.tabs.setCurrentWidget(second)
    ready(second)
    answer = dict(source="One", translation="Uno", warnings=[])
    waiting[0](answer)
    assert not shown and first in shell._dialogs
    if change == "closed":
        assert shell.close_tab(0)
    else:
        shell.tabs.setCurrentWidget(first)
        if change == "page":
            first.goto(1)
        elif change == "revoked":
            first.state["can_copy"] = False
            first.controls()
        elif change == "selection":
            first.canvas.selected = first.canvas.data["words"][1:2]
        ready(first)
    wait(lambda: first not in shell._dialogs)
    QTest.qWait(30)
    if change == "allowed":
        assert shown == [(first, answer, "en-es", 0, False)]
    else:
        assert not shown
        if change != "closed":
            assert "selection changed" in first.note.text()


def test_form_draft_belongs_to_one_tab(shell, tmp_path, monkeypatch):
    from apps.checkboxes import Review
    from apps.form_fields import FormFields
    from benchmarks.equipment import sheet

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Equipment.pdf"
    original = sheet()
    path.write_bytes(original)
    a, b = shell.open_paths([path, path])
    ready(a)
    a.form_fields.click()
    ready(a)
    fields = a.findChild(FormFields)
    fields.include_text.click()
    fields.review.click()
    ready(a)
    review = a.findChild(Review)
    review.check.click()
    assert review.model.changed == {0}
    review.handoff.click()
    assert shell.tabs.tabText(0).startswith("* ")
    shell.tabs.setCurrentWidget(b)
    ready(b)
    assert not b.has_changes and not b.switch.isEnabled()
    assert b.form_fields.text() == "Form fields"
    assert not shell.close_tab(0)
    assert shell.current() is a and a.form_review is review
    assert not shell.close()
    a.goto(1)
    ready(a)
    assert a.index == 1
    a.scale(1)
    ready(a)
    a.form_fields.click()
    assert review.isVisible() and review.save.isEnabled()
    assert review.identity[6] == a.key
    review.handoff.click()
    assert not a.editor and a.has_changes
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    a.open_file(path)
    ready(a)
    assert a.form_review is None and not a.has_changes
    assert not shell.tabs.tabText(0).startswith("* ")
    assert not a.switch.isEnabled()
    assert path.read_bytes() == original


def test_parked_scan_releases_worker_cache(shell, source, tmp_path):
    from io import BytesIO

    import psutil
    import pymupdf as pdf
    from PIL import Image, ImageDraw

    scan = tmp_path / "ledger.pdf"
    image = Image.new("RGB", (3000, 4000), "white")
    draw = ImageDraw.Draw(image)
    for i in range(80):
        draw.rectangle((30, i * 50, 2900, i * 50 + 18), fill=(i, 200 - i, 100))
    raw = BytesIO()
    image.save(raw, format="PNG")
    image.close()
    with pdf.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_image(page.rect, stream=raw.getvalue())
        doc.save(scan)
    a, b = shell.open_paths([scan, source])
    ready(a)
    worker = psutil.Process(a.bridge.proc.pid)
    for zoom in (120, 144, 173, 207):
        a.zoom_to(zoom)
        ready(a)
    wait(lambda: not a.bridge.current and not a.bridge.queue)
    before = worker.memory_info()
    frame = a.canvas.data["image"].copy()
    shell.tabs.setCurrentWidget(b)
    ready(b)
    wait(lambda: not a.navigation.park_timer.isActive() and not a.bridge.current)
    assert a.bridge.active == "release_render_cache" and worker.is_running()
    after = worker.memory_info()
    print("Worker RSS", before.rss, after.rss, "private", before.private, after.private)
    shell.tabs.setCurrentWidget(a)
    ready(a)
    assert a.canvas.data["image"] == frame
    a.cache.clear()
    a.render()
    ready(a)
    assert a.canvas.data["image"] == frame and worker.is_running()


def test_quick_tab_return_cancels_worker_trim(shell, source):
    a, b = shell.open_paths([source, source])
    ready(a)
    shell.tabs.setCurrentWidget(b)
    assert a.navigation.park_timer.isActive()
    shell.tabs.setCurrentWidget(a)
    assert not a.navigation.park_timer.isActive()
    assert a.ready


@pytest.mark.parametrize("during", ["open", "render", "job"])
@pytest.mark.parametrize("early", [False, True])
def test_worker_trim_after_parked_work_finishes(shell, source, during, monkeypatch, early):
    a, b = shell.open_paths([source, source])
    calls = []
    submit = a.bridge.submit

    def record(action, callback, **kw):
        if action == "release_render_cache":
            calls.append((a.ready, a.busy, shell.current() is a))
        return submit(action, callback, **kw)

    monkeypatch.setattr(a.bridge, "submit", record)
    if during != "open":
        ready(a)
        wait(lambda: not a.bridge.current and not a.bridge.queue)
        if during == "render":
            a.zoom_to(173)
        else:
            a.job("outline", lambda _: None, "Reading outline")
    assert a.bridge.current or a.bridge.queue
    shell.tabs.setCurrentWidget(b)
    # Simulate a slow response by expiring the delay before Qt can dispatch it.
    assert a.navigation.park_timer.isActive()
    a.navigation.park_timer.stop()
    a.navigation._release_render_cache()
    assert not calls and a.navigation.awaiting_idle
    if early:
        shell.tabs.setCurrentWidget(a)
        assert not a.navigation.awaiting_idle
    ready(a, b)
    wait(lambda: not a.bridge.current and not a.bridge.queue)
    QTest.qWait(100)
    assert calls == ([] if early else [(True, False, False)])
    shell.tabs.setCurrentWidget(a)
    ready(a)
    assert not a.state["dirty"]


def test_rapid_portfolio(shell, source, monkeypatch):
    monkeypatch.setattr("apps.navigation.PARK_DELAY_MS", 30000)
    docs = shell.open_paths([source] * 6)
    frames = []
    calls = []
    for i, doc in enumerate(docs):
        shell.tabs.setCurrentWidget(doc)
        ready(doc)
        doc.zoom_to(110 + i * 5)
        ready(doc)
        frames.append((doc.bridge.proc.pid, doc.zoom, doc.canvas.data["image"].copy()))

        def record(action, callback, submit=doc.bridge.submit, tab=doc, **kw):
            if action == "release_render_cache":
                calls.append((tab, shell.current() is tab))
            return submit(action, callback, **kw)

        monkeypatch.setattr(doc.bridge, "submit", record)
    assert len({item[0] for item in frames}) == len(docs)
    monkeypatch.setattr("apps.navigation.PARK_DELAY_MS", 1500)
    for doc in docs * 4:
        shell.tabs.setCurrentWidget(doc)
        QTest.qWait(5)
    assert not calls
    wait(lambda: len(calls) >= len(docs) - 1)
    wait(lambda: all(not d.bridge.current and not d.bridge.queue for d in docs))
    assert len(calls) == 5
    assert {tab for tab, active in calls if not active} == set(docs[:-1])
    for doc, frame in zip(docs, frames, strict=True):
        shell.tabs.setCurrentWidget(doc)
        assert (doc.bridge.proc.pid, doc.zoom, doc.canvas.data["image"]) == frame
