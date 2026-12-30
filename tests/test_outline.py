"""Generated PDF outlines, independent readers, real worker and Qt navigation."""

import json
from contextlib import closing
from threading import Event
from time import monotonic

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from apps.outline import Outline, show
from apps.theme import style
from apps.window import Window
from core import outline
from core.engine import Session

TOC = [
    [1, "Engineering guide", 1],
    [2, "Inspection", 2],
    [3, "Inspection checklist", 3],
    [2, "Résumé", 4],
]


@pytest.fixture
def manual(tmp_path):
    path = tmp_path / "guide.pdf"
    with pdf.open() as doc:
        for i in range(4):
            doc.new_page().insert_text((70, 80), f"Section {i + 1}")
        doc.set_toc(TOC)
        doc.save(path)
    return path


def generate(path, count):
    """Create a broad, flat outline without invoking recursive outline loaders."""
    with pdf.open() as doc:
        page = doc.new_page().xref
        root = doc.get_new_xref()
        doc.xref_set_key(doc.pdf_catalog(), "Outlines", f"{root} 0 R")
        doc.update_object(
            root,
            f"<</Type/Outlines/Count {count}/First {root + 1} 0 R/Last {root + count} 0 R>>",
        )
        for i in range(count):
            ref = doc.get_new_xref()
            prev = f"/Prev {ref - 1} 0 R" if i else ""
            after = f"/Next {ref + 1} 0 R" if i + 1 < count else ""
            doc.update_object(
                ref,
                f"<</Title(Entry {i + 1})/Parent {root} 0 R{prev}{after}/Dest[{page} 0 R/Fit]>>",
            )
        doc.save(path)


def read(session):
    data = outline.read(session, Event(), lambda *_: None)
    return json.loads(json.dumps(data, ensure_ascii=False))


def independent(path):
    reader = PdfReader(path, strict=True)

    def walk(items, level=0):
        for item in items:
            if isinstance(item, list):
                yield from walk(item, level + 1)
            else:
                yield [level, item.title, reader.get_destination_page_number(item)]

    return list(walk(reader.outline))


def test_laziness_nested_hierarchy_and_native_api(manual, monkeypatch):
    calls = []
    load = pdf.mupdf.fz_load_outline

    def record(doc):
        calls.append(1)
        return load(doc)

    monkeypatch.setattr(pdf.mupdf, "fz_load_outline", record)
    expected = independent(manual)
    assert expected == [[level - 1, title, page - 1] for level, title, page in TOC]
    with closing(Session(manual)) as session:
        assert not calls
        assert read(session) == dict(items=expected, warnings=[], count=4, revision=0)
        assert not calls and not session.doc.is_dirty
        assert session.doc.get_toc() == TOC
        assert session.doc.outline.title == TOC[0][1]
        assert calls == [1]


def test_empty_bookmarks(session):
    assert read(session)["items"] == []


@pytest.mark.parametrize("kind", ["direct", "dests", "names", "GoTo"])
def test_page_and_named_destinations(tmp_path, kind):
    path = tmp_path / "names.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.set_toc([[1, "Section", 1]])
        ref = doc.get_outline_xrefs()[0]
        dest = f"[{doc.page_xref(1)} 0 R /Fit]"
        doc.xref_set_key(ref, "A", "null")
        if kind == "direct":
            doc.xref_set_key(ref, "Dest", dest)
        elif kind == "dests":
            doc.xref_set_key(doc.pdf_catalog(), "Dests", f"<</target {dest}>>")
            doc.xref_set_key(ref, "Dest", "/target")
        else:
            names = f"<</Dests<</Names[(target)<</D{dest}>>]>>>>"
            doc.xref_set_key(doc.pdf_catalog(), "Names", names)
            if kind == "names":
                doc.xref_set_key(ref, "Dest", "(target)")
            else:
                doc.xref_set_key(ref, "A", "<</S/GoTo/D(target)>>")
        doc.save(path)
    with closing(Session(path)) as session:
        assert read(session)["items"] == [[0, "Section", 1]]


@pytest.mark.parametrize(
    "action",
    [
        "/S/URI/URI(https://example.invalid/blocked)",
        "/S/GoToR/F(blocked.pdf)/D[0/Fit]",
        "/S/Launch/F(blocked.txt)",
        "/S/JavaScript/JS(blocked)",
        "/S/GoTo/D(local)/Next<</S/JavaScript/JS(blocked)>>",
        "/S/Named/N/NextPage",
        "/S/GoTo/D[99/Fit]",
        "/S/GoTo/D[REF/Unknown]",
        "/S/GoTo/D(missing)",
        "/S/GoTo/D[REF/Fit]/Next<</S/URI/URI(blocked)>>",
        "ambiguous",
        "hidden",
    ],
)
def test_unsupported_actions_are_inert_and_payloads_stay_in_worker(tmp_path, action):
    path = tmp_path / "actions.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.set_toc([[1, "Unavailable", 1]])
        ref = doc.get_outline_xrefs()[0]
        target = f"{doc.page_xref(0)} 0 R"
        if action == "hidden":
            doc.xref_set_key(ref, "AA", "<</U<</S/JavaScript/JS(blocked)>>>>")
        elif action == "ambiguous":
            doc.xref_set_key(ref, "Dest", f"[{target}/Fit]")
        else:
            doc.xref_set_key(ref, "A", "<<" + action.replace("REF", target) + ">>")
        doc.save(path)
    with closing(Session(path)) as session:
        data = read(session)
        assert data["items"] == [[0, "Unavailable", None]]
        assert "blocked" not in json.dumps(data)


