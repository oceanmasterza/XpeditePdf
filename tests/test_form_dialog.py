"""Synthetic, read-only field browsing. No document worker or user files."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from apps.form_fields import KINDS, FormFields, start, verified
from apps.theme import style
from apps.window import Window
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import Host, Signals, wait
from tests.test_text_choice import app as app


def field(index=0, name="visitor.name", label="Visitor name", kind="Text box", **changes):
    row = dict(
        index=index,
        name=name,
        label=label,
        kind=kind,
        read_only=False,
        required=False,
        rect=[20, 40, 190, 64],
    )
    row.update(changes)
    return row


def result():
    return dict(
        warnings=["Some fields are hidden and have been omitted."],
        fields=[
            field(required=True),
            field(1, "travel.route", "Route approved", "Checkbox"),
            field(2, "travel.route", "Ruta de envío", "Checkbox", read_only=True),
            field(4, "approval", "", "Signature"),
        ],
    )


@pytest.fixture
def win(app):
    host = Host()
    host.state.update(count=6, can_copy=True, has_forms=True, reason="Read only")
    host.active = True
    host.navigation = SimpleNamespace(active=lambda: host.active)
    host.flow = None
    host.key = (5, host.index, 1.2, 1)
    host.cancelling = False
    host.last_query = "previous"
    host.moves = []
    host.match_controls = lambda: None
    host.goto = lambda index, hits: host.moves.append((index, hits, host.last_query))
    host.show()
    yield host
    for dialog in host.findChildren(FormFields):
        if dialog.isVisible():
            dialog.reject()
    host.close()
    host.deleteLater()
    QTest.qWait(10)


def open_fields(win, data=None, *, dark=False):
    win.dark = dark
    style(win, dark)
    start(win)
    assert win.calls == [("form_fields", {})]
    win.answer(result() if data is None else data)
    dlg = win.findChild(FormFields)
    assert dlg is not None
    wait(lambda: dlg.isVisible() and dlg.query.hasFocus())
    return dlg


def test_filter_and_locate_repeated_name_without_editing(win):
    data = result()
    data["fields"][2]["rect"] = [37.5, 52, 120.75, 82]
    dlg = open_fields(win, data)
    assert dlg.table.accessibleName() == "Form field locations"
    assert QAccessible.queryAccessibleInterface(dlg.table).role() == QAccessible.Role.Table
    assert "Required" in dlg.details.toPlainText()
    assert "Signatures have not been verified." in dlg.notice.text()
    assert dlg.warnings.isReadOnly() and dlg.details.isReadOnly()
    assert dlg.warnings.toPlainText() == data["warnings"][0]
    # A mutable worker reply cannot redirect an already reviewed entry.
    data["fields"][2]["rect"][0] = 0
    data["fields"][2]["index"] = 0
    dlg.query.setText("TRAVEL.ROUTE")
    assert dlg.model.rowCount() == 2
    QTest.keyClick(dlg.query, Qt.Key.Key_Tab)
    assert dlg.table.hasFocus()
    QTest.keyClick(dlg.table, Qt.Key.Key_Down)
    assert "Read-only" in dlg.details.toPlainText()
    assert "Ruta de envío" in dlg.details.toPlainText()
    assert "Left 37.5 pt" in dlg.location.text()
    QTest.keyClick(dlg.table, Qt.Key.Key_Return)
    assert win.moves == [(2, [[37.5, 52, 120.75, 82]], "")]
    assert not win.edits and not QApplication.activeModalWidget()


def test_plain_labels_and_no_sensitive_alternatives(win):
    data = dict(
        warnings=['<a href="x">Check</a>'],
        fields=[
            field(name="North\u202e\x00West", label="<b>Draft</b>"),
            *(
                field(1, "Review", "do not display", kind)
                for kind in ("Password", "Unknown", "Signature")
            ),
        ],
    )
    dlg = open_fields(win, data)
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in dlg.findChildren(QLabel))
    assert dlg.warnings.toPlainText() == data["warnings"][0]
    assert dlg.model.index(0, 0).data(Qt.ItemDataRole.AccessibleTextRole) == "<b>Draft</b>"
    assert "North��West" in dlg.details.toPlainText()
    for row in (1, 2, 3):
        dlg.table.selectRow(row)
        assert "do not display" not in dlg.details.toPlainText()
        assert dlg.model.index(row, 0).data() == "Review"
    dlg.query.setText("do not display")
    assert not dlg.model.rowCount() and not dlg.go.isEnabled()
    dlg.accept()
    assert dlg.isVisible() and not win.moves
    QTest.keyClick(dlg.query, Qt.Key.Key_Escape)
    assert not win.moves and win.last_query == "previous"


def test_warning_only_response(win):
    dlg = open_fields(win, dict(fields=[], warnings=["Unsupported form controls."]))
    assert not dlg.go.isEnabled() and dlg.warnings.isVisible()
    assert "No visible" in dlg.details.toPlainText()
    dlg.close_button.click()
    assert not win.moves


def test_signature_warning_stays_visible_without_duplication(win):
    warning = "Signature fields may be empty. Signatures have not been verified."
    dlg = open_fields(win, dict(fields=[field(kind="Signature")], warnings=[warning]))
    assert warning in dlg.notice.text() and not dlg.warnings.isVisible()


def test_generated_pdf_metadata_but_no_values_in_dialog(win, tmp_path):
    from contextlib import closing
    from threading import Event

    from reportlab.pdfgen.canvas import Canvas

    from core.engine import Session
    from core.form_fields import read

    path = tmp_path / "Registration.pdf"
    c = Canvas(str(path), pagesize=(360, 240), invariant=True)
    c.drawString(15, 210, "Registration")
    c.acroForm.textfield(
        name="Visitor", tooltip="Your name", value="Private", x=15, y=160, width=130, height=21
    )
    c.showPage()
    c.save()
    before = path.read_bytes()
    with closing(Session(path)) as session:
        data = read(session, Event(), None)
    assert "Private" not in str(data) and path.read_bytes() == before
    dlg = open_fields(win, data)
    assert dlg.model.rowCount() == 1 and dlg.model.index(0, 0).data() == "Your name"
    assert "Visitor" in dlg.details.toPlainText() and "Private" not in dlg.details.toPlainText()
    dlg.go.click()
    assert win.moves == [(0, [[15, 59, 145, 80]], "")]


def test_all_kinds_are_read_only_and_searchable(win):
    dlg = open_fields(win, dict(fields=[field(0, "", "", kind) for kind in KINDS], warnings=[]))
    assert not dlg.warnings.isVisible()
    for kind in KINDS:
        dlg.query.setText(kind.swapcase())
        assert dlg.model.rowCount() == 1
        assert dlg.model.index(0, 0).data() == "Unnamed field"
        assert dlg.model.index(0, 1).data() == kind
        assert dlg.model.index(0, 2).data() == "1"
    assert not win.edits and not win.moves


def test_large_filter_never_activates_previous_result(win):
    items = [field(0, str(i), "") for i in range(2100)]
    items[-1] = field(5, "last-page", "Final date")
    dlg = open_fields(win, dict(fields=items, warnings=[]))
    assert dlg.model.rowCount() == len(items)
    assert not dlg.table.indexWidget(dlg.model.index(0, 0))
    dlg.query.setText("Final")
    dlg.query.setText("Final date")
    dlg.accept()
    assert not win.moves and not dlg.go.isEnabled()
    wait(lambda: dlg.model.rowCount() == 1 and dlg.go.isEnabled())
    dlg.go.click()
    assert win.moves == [(5, [items[-1]["rect"]], "")]


def change(win, reason):
    if reason == "tab":
        win.active = False
    elif reason == "epoch":
        win.model.epoch += 1
    elif reason == "revision":
        win.state["revision"] += 1
    elif reason == "page":
        win.index += 1
    elif reason == "key":
        win.key = (5, win.index, 2.5, 1)
    elif reason == "flow":
        win.flow = object()
    elif reason == "bridge":
        win.bridge = Signals(win)
    elif reason == "dead":
        win.bridge.dead = True
    elif reason == "path":
        win.path = "different.pdf"
    elif reason in ("can_copy", "has_forms"):
        win.state[reason] = False
    else:
        setattr(win, reason, reason != "ready")


@pytest.mark.parametrize("reason", ["tab", "busy", "ready", "dead", "has_forms", "can_copy"])
def test_unavailable_inspection_never_starts(win, reason):
    change(win, reason)
    start(win)
    assert not win.calls


@pytest.mark.parametrize(
    "reason",
    [
        "tab",
        "epoch",
        "revision",
        "page",
        "flow",
        "key",
        "bridge",
        "dead",
        "path",
        "can_copy",
        "has_forms",
        "ready",
        "cancelling",
    ],
)
def test_late_reply_cannot_open_stale_dialog(win, reason):
    start(win)
    change(win, reason)
    win.answer(result())
    assert not win.findChildren(FormFields)


@pytest.mark.parametrize(
    "reason",
    [
        "tab",
        "epoch",
        "revision",
        "page",
        "key",
        "flow",
        "bridge",
        "dead",
        "path",
        "can_copy",
        "has_forms",
        "ready",
        "busy",
    ],
)
def test_stale_selection_never_moves_or_alters_search(win, reason):
    dlg = open_fields(win)
    change(win, reason)
    dlg.accept()
    assert not win.moves and win.last_query == "previous" and not win.edits
    assert not QApplication.activeModalWidget()


def test_nested_close_callback_rechecks_view(win):
    dlg = open_fields(win)
    dlg.accepted.connect(lambda: change(win, "tab"))
    dlg.go.click()
    assert not win.moves and win.last_query == "previous"


def test_worker_lost_closes_dialog_without_navigation(win):
    dlg = open_fields(win)
    win.bridge.fatal.emit("worker stopped")
    assert not dlg.isVisible() and not win.moves


@pytest.mark.parametrize(
    "entry",
    [
        {"index": -1},
        {"index": True},
        {"index": 6},
        {"read_only": "false"},
        {"required": 0},
        {"name": "a" * 513},
        {"label": ["other"]},
        {"value": "private"},
        {"kind": "Active"},
        {"rect": []},
        {"rect": [0, False, 20, 30]},
        {"rect": [0, 1, 20, float("nan")]},
        {"rect": [0, 1, float("inf"), 2]},
        {"rect": [-1, 1, 2, 3]},
        {"rect": [1, 2, 1, 3]},
        {"rect": [0, 1, 2, 2_000_001]},
    ],
)
def test_unsafe_result_not_partially_presented(entry):
    with pytest.raises(ValueError):
        verified(dict(fields=[field(), field(**entry)], warnings=[]), 6)


def test_unexpected_worker_reply_is_dismissed(win):
    start(win)
    win.answer(dict(fields=[field()], warnings=["Unexpected"] * 5))
    assert not win.findChildren(FormFields)
    assert "could not be verified" in win.notices[-1]


@pytest.mark.parametrize("dark", [False, True])
def test_keyboard_and_compact_layout(win, dark):
    dlg = open_fields(win, dark=dark)
    dlg.resize(462, 410)
    dlg.table.setFocus()
    QTest.qWait(25)
    if os.environ.get("PDFSUITE_FORM_CAPTURE"):
        folder = Path("build/form-desktop/previews")
        folder.mkdir(exist_ok=True, parents=True)
        name = f"{'dark' if dark else 'light'}-{round(dlg.devicePixelRatioF() * 100)}.png"
        assert dlg.grab().save(str(folder / name))
    assert dlg.width() <= 462 and dlg.height() <= 410
    for button in dlg.findChildren(QPushButton):
        assert button.width() >= button.sizeHint().width()
    for widget in (dlg.table, dlg.query, dlg.details, dlg.warnings, dlg.go, dlg.close_button):
        assert widget.isVisible() and dlg.rect().contains(widget.geometry())
    assert dlg.notice.height() >= dlg.notice.heightForWidth(dlg.notice.width())
    QTest.keyClick(dlg.table, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert dlg.query.hasFocus()
    QTest.keyClick(dlg.query, Qt.Key.Key_Tab)
    QTest.keyClick(dlg.table, Qt.Key.Key_Tab)
    assert dlg.go.hasFocus()
    QTest.keyClick(dlg.go, Qt.Key.Key_Escape)
    assert not win.moves


@pytest.mark.parametrize("continuous", [True, False])
def test_actual_window_centre_on_field_never_selects_search_match(app, tmp_path, continuous):
    win = Window()
    calls = []
    rect = [850, 690, 950, 736]

    def submit(action, callback, **opts):
        calls.append(action)
        if action == "form_fields":
            callback(dict(fields=[field(0, rect=rect)], warnings=[]))
        elif action == "render":
            image = QImage(96, 96, QImage.Format.Format_RGB888)
            image.fill(Qt.GlobalColor.white)
            callback(dict(index=0, size=[1200, 1100], image=image, words=[], zoom=opts["zoom"]))

    win.bridge.submit = submit
    win.path = tmp_path / "Synthetic.pdf"
    try:
        win.show()
        win.revision(
            dict(count=1, revision=0, can_copy=True, has_forms=True, reason="", dirty=False), False
        )
        wait(lambda: win.ready)
        if continuous:
            win.toggle_flow()
        win.search.setText("Visitor")
        win.last_query = "Visitor"
        win.canvas.hits = [[1, 2, 3, 4]]
        win.match_controls()
        assert win.select_result.isEnabled()
        start(win)
        dlg = win.findChild(FormFields)
        assert dlg is not None and dlg.go.isEnabled()
        dlg.go.click()
        assert win.canvas.hits == [rect] and not win.canvas.selected
        assert win.search.text() == "Visitor" and not win.select_result.isEnabled()
        assert win.paper.verticalScrollBar().value() > 0
        assert win.paper.horizontalScrollBar().value() > 0
        assert not win.state["dirty"] and "edit" not in calls
        win.escape()
        assert not win.canvas.hits
    finally:
        win.close()
        win.deleteLater()
        QTest.qWait(10)
