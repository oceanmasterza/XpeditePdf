"""Generated display-page previews. No spreadsheet application or live picker."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QAccessible, QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from apps.table_choice import TableChoice, column, start, target, verified
from apps.theme import style
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import Host, wait
from tests.test_text_choice import app as app


@pytest.fixture
def parent(app, monkeypatch):
    win = Host()
    win.state.update(can_copy=True, dirty=False, undo=False, count=6)
    win.active = True
    win.navigation = SimpleNamespace(active=lambda: win.active)
    win.flow = None
    win.key = (5, 3, 1.25, 1.0)
    win.cancelling = False
    style(win, False)
    win.show()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: ("output", ""))
    yield win
    for dlg in win.findChildren(TableChoice):
        dlg.pending = False
        dlg.reject()
    win.close()
    win.deleteLater()
    QTest.qWait(10)


def payload():
    image = QImage(1200, 800, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.white)
    with QPainter(image) as p:
        p.fillRect(QRect(40, 60, 440, 120), QColor("#c23834"))
        p.fillRect(QRect(500, 300, 680, 480), QColor("#007b64"))
    return dict(
        index=3,
        revision=5,
        size=[600, 400],
        image=image,
        width=1200,
        height=800,
        tables=[
            dict(
                token="a" * 64, box=[20, 30, 240, 90], rows=[["Name", "Month"], ["Harbour", "0012"]]
            ),
            dict(
                token="b" * 64,
                box=[250, 150, 590, 390],
                rows=[
                    ["Asset", "Units", "Location"],
                    ["=1+1", "", "<b>literal</b>"],
                    ["A\nB", "03.07", "東京"],
                ],
            ),
        ],
    )


def review(win, data=None):
    start(win)
    assert win.calls[-1] == ("table_preview", dict(index=3, revision=5))
    win.answer(data or payload())
    dlg = win.findChild(TableChoice)
    wait(lambda: dlg.isVisible() and dlg.combo.hasFocus())
    return dlg


def test_explicit_second_table_native_picker_and_success(parent, monkeypatch):
    data = payload()
    dlg = review(parent, data)
    assert dlg.combo.accessibleName() == "Table to export"
    assert dlg.source.accessibleName() == "Source table"
    assert dlg.table.accessibleName() == "Worksheet preview"
    assert dlg.value.accessibleName() == "Selected cell text"
    assert dlg.address.text() == "A1" and dlg.value.toPlainText() == "Name"
    picture = dlg.source.picture.pixmap().toImage()
    assert picture.size() == QRect(40, 60, 440, 120).size()
    assert picture.pixelColor(0, 0) == picture.pixelColor(439, 119) == QColor("#c23834")
    QTest.keyClick(dlg.combo, Qt.Key.Key_Down)
    assert dlg.combo.currentIndex() == 1
    picture = dlg.source.picture.pixmap().toImage()
    assert picture.size() == QRect(500, 300, 680, 480).size()
    assert picture.pixelColor(0, 0) == picture.pixelColor(679, 479) == QColor("#007b64")
    assert dlg.table.currentIndex().data() == "Asset"
    assert dlg.model.rowCount() == dlg.model.columnCount() == 3
    dlg.table.setFocus()
    QTest.keyClick(dlg.table, Qt.Key.Key_Down)
    assert dlg.value.toPlainText() == "=1+1"
    QTest.keyClick(dlg.table, Qt.Key.Key_Right)
    assert dlg.address.text() == "B2" and dlg.value.toPlainText() == ""
    QTest.keyClick(dlg.table, Qt.Key.Key_Right)
    assert dlg.value.toPlainText() == "<b>literal</b>"
    assert not dlg.table.currentIndex().flags() & Qt.ItemFlag.ItemIsEditable
    assert dlg.value.isReadOnly()
    # A late external change to the reply must not alter the selected cells or token.
    data["tables"][1]["rows"][1][2] = "stale"
    data["tables"][1]["token"] = "a" * 64
    assert dlg.table.currentIndex().data() == "<b>literal</b>"

    def picker(owner, title, name, pattern, options):
        assert owner is dlg and title == "Save XLSX"
        assert Path(name).name == "sample - page 4 table 2.xlsx"
        assert "*.xlsx" in pattern and options & QFileDialog.Option.DontConfirmOverwrite
        return "reviewed", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    QTest.keyClick(dlg.table, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert parent.calls[-1] == (
        "table_save",
        dict(index=3, revision=5, path="reviewed.xlsx", token="b" * 64),
    )
    assert not dlg.combo.isEnabled() and not dlg.save.isEnabled()
    parent.answer(dict(rows=3, columns=3))
    assert parent.notices[-1] == "Exported 3 rows and 3 columns to Excel."
    assert dlg.closed and not parent.edits and not parent.state["dirty"]


def test_cancel_in_picker_then_export_failure_and_retry(parent, monkeypatch):
    dlg = review(parent)
    paths = iter(["", "bad.xls", "once.xlsx", "twice.XLSX"])
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (next(paths), ""))
    dlg.accept()
    dlg.accept()
    assert len(parent.calls) == 1 and dlg.save.isEnabled()
    dlg.accept()
    first = parent.reply
    QTest.keyClick(dlg, Qt.Key.Key_Escape)
    dlg.reject()
    assert parent.cancelled == 1 and dlg.isVisible()
    parent.answer(dict(problem="<b>Cancelled</b>"))
    assert dlg.problem.toPlainText() == "<b>Cancelled</b>" and dlg.problem.isReadOnly()
    assert dlg.save.isEnabled()
    dlg.accept()
    assert parent.calls[-1][1]["path"] == "twice.XLSX"
    first(dict(rows=2, columns=2))
    assert dlg.pending and not dlg.closed
    parent.answer(dict(rows=2, columns=2))
    assert dlg.closed


def test_native_error_with_long_unbroken_path_keeps_narrow_preview_and_retry(parent):
    dlg = review(parent)
    dlg.resize(490, 450)
    dlg.accept()
    message = "File already in use  " + "M" * 291 + ".xlsx"
    parent.answer(dict(problem=message))
    QTest.qWait(20)
    assert dlg.problem.toPlainText() == message and dlg.problem.isVisible()
    assert dlg.problem.verticalScrollBar().maximum() > 0
    assert dlg.width() <= 490 and dlg.height() <= 450
    assert dlg.save.isVisible() and dlg.save.isEnabled()
    dlg.accept()
    assert not dlg.problem.isVisible() and not dlg.problem.toPlainText()
    parent.answer(dict(rows=2, columns=2))
    assert dlg.closed


def test_print_warning_follows_table_and_survives_error_and_retry(parent):
    data = payload()
    text = "\n".join(f"Line {n:02d}" for n in range(1, 49))
    data["tables"][1]["rows"][2][2] = text
    data["tables"][1]["clip_cells"] = ["C3"]
    dlg = review(parent, data)
    assert not dlg.warning.isVisible() and not dlg.warning.toPlainText()
    data["tables"][1]["clip_cells"][0] = "B1"
    dlg.combo.setCurrentIndex(1)
    assert dlg.warning.isVisible() and dlg.warning.isReadOnly()
    assert QAccessible.queryAccessibleInterface(dlg.warning).text(QAccessible.Text.Name) == (
        "Print warning"
    )
    notice = dlg.warning.toPlainText()
    assert "C3" in notice and "408 pt" in notice and "full text" in notice
    dlg.table.setCurrentIndex(dlg.model.index(2, 2))
    assert dlg.value.toPlainText() == text
    dlg.combo.setCurrentIndex(0)
    assert not dlg.warning.isVisible() and not dlg.warning.toPlainText()
    dlg.combo.setCurrentIndex(1)
    dlg.accept()
    parent.answer(dict(problem="Already in use"))
    assert dlg.problem.toPlainText() == "Already in use" and dlg.problem.isVisible()
    assert dlg.warning.isVisible() and dlg.warning.toPlainText() == notice
    dlg.accept()
    parent.answer(dict(rows=3, columns=3))
    assert dlg.closed and not parent.edits


def test_print_warning_bounds_many_addresses_on_narrow_screen(parent):
    data = payload()
    rows = [["X\n" * 24] * 30 for _ in range(30)]
    cells = [f"{column(j)}{i}" for i in range(1, 31) for j in range(30)]
    data["tables"][0].update(rows=rows, clip_cells=cells)
    dlg = review(parent, data)
    dlg.resize(490, 450)
    QTest.qWait(20)
    assert dlg.width() <= 490 and dlg.height() <= 450
    assert dlg.save.isVisible() and dlg.save.isEnabled()
    assert dlg.warning.verticalScrollBar().maximum() > 0
    assert ", ".join(cells) in dlg.warning.toPlainText()
    dlg.warning.setFocus()
    QTest.keyClick(dlg.warning, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
    bar = dlg.warning.verticalScrollBar()
    assert bar.value() == bar.maximum()


@pytest.mark.parametrize("point", ["preview", "picker"])
@pytest.mark.parametrize(
    "change",
    ["page", "epoch", "revision", "copy", "dirty", "undo", "reason", "tab", "stopped", "key"],
)
def test_never_export_a_stale_page_or_view(parent, monkeypatch, point, change):
    def mutate(*args, **kw):
        if change == "page":
            parent.index += 1
        elif change == "epoch":
            parent.model.epoch += 1
        elif change == "revision":
            parent.state["revision"] += 1
        elif change == "copy":
            parent.state["can_copy"] = False
        elif change == "tab":
            parent.active = False
        elif change == "stopped":
            parent.bridge.dead = True
        elif change == "key":
            parent.key = None
        else:
            parent.state[change] = True
        return "stale.xlsx", ""

    if point == "preview":
        start(parent)
        mutate()
        parent.answer(payload())
        assert parent.findChild(TableChoice) is None
    else:
        dlg = review(parent)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", mutate)
        dlg.accept()
        assert dlg.expired and not dlg.save.isEnabled()
    assert len(parent.calls) == 1 and not parent.edits


@pytest.mark.parametrize(
    "reply", [None, {}, dict(rows=3, columns=2), dict(rows=True, columns=2), dict(problem=1)]
)
def test_do_not_acknowledge_unknown_exports(parent, reply):
    dlg = review(parent)
    dlg.accept()
    parent.answer(reply)
    assert dlg.expired and not dlg.save.isEnabled()
    assert not any(s.startswith("Exported") for s in parent.notices)


@pytest.mark.parametrize("before_reply", [True, False])
def test_slow_cancel_keeps_tab_busy_and_allows_dismissing_preview(parent, before_reply):
    dlg = review(parent)
    dlg.save.click()
    dlg.cancel.click()
    dlg.reject()
    assert dlg.grace.interval() == 10_000 and not dlg.cancel.isEnabled()
    assert dlg.isVisible() and parent.busy and parent.cancelled == 1
    dlg.grace.start(10)
    wait(dlg.cancel.isEnabled)
    assert dlg.cancel.text() == "Dismiss preview"
    assert not dlg.save.isEnabled() and parent.busy
    if before_reply:
        dlg.cancel.click()
        assert dlg.closed and parent.busy
        QTest.qWait(20)
        parent.answer(dict(rows=2, columns=2))
        assert "after dismissal" in parent.notices[-1]
    else:
        parent.answer(dict(problem="Export cancelled."))
        assert dlg.cancel.text() == "Close" and dlg.save.isEnabled() and dlg.isVisible()
    assert parent.cancelled == 1 and not parent.busy


def test_preset_and_worker_cancellation(parent):
    parent.state["undo"] = True
    start(parent)
    assert not parent.calls
    parent.state["undo"] = False
    start(parent)
    parent.cancelling = True
    parent.answer(payload())
    assert parent.findChild(TableChoice) is None
    parent.cancelling = False
    dlg = review(parent)
    dlg.accept()
    parent.busy = False
    parent.bridge.failed.emit("Cancelled")
    assert dlg.save.isEnabled()
    parent.bridge.fatal.emit("Worker unavailable")
    assert dlg.expired and not dlg.save.isEnabled()


@pytest.mark.parametrize(
    "state,advice",
    [
        (dict(undo=True), "save and reopen a copy"),
        (dict(dirty=True), "save and reopen a copy"),
        (dict(reason="Forms or signatures present"), "unrestricted PDF"),
        (dict(can_copy=False), "allows copying"),
    ],
)
def test_edited_or_restricted_export_explains_how_to_use_an_unedited_source(parent, state, advice):
    parent.state.update(state)
    start(parent)
    assert not parent.calls and not parent.edits
    assert "unedited" in parent.notices[-1] and advice in parent.notices[-1]
    parent.state.update(undo=False, dirty=False, reason="", can_copy=True, redo=True)
    start(parent)
    assert parent.calls == [("table_preview", dict(index=3, revision=5))]


def test_refuse_malformed_boxes_grids_and_unbounded_text(parent):
    before = target(parent)
    item = payload()
    table = item["tables"][0]
    bad = [
        dict(index=2),
        dict(revision=6),
        dict(size=[0, 400]),
        dict(size=[float("nan"), 400]),
        dict(width=1201),
        dict(height=801),
        dict(image=QImage()),
        dict(tables=[]),
        dict(tables=[table] * 33),
        dict(tables=[table] * 2),
        dict(unexpected="metadata"),
    ]
    for changed in [
        dict(clip_cells="A1"),
        dict(clip_cells=["A1", "A1"]),
        dict(clip_cells=["C1"]),
        dict(clip_cells=["A3"]),
        dict(clip_cells=[None]),
        dict(clip_cells=["B2\nC3"]),
        dict(box=[0, 0, 601, 4]),
        dict(box=[0, 0, 0, 1]),
        dict(box=[1, 1, 2, float("inf")]),
        dict(token="A" * 64),
        dict(token="a" * 63),
        dict(rows=[["a", "b"]]),
        dict(rows=[["a"], ["b"]]),
        dict(rows=[["a", "b"], ["c"]]),
        dict(rows=[["a", "b"], ["c", 1]]),
        dict(rows=[["a", "b"], ["c", "\0"]]),
        dict(rows=[[""] * 129] * 2),
        dict(rows=[["", ""]] * 257),
        dict(rows=[[""] * 10] * 91),
        dict(rows=[["東" * 12000, "漢" * 12000]] * 2),
    ]:
        bad.append(dict(tables=[table | changed]))
    five = [
        table | dict(token=f"{n:064x}", rows=[["a" * 30000, "b" * 30000]] * 2) for n in range(5)
    ]
    bad.append(dict(tables=five))
    for alteration in bad:
        with pytest.raises(ValueError):
            verified(item | alteration, before)
    assert len(verified(item | dict(tables=five[:4]), before)[1]) == 4


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("size", [(490, 450), (760, 435), (980, 650)])
def test_dense_grid_scrollable_with_keyboard_and_full_text(parent, dark, size):
    parent.dark = dark
    style(parent, dark)
    data = payload()
    rows = [["Name"] * 128 for _ in range(7)]
    rows[-1][-1] = "末尾" + " 9" * 300
    data["tables"][0]["rows"] = rows
    dlg = review(parent, data)
    dlg.resize(*size)
    QTest.qWait(20)
    assert dlg.width() <= size[0] and dlg.height() <= size[1]
    assert dlg.source.viewport().height() > 35
    assert dlg.table.viewport().height() >= dlg.table.rowHeight(0)
    assert dlg.table.horizontalScrollBar().maximum() > 0
    assert (
        dlg.combo.rect().width()
        > dlg.combo.fontMetrics().horizontalAdvance(dlg.combo.currentText()) + 18
    )
    assert dlg.save.rect().width() >= dlg.save.fontMetrics().horizontalAdvance(dlg.save.text()) + 18
    interface = QAccessible.queryAccessibleInterface(dlg.table)
    assert interface.text(QAccessible.Text.Name) == "Worksheet preview"
    assert [column(index) for index in [0, 25, 26, 127]] == ["A", "Z", "AA", "DX"]
    dlg.table.setFocus()
    QTest.keyClick(dlg.table, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
    assert dlg.address.text() == "DX7" and dlg.value.toPlainText() == rows[-1][-1]
    assert dlg.table.horizontalScrollBar().value() > 0
    dlg.actual.click()
    assert dlg.source.picture.width() == 440
    QTest.keyClick(dlg, Qt.Key.Key_Escape)
    assert dlg.closed


def test_ledger_fits_after_switch_and_stacking_enlarges_source(parent):
    import pymupdf as pdf

    from benchmarks.ledger import CREWS, DISPATCH, sheet

    with pdf.open(stream=sheet(), filetype="pdf") as original:
        pix = original[0].get_pixmap(matrix=pdf.Matrix(2, 2), alpha=False)
        image = QImage(
            pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
        ).copy()
    data = payload()
    data.update(size=[540, 648], image=image, width=image.width(), height=image.height())
    data["tables"][0].update(box=[34, 188, 506, 281], rows=CREWS)
    data["tables"][1].update(box=[34, 346, 506, 501], rows=DISPATCH)
    dlg = review(parent, data)
    dlg.resize(764, 650)
    for selected in (1, 0, 1):
        dlg.combo.setCurrentIndex(selected)
        QTest.qWait(20)
        assert dlg.table.horizontalScrollBar().maximum() == 0
        for n, values in enumerate(zip(*data["tables"][selected]["rows"], strict=True)):
            assert (
                dlg.table.columnWidth(n)
                >= max(dlg.table.fontMetrics().horizontalAdvance(s) for s in values) + 18
            )
    original = dlg.source.picture.width()
    dlg.stack.click()
    QTest.qWait(20)
    assert dlg.source.picture.width() >= 1.8 * original
    assert dlg.source.verticalScrollBar().maximum() == 0
    assert dlg.table.verticalScrollBar().maximum() == 0
    assert dlg.table.horizontalScrollBar().maximum() == 0
    dlg.stack.click()
    QTest.qWait(20)
    assert dlg.table.horizontalScrollBar().maximum() == 0 and dlg.source.picture.width() == original
