"""Synthetic PDFs, the real Qt view and the serial worker."""

import pymupdf as pdf
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps.page_links import Links
from tests.test_desktop import wait
from tests.test_workspace import key, ready, rotate
from tests.test_workspace import shell as shell

CTRL = Qt.KeyboardModifier.ControlModifier
LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def manual(tmp_path):
    path = tmp_path / "Guide.pdf"
    with pdf.open() as document:
        for title in ("Contents", "Chapter 1", "Chapter 2"):
            document.new_page().insert_text((45, 42), title)
        page = document[0]
        for y, label, dest in ((100, "Layout", 1), (155, "Engineering", 2)):
            page.insert_text((60, y), label)
            page.insert_link(
                {"kind": pdf.LINK_GOTO, "page": dest, "from": pdf.Rect(50, y - 20, 160, y + 4)}
            )
        for dest in (1, 2):
            page.insert_link(
                {"kind": pdf.LINK_GOTO, "page": dest, "from": pdf.Rect(60, 215, 160, 235)}
            )
        page.insert_link(
            {
                "kind": pdf.LINK_URI,
                "uri": "https://example.invalid/",
                "from": pdf.Rect(60, 255, 160, 275),
            }
        )
        document.save(path)
    return path


def click(doc, x, y, modifiers=CTRL):
    where = QPoint(round(x * doc.zoom), round(y * doc.zoom))
    QTest.mouseClick(doc.canvas, LEFT, modifiers, where)


def dialog():
    wait(lambda: isinstance(QApplication.activeModalWidget(), Links))
    return QApplication.activeModalWidget()


@pytest.mark.parametrize("flow", [False, True])
def test_follow_click_and_go_back(shell, manual, flow):
    before = manual.read_bytes()
    (doc,) = shell.open_paths(manual)
    ready(doc)
    if flow:
        doc.toggle_flow()
        ready(doc)
    click(doc, 70, 96, Qt.KeyboardModifier.NoModifier)
    assert doc.canvas.text() == "Layout"
    click(doc, 70, 265)
    ready(doc)
    assert "No supported" in doc.note.text() and doc.canvas.text() == "Layout"
    assert not doc.past_views
    click(doc, 70, 151)
    wait(lambda: doc.ready and doc.index == 2)
    assert not doc.canvas.selected
    doc.revisit()
    ready(doc)
    assert doc.index == 0 and not doc.state["dirty"] and manual.read_bytes() == before


def test_links_keyboard_and_overlap(shell, manual):
    (doc,) = shell.open_paths(manual)
    ready(doc)
    key(doc, Qt.Key.Key_K, CTRL | Qt.KeyboardModifier.ShiftModifier)
    picker = dialog()
    assert picker.rows.count() == 4
    assert "Layout" in picker.rows.item(0).text()
    assert "Engineering" in picker.rows.item(1).text()
    QTest.keyClick(picker.rows, Qt.Key.Key_Escape)
    assert doc.index == 0
    click(doc, 85, 225)
    picker = dialog()
    assert picker.rows.count() == 2 and doc.index == 0
    QTest.keyClick(picker.rows, Qt.Key.Key_Down)
    QTest.keyClick(picker.rows, Qt.Key.Key_Return)
    wait(lambda: doc.ready and doc.index == 2)
    assert len(doc.past_views) == 1


def test_package_fixture_through_palette(shell, tmp_path):
    from tests.frozen_commands import linked_fixture
    from tests.test_command_palette import execute, open_from

    path = tmp_path / "Station register.pdf"
    path.write_bytes(linked_fixture())
    (doc,) = shell.open_paths(path)
    ready(doc)
    for command, shortcut, expected in (
        ("Links on this page…", "Ctrl+Shift+K", 1),
        ("Back to previous view", "Alt+Left", 0),
        ("Forward to next view", "Alt+Right", 1),
    ):
        shell.activateWindow()
        wait(lambda: QApplication.activeWindow() is shell)
        palette = open_from(doc.canvas)
        palette.query.setText(command)
        choice = palette.current()
        assert (choice.group, choice.name, choice.key) == ("Tabs", command, shortcut)
        assert palette.run.isEnabled()
        execute(palette)
        if command.startswith("Links"):
            picker = dialog()
            assert picker.rows.count() == 1
            picker.accept()
        wait(lambda: doc.ready and doc.index == expected)
    assert not doc.state["dirty"]


def test_owner_plan_sheet_links(shell, tmp_path):
    from pypdf import PdfReader

    from benchmarks.plans import fixture

    path = fixture(tmp_path / "Cedar Junction.pdf", links=True)
    original = path.read_bytes()
    reader = PdfReader(path, strict=True)
    for index, page in enumerate(reader.pages):
        assert [link.get_object()["/Dest"][0] for link in page["/Annots"]] == [
            other.indirect_reference for i, other in enumerate(reader.pages) if i != index
        ]
    (doc,) = shell.open_paths(path)
    ready(doc)
    doc.goto(1)
    ready(doc)
    doc.page_links()
    picker = dialog()
    assert picker.rows.count() == 2
    assert "Site layout" in picker.rows.item(0).text()
    assert "Service corridors" in picker.rows.item(1).text()
    picker.rows.setCurrentRow(1)
    picker.accept()
    wait(lambda: doc.ready and doc.index == 2)
    doc.revisit()
    ready(doc)
    assert doc.index == 1
    doc.revisit(forward=True)
    ready(doc)
    doc.fit()
    ready(doc)
    click(doc, 970, 100)
    wait(lambda: doc.ready and doc.index == 0)
    assert not doc.state["dirty"] and path.read_bytes() == original