@pytest.mark.parametrize("key", ["First", "Next"])
def test_cyclic_tree_does_not_recurse_or_trust_count(tmp_path, key):
    path = tmp_path / "cycle.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.set_toc([[1, "Loop", 1]])
        ref = doc.get_outline_xrefs()[0]
        doc.xref_set_key(ref, key, f"{ref} 0 R")
        root = int(doc.xref_get_key(ref, "Parent")[1].split()[0])
        doc.xref_set_key(root, "Count", "2147483647")
        doc.save(path)
    with closing(Session(path)) as session:
        data = read(session)
        assert data["items"] == [[0, "Loop", 0]]
        assert data["warnings"] and not session.doc.is_dirty


def test_defensive_depth_title_and_character_limits(tmp_path, monkeypatch):
    path = tmp_path / "depth.pdf"
    with pdf.open() as doc:
        doc.new_page()
        titles = ["A" * 600, "B" * 9000, "  Details\n\u202e \tC  "] + ["Depth"] * 70
        doc.set_toc([[i + 1, title, 1] for i, title in enumerate(titles)])
        doc.save(path)
    with closing(Session(path)) as session:
        data = read(session)
        assert len(data["items"]) == outline.MAX_DEPTH
        assert len(data["items"][0][1]) == outline.MAX_TITLE
        assert data["items"][1][1] == "Oversized bookmark title"
        assert data["items"][2][1] == "Details C"
        assert data["warnings"]
        monkeypatch.setattr(outline, "MAX_CHARS", 512)
        assert len(read(session)["items"]) == 1


def test_cancel_and_item_bound(manual, monkeypatch):
    cancel = Event()
    with closing(Session(manual)) as session:
        original = session.state()
        cancel.set()
        with pytest.raises(InterruptedError):
            outline.read(session, cancel, pytest.fail)
        cancel.clear()
        with pytest.raises(InterruptedError):
            outline.read(session, cancel, lambda *_: cancel.set())
        assert session.state() == original
        monkeypatch.setattr(outline, "MAX_ITEMS", 2)
        result = read(session)
        assert len(result["items"]) == 2 and result["warnings"]


def test_cancel_in_progress_and_reopen_broad_tree(tmp_path, monkeypatch):
    path = tmp_path / "wide.pdf"
    generate(path, 1001)
    cancel = Event()
    reports = []

    def stop(done, total):
        reports.append((done, total))
        cancel.set()

    with closing(Session(path)) as session:
        with monkeypatch.context() as patch:
            patch.setattr(outline, "monotonic", iter(range(5000)).__next__)
            with pytest.raises(InterruptedError):
                outline.read(session, cancel, stop)
        assert reports == [(1, 1001)]
        result = read(session)
        assert len(result["items"]) == 1001
        assert result["items"][-1] == [0, "Entry 1001", 0]
        assert not result["warnings"]


def test_real_page_edits_undo_redo_and_copy_resolve_current_page(manual, tmp_path):
    original = manual.read_bytes()
    with closing(Session(manual)) as session:
        for kind, args, order in [
            ("move", dict(target=0), [1, 2, 3, 0]),
            ("undo", {}, [0, 1, 2, 3]),
            ("redo", {}, [1, 2, 3, 0]),
            ("duplicate", {}, [1, 2, 3, 0]),
            ("rotate", dict(angle=90), [1, 2, 3, 0]),
        ]:
            session.edit(kind, 3, Event(), lambda *_: None, **args)
            data = read(session)
            assert data["revision"] == session.revision
            assert [node[2] for node in data["items"]] == order
        dest = tmp_path / "copy.pdf"
        session.save(dest, Event())
        assert independent(dest) == data["items"]
        reader = PdfReader(dest, strict=True)
        for i, (_, _, page) in enumerate(data["items"]):
            assert f"Section {i + 1}" in reader.pages[page].extract_text()
    assert original == manual.read_bytes()


def test_delete_or_import_cannot_silently_break_bookmarks(manual, session):
    before = manual.read_bytes()
    with closing(Session(manual)) as guide:
        state = guide.state()
        with pytest.raises(ValueError, match="bookmark"):
            guide.edit("delete", 1, Event(), lambda *_: None)
        assert guide.state() == state
        assert read(guide)["items"] == independent(manual)
    state = session.state()
    with pytest.raises(ValueError, match="bookmark"):
        session.edit("append", 0, Event(), lambda *_: None, path=str(manual))
    assert session.state() == state
    assert before == manual.read_bytes()


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    application.setStyle("Fusion")
    return application


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.index = 1
        self.path = "test.pdf"
        self.state = dict(count=4, revision=0)
        self.messages, self.jumps = [], []
        self.notify = self.messages.append
        self.goto = self.jumps.append
        self.dark = False


@pytest.fixture
def host(app):
    window = Host()
    style(window, False)
    window.show()
    yield window
    window.close()
    window.deleteLater()


def test_dialog_empty_unavailable_and_stale_target(host):
    assert show(host, dict(items=[], warnings=[])) is None
    assert "no bookmarks" in host.messages[-1]
    items = [[0, "<img src='fake.png'>", None], [1, "Local", 2]]
    dialog = show(host, dict(items=items, warnings=[], **host.state))
    assert not dialog.go.isEnabled()
    assert dialog.tree.currentIndex().data() == items[0][1]
    dialog.accept()
    assert not host.jumps
    dialog.search.setText("Local")
    assert dialog.go.isEnabled()
    host.state["revision"] += 1
    dialog.accept()
    assert not host.jumps and "changed" in host.messages[-1]


@pytest.mark.parametrize("item", [[1, "Nested", 0], [0, "Invalid", 4], [0, "Bad", -1]])
def test_invalid_worker_item_is_rejected(host, item):
    assert show(host, dict(items=[item], warnings=[], **host.state)) is None
    assert not host.jumps and "safely" in host.messages[-1]


def test_mouse_navigation_and_unavailable_group(host):
    items = [[0, "Root", None], [1, "Safety", 2]]
    dialog = show(host, dict(items=items, warnings=[], **host.state))
    QTest.qWait(25)
    tree = dialog.tree
    root = dialog.model.at(0)
    assert not tree.isExpanded(root)
    for i in range(2):
        middle = tree.visualRect(dialog.model.at(i)).center()
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=middle)
        QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=middle)
        QTest.qWait(5)
        if i == 0:
            assert tree.isExpanded(root) and not host.jumps
    assert host.jumps == [2]


def test_wide_branches_group_without_hiding_search_results(host):
    items = [[0, "Root", 0]] + [[1, f"Section {i}", i % 4] for i in range(99_999)]
    dialog = show(host, dict(items=items, warnings=[], **host.state))
    root = dialog.model.at(0)
    assert dialog.model.rowCount(root) == 200
    assert len(items) == 100_000 and "100,000" in dialog.status.text()
    dialog.search.setText("section 99998")
    index = dialog.tree.currentIndex()
    assert index.data() == "Section 99998"
    assert index.parent().parent() == root
    assert dialog.tree.isExpanded(index.parent())
    dialog.accept()
    assert host.jumps == [2]


def wait(condition):
    deadline = monotonic() + 8
    while not condition():
        assert monotonic() < deadline, "Timed out waiting for bookmark navigation"
        QTest.qWait(12)


def test_real_worker_reader_and_editor_shortcuts(app, manual, monkeypatch):
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    window = Window()
    window.show()
    try:
        window.open_file(manual)
        wait(lambda: window.ready)
        QTest.keyClick(window, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        wait(lambda: isinstance(app.activeModalWidget(), Outline))
        dialog = app.activeModalWidget()
        assert dialog.search.hasFocus()
        QTest.keyClicks(dialog.search, "inspection")
        assert dialog.tree.currentIndex().data() == "Inspection"
        QTest.keyClick(dialog.search, Qt.Key.Key_F3)
        assert dialog.tree.currentIndex().data() == "Inspection checklist"
        QTest.keyClick(dialog.search, Qt.Key.Key_F3, Qt.KeyboardModifier.ShiftModifier)
        assert dialog.tree.currentIndex().data() == "Inspection"
        QTest.keyClick(dialog.search, Qt.Key.Key_F3)
        QTest.keyClick(dialog.search, Qt.Key.Key_Return)
        wait(lambda: window.ready and window.index == 2)
        window.switch.click()
        window.theme.click()
        assert window.editor and window.dark
        assert window.past_views and window.past_views[-1][0] == 0
        window.activateWindow()
        wait(lambda: app.activeWindow() is window and window.reading_view() is not None)
        QTest.keyClick(window, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        wait(lambda: window.ready and window.index == 0)
        QTest.keyClick(window, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        wait(lambda: window.ready and window.index == 2)
        window.bookmarks.click()
        wait(lambda: isinstance(app.activeModalWidget(), Outline))
        dialog = app.activeModalWidget()
        assert dialog.tree.currentIndex().data() == "Inspection checklist"
        dialog.tree.setFocus()
        QTest.keyClick(dialog.tree, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert dialog.search.hasFocus()
        dialog.search.setText("missing title")
        assert dialog.status.text() == "No matches" and not dialog.go.isEnabled()
        dialog.search.setText("RÉSUMÉ")
        assert dialog.tree.currentIndex().data() == "Résumé"
        QTest.keyClick(dialog.search, Qt.Key.Key_Escape)
        wait(lambda: not app.activeModalWidget())
        assert window.index == 2 and not window.state["dirty"] and not errors
    finally:
        if app.activeModalWidget():
            app.activeModalWidget().reject()
        window.bridge.stop()
        window.hide()
        window.deleteLater()