@pytest.mark.parametrize("flow", [False, True])
def test_link_to_unrenderable_page_restores_departure(shell, manual, tmp_path, flow):
    path = tmp_path / "oversize.pdf"
    with pdf.open(manual) as document:
        document.xref_set_key(document.page_xref(1), "MediaBox", "[0 0 2100000 810]")
        document.save(path)
    (doc,) = shell.open_paths(path)
    ready(doc)
    if flow:
        doc.toggle_flow()
        ready(doc)
    doc.zoom_to(200)
    ready(doc)
    doc.goto(2)
    ready(doc)
    doc.revisit()
    ready(doc)
    assert doc.future_views and not doc.past_views
    doc.paper.horizontalScrollBar().setValue(110)
    click(doc, 70, 96)
    wait(lambda: not doc.busy and doc.ready and "too large" in doc.note.text())
    assert doc.canvas.data["index"] == doc.index == 0
    assert doc.future_views[-1][0] == 2 and not doc.past_views
    assert abs(doc.paper.horizontalScrollBar().value() - 110) <= 1
    doc.revisit(forward=True)
    ready(doc)
    assert doc.index == 2


def test_truncated_reply_requires_confirmation(shell, manual, monkeypatch):
    (doc,) = shell.open_paths(manual)
    ready(doc)
    result = dict(
        count=3, revision=0, index=0, partial=True, truncated=True, items=[[50, 80, 160, 104, 1]]
    )
    monkeypatch.setattr(doc, "job", lambda action, done, title, **kw: done(result))
    click(doc, 70, 96)
    picker = dialog()
    assert picker.rows.count() == 1 and doc.index == 0
    picker.reject()
    assert not doc.past_views


def test_rotated_link_and_drag_in_editor(shell, manual):
    (doc,) = shell.open_paths(manual)
    ready(doc)
    rotate(doc)
    revision = doc.state["revision"]
    point = QPoint(round((842 - 96) * doc.zoom), round(70 * doc.zoom))
    QTest.mousePress(doc.canvas, LEFT, CTRL, point)
    QTest.mouseRelease(doc.canvas, LEFT, CTRL, point + QPoint(16, 0))
    assert not doc.busy and not doc.past_views
    QTest.mouseClick(doc.canvas, LEFT, CTRL, point)
    wait(lambda: doc.ready and doc.index == 1)
    doc.revisit()
    ready(doc)
    assert doc.index == 0 and doc.canvas.data["rotation"] == 90
    assert doc.state["revision"] == revision and doc.state["dirty"]


def test_picker_keeps_destination_after_copy_restriction(shell, manual):
    (doc,) = shell.open_paths(manual)
    ready(doc)
    doc.state["can_copy"] = False
    doc.page_links()
    picker = dialog()
    assert "Layout" not in picker.rows.item(0).text()
    assert "across" in picker.rows.item(0).text()
    picker.rows.clearSelection()
    picker.accept()
    assert doc.index == 0 and not doc.past_views


def test_picker_uses_accessibility_selection_over_keyboard_cursor(shell, manual):
    from PySide6.QtCore import QItemSelectionModel

    (doc,) = shell.open_paths(manual)
    ready(doc)
    doc.page_links()
    picker = dialog()
    rows = picker.rows
    rows.selectionModel().select(
        rows.model().index(1, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect
    )
    assert rows.currentRow() == 0 and rows.selectedItems() == [rows.item(1)]
    picker.accept()
    wait(lambda: doc.ready and doc.index == 2)


@pytest.mark.parametrize("case", ["cancel", "mismatch", "invalid", "tab"])
def test_deferred_link_reply(shell, manual, monkeypatch, case):
    doc, other = shell.open_paths([manual, manual])
    ready(doc)
    pending = []
    submit = doc.bridge.submit

    def intercept(action, callback, **kwargs):
        if action == "page_links":
            pending.append(callback)
        else:
            submit(action, callback, **kwargs)

    monkeypatch.setattr(doc.bridge, "submit", intercept)
    click(doc, 70, 96)
    assert doc.busy and pending
    data = dict(count=3, revision=0, index=0, partial=False, items=[[50, 80, 160, 104, 1]])
    if case == "cancel":
        doc.cancelling = True
    elif case == "invalid":
        data["items"][0][-1] = True
    elif case == "mismatch":
        data["revision"] += 1
    else:
        shell.tabs.setCurrentWidget(other)
        ready(other)
    pending.pop()(data)
    assert not doc.busy and doc.index == 0 and not doc.past_views
    if case == "tab":
        assert other.index == 0
        shell.tabs.setCurrentWidget(doc)
        wait(lambda: doc.ready and doc.index == 1)
        assert other.index == 0


@pytest.mark.parametrize("flow", [False, True])
def test_release_outside_link_cancels_navigation(shell, manual, flow):
    (doc,) = shell.open_paths(manual)
    ready(doc)
    if flow:
        doc.toggle_flow()
        ready(doc)
    doc.zoom_to(150)
    ready(doc)
    # The edge is exactly x=320 at two logical pixels per PDF point.
    for start, end in ((319, 320), (320, 319)):
        QTest.mousePress(doc.canvas, LEFT, CTRL, QPoint(start, 190))
        QTest.mouseRelease(doc.canvas, LEFT, CTRL, QPoint(end, 190))
        ready(doc)
        assert doc.index == 0 and not doc.past_views
    QTest.mousePress(doc.canvas, LEFT, CTRL, QPoint(318, 190))
    QTest.mouseRelease(doc.canvas, LEFT, CTRL, QPoint(319, 190))
    ready(doc)
    assert doc.index == 1 and len(doc.past_views) == 1
