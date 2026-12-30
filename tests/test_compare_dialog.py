"""Paired review through both Windows document modes and late worker replies."""

import os
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pymupdf as pdf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

from apps.bridge import Bridge
from apps.compare_dialog import PairPages, start
from apps.compare_report import Comparison, checked_image
from tests.test_compare import field_notes
from tests.test_desktop import wait
from tests.test_ink import _ticket
from tests.test_ink_notice import _page
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def capture(dialog, name):
    if folder := os.getenv("PDF_TEST_COMPARE"):
        assert dialog.grab().save(str(Path(folder) / f"{name}.png"))


def pick(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))


@pytest.mark.parametrize("editor", [False, True])
def test_real_comparison(shell, tmp_path, monkeypatch, editor):
    source, selected = tmp_path / "Survey 814.pdf", tmp_path / "Revision B.pdf"
    original, other = field_notes(source), field_notes(selected, True)
    (win,) = shell.open_paths(source)
    ready(win)
    if editor:
        win.switch.click()
        win.toggle_theme()
    state = win.state.copy()
    pick(monkeypatch, selected)
    menu = win.build_documents_menu()
    action = next(a for a in menu.actions() if a.text().startswith("Compare PDFs"))
    assert action.isEnabled()
    action.trigger()
    menu.deleteLater()
    wait(lambda: win.review_dialog is not None)
    dialog = win.review_dialog
    wait(lambda: not dialog.view.canvas.image.isNull())
    assert dialog.table.hasFocus() and dialog.page == 1
    assert dialog.report.codes == "=DDDD=DDGG"
    assert dialog.table.horizontalScrollBar().maximum() == 0
    assert dialog.view.canvas.boxes and dialog.report.rowCount() == 8
    dialog.resize(1010, 572)
    QTest.qWait(40)
    capture(dialog, f"status-{editor}")
    QTest.keyClick(dialog.table, Qt.Key.Key_Down)
    QTest.keyClick(dialog.table, Qt.Key.Key_Down)
    wait(lambda: bool(dialog.view.canvas.boxes))
    assert dialog.page == 3
    capture(dialog, f"beacon-{editor}")
    dialog.resize(640, 320)
    QTest.qWait(40)
    capture(dialog, f"compact-{editor}")
    assert dialog.width() <= 640 and dialog.height() <= 320
    assert dialog.table.horizontalScrollBar().maximum() == 0
    dialog.findings.click()
    assert dialog.report.rowCount() == 10 and dialog.page == 3
    QTest.keyClick(dialog.table, Qt.Key.Key_Home)
    wait(lambda: not dialog.view.canvas.image.isNull())
    assert dialog.page == 0 and not dialog.view.outlines.isEnabled()
    dialog.findings.click()
    assert dialog.page == 1
    QTest.keyClick(dialog.table, Qt.Key.Key_End)
    wait(lambda: not dialog.view.canvas.image.isNull())
    assert dialog.page == 9 and not dialog.view.outlines.isEnabled()
    QTest.keyClick(dialog.table, Qt.Key.Key_Return)
    ready(win)
    assert win.index == 9 and win.review_dialog is None and win.state == state
    assert source.read_bytes() == original and selected.read_bytes() == other


def test_replaced_second_file_does_not_mix_results(shell, tmp_path, monkeypatch):
    source, selected = tmp_path / "Survey.pdf", tmp_path / "Archive" / "Survey.pdf"
    selected.parent.mkdir()
    field_notes(source)
    field_notes(selected, True)
    (win,) = shell.open_paths(source)
    ready(win)
    pick(monkeypatch, selected)
    win.compare_pdfs()
    wait(lambda: win.review_dialog is not None)
    dialog = win.review_dialog
    wait(lambda: not dialog.view.canvas.image.isNull())
    selected.unlink()
    field_notes(selected)
    QTest.keyClick(dialog.table, Qt.Key.Key_Down)
    wait(lambda: "unavailable" in dialog.view.canvas.message)
    assert dialog.view.canvas.image.isNull()
    assert dialog.expired and dialog.table.isHidden() and not dialog.go.isEnabled()
    assert "expired" in dialog.summary.text() and "expired" in win.note.text()
    QTest.keyClick(dialog.dismiss, Qt.Key.Key_Escape)
    assert win.review_dialog is None and win.index == 0


def report(codes="=D=DG", count=5, **opts):
    return (
        dict(working=count, selected=len(codes), codes=codes, revision=0, stamp=[1, 2, 3, 4, 5])
        | opts
    )


@pytest.fixture
def queued(reader, monkeypatch):
    shell, win, reply = reader
    reply(win, 0)(_page(0))
    sent = []
    monkeypatch.setattr(Bridge, "submit", lambda _, key, cb, **args: sent.append((key, cb, args)))
    pick(monkeypatch, "test.pdf")
    return shell, win, sent


def test_reject_stale_and_cancelled_scans(queued, monkeypatch):
    shell, win, sent = queued
    for option in ({"can_copy": False}, {"reason": "Protected"}):
        with monkeypatch.context() as patch:
            for name, value in option.items():
                patch.setitem(win.state, name, value)
            win.compare_pdfs()
            assert not sent
    win.compare_pdfs()
    win.compare_pdfs()
    assert len(sent) == 1 and sent[0][0] == "compare"
    interrupts = []
    monkeypatch.setattr(win.bridge, "interrupt", lambda: interrupts.append(True))
    win.cancel_job()
    sent.pop()[1](report())
    assert interrupts and win.review_dialog is None and "cancelled" in win.note.text()
    win.compare_pdfs()
    sent.pop()[1](report(revision=1))
    assert win.review_dialog is None and "Incomplete" in win.note.text()
    win.compare_pdfs()
    win.open_generation += 1
    sent.pop()[1](report())
    assert win.review_dialog is None
    win.compare_pdfs()
    receive = sent.pop()[1]
    shell.tabs.setCurrentWidget(shell._add(False))
    receive(report())
    assert win.review_dialog is None


def test_picker_guard(queued, monkeypatch):
    shell, win, sent = queued

    def switch(*_):
        shell.tabs.setCurrentWidget(shell._add(False))
        return "other.pdf", ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", switch)
    win.compare_pdfs()
    assert win.review_dialog is None and not sent


def pixels(**opts):
    image = QImage(16, 6, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.blue)
    return (
        dict(
            index=1,
            code="D",
            revision=0,
            width=16,
            height=6,
            left=[8, 6],
            right=[8, 6],
            image=image,
            boxes=[[0, 0, 1, 2]],
        )
        | opts
    )


def test_late_previews_missing_page_and_close(queued):
    _, win, sent = queued
    win.compare_pdfs()
    sent.pop()[1](report("=DX==S"))
    d = win.review_dialog
    wait(lambda: bool(sent))
    name, first, args = sent.pop()
    assert name == "compare_preview" and args["index"] == 1
    QTest.keyClick(d.table, Qt.Key.Key_Down)
    first(pixels())
    assert d.page == 2 and d.view.canvas.image.isNull()
    assert "Could not" in d.view.canvas.message
    QTest.keyClick(d.table, Qt.Key.Key_End)
    wait(lambda: bool(sent))
    assert not d.go.isEnabled()
    QTest.keyClick(d.table, Qt.Key.Key_Return)
    d.accept()
    assert d.isVisible() and d.page == 5 and win.index == 0
    _, late, args = sent.pop()
    assert args["code"] == "S" and args["index"] == 5
    d.reject()
    QTest.qWait(20)
    late(pixels(code="S", index=5, boxes=[], left=[0, 0]))
    assert win.review_dialog is None and win.index == 0


@pytest.mark.parametrize(
    "args",
    [
        {"index": True},
        {"revision": False},
        {"code": "X"},
        {"height": 9},
        {"width": 17},
        {"boxes": []},
        {"boxes": [[1, 1, 0, 2]]},
        {"boxes": [[0, 0, 9, 4]]},
        {"boxes": [[0, False, 1, 1]]},
        {"right": [0, 0]},
        {"right": [1, 2], "left": [1, 2]},
        {"image": QImage(16, 6, QImage.Format.Format_ARGB32)},
        {"left": [8, 7]},
        {"left": [8, 3]},
        {"image": None},
    ],
)
def test_bad_pixels(args):
    assert checked_image(pixels(**args), 1, "D", 0) is None
    assert checked_image(pixels(), 1, "D", 0) is not None


@pytest.mark.parametrize(
    "args",
    [
        {"revision": False},
        {"working": 4},
        {"selected": False},
        {"selected": 6},
        {"stamp": 1},
        {"stamp": [True, 2, 3, 4, 5]},
        {"codes": "==S=="},
        {"codes": "==Y=="},
        {"codes": "=DDDDW"},
        {"codes": "==DD"},
        {"codes": "DDDDWW", "selected": 4},
    ],
)
def test_bad_report(args):
    with pytest.raises(ValueError):
        Comparison(report(**args), 5, 0)


def test_million_sparse_and_dense_findings():
    codes = "=" * 2560 + "D" * 997438 + "=X"
    model = Comparison(report(codes, len(codes)), len(codes), 0)
    assert len(codes) == 1000000
    assert model.rowCount() == 997439 and model.page(0) == 2560
    assert model.page(997438) == 999999
    assert model.set_filtered(False, 999999) == 999999
    assert model.page(0) == 0 and model.page(999999) == 999999
    assert model.set_filtered(True, 999998) == 997438
    assert model.page(511) == 3071 and model.page(512) == 3072
    assert len(model._numbers) <= 1024


@pytest.mark.parametrize(
    "data",
    [
        report(),
        report(align=1),
        report(align=None),
        report(align=True, codes="=S==="),
        report(align=True, codes="=W==="),
        report(align=True, codes="=Z==="),
        report(align=True, codes="=" * 5 + "S" * 9996, selected=10001),
    ],
)
def test_invalid_alignment(data):
    with pytest.raises(ValueError):
        Comparison(data, 5, 0, align=True)


def test_alignment_requires_opt_in_and_bounded_input(queued, monkeypatch):
    with pytest.raises(ValueError):
        Comparison(report(align=True), 5, 0)
    _, win, sent = queued
    monkeypatch.setitem(win.state, "count", 10001)
    start(win, align=True)
    assert "10,000" in win.note.text() and not sent


def test_aligned_indices_across_blocks():
    codes = "S" * 9999 + "=" + "W" * 9999
    model = Comparison(report(codes, 10000, selected=10000, align=True), 10000, 0, align=True)
    assert model.rowCount() == 19998
    assert model.pair(model.page(9998)) == (None, 9998)
    assert model.pair(model.page(9999)) == (1, None)
    assert model.pair(model.page(19997)) == (9999, None)
    model.set_filtered(False, 9999)
    assert model.pair(model.page(9999)) == (0, 9999)
    assert model.index(9999, 1).data() == "10,000"


@pytest.mark.parametrize("pair", [None, [True, 0], [0, 1], [1, 0, None], [1.0, 0]])
def test_preview_rejects_wrong_pair(pair):
    assert checked_image(pixels(pair=pair), 1, "D", 0, pair=[1, 0]) is None
    assert checked_image(pixels(pair=pair), 1, "D", 0) is None


def _choose_pair(dialog, working, disk):
    dialog.pair_button.click()
    choice = QApplication.activeModalWidget()
    assert isinstance(choice, PairPages)
    choice.working.setValue(working)
    choice.disk.setValue(disk)
    choice.apply.click()


@pytest.mark.parametrize("reset", [True, False])
def test_manual_pair_rechecks_revised_first_sheet(shell, tmp_path, monkeypatch, reset):
    from tests.test_compare_align import edition

    source, disk = tmp_path / "Before.pdf", tmp_path / "After.pdf"
    with edition("ABC") as left, edition("ZYBC") as right:
        left.save(source)
        right.save(disk)
    original = source.read_bytes(), disk.read_bytes()
    (win,) = shell.open_paths(source)
    ready(win)
    pick(monkeypatch, disk)
    start(win, align=True)
    wait(lambda: win.review_dialog is not None)
    first = win.review_dialog
    assert first.report.codes == "DS=="
    first.pair_button.click()
    choice = QApplication.activeModalWidget()
    assert (choice.working.maximum(), choice.disk.maximum()) == (3, 4)
    capture(choice, "pair-selection")
    assert not choice.reset.isEnabled()
    choice.cancel.setFocus()
    QTest.keyClick(choice.cancel, Qt.Key.Key_Return)
    assert win.review_dialog is first
    _choose_pair(first, 1, 2)
    wait(lambda: win.review_dialog is not None and win.review_dialog is not first)
    pinned = win.review_dialog
    assert pinned.report.codes == "SD=="
    assert pinned.report.pair(pinned.page) == (0, 1)
    assert not pinned.findings.isChecked()
    pinned.resize(640, 320)
    wait(lambda: not pinned.view.canvas.image.isNull())
    QTest.qWait(40)
    capture(pinned, "manual-compact")
    assert pinned.width() == 640 and pinned.height() == 320
    if reset:
        pinned.pair_button.click()
        choice = QApplication.activeModalWidget()
        assert choice.reset.isEnabled()
        choice.reset.setFocus()
        QTest.keyClick(choice.reset, Qt.Key.Key_Enter)
        wait(lambda: win.review_dialog is not None and win.review_dialog is not pinned)
        assert win.review_dialog.pin is None and win.review_dialog.report.codes == "DS=="
        win.review_dialog.reject()
    else:
        target = tmp_path / "manual.csv"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(target), ""))
        pinned.findings.click()
        pinned.export.click()
        ready(win)
        lines = target.read_bytes().splitlines()
        assert len(lines) == 5 and b"working page 1 with disk page 2" in lines[0]
        assert lines[2] == b"1,2,Appearance differs"
    assert win.review_dialog is None and not win.state["dirty"]
    assert original == (source.read_bytes(), disk.read_bytes())


@pytest.mark.parametrize("fault", ["stamp", "missing", "epoch", "cancel", "equal"])
def test_manual_pair_reply_and_focus(queued, monkeypatch, fault):
    _, win, sent = queued
    start(win, align=True)
    sent.pop()[1](report("S=====", align=True))
    d = win.review_dialog
    _choose_pair(d, 2, 3)
    wait(lambda: bool(sent))
    name, cb, opts = sent.pop()
    assert name == "compare" and opts["pin"] == [1, 2] and opts["stamp"] == [1, 2, 3, 4, 5]
    data = report("S=====", align=True)
    if fault == "stamp":
        data["stamp"][2] += 1
    elif fault == "missing":
        data["codes"] = "=====S"
    elif fault == "epoch":
        win.model.epoch += 1
    elif fault == "cancel":
        monkeypatch.setattr(win.bridge, "interrupt", lambda: None)
        win.cancel_job()
    cb(data)
    if fault == "equal":
        assert win.review_dialog.page == 2 and win.review_dialog.report.rowCount() == 6
        win.review_dialog.reject()
    assert win.review_dialog is None


def test_expired_preview_closes_pair_picker(queued):
    _, win, sent = queued
    start(win, align=True)
    sent.pop()[1](report("S=====", align=True))
    d = win.review_dialog
    wait(lambda: bool(sent))
    name, callback, _ = sent.pop()
    assert name == "compare_preview"
    d.pair_button.click()
    assert d.choice.isVisible()
    callback({})
    assert d.expired and d.choice is None and not d.pair_button.isEnabled()
    assert not sent
    d.reject()


def test_aligned_preview_and_working_jump(queued, monkeypatch):
    _, win, sent = queued
    start(win, align=True)
    name, cb, opts = sent.pop()
    assert name == "compare" and opts["align"] is True
    cb(report("=SD=WG", align=True, selected=5))
    d = win.review_dialog
    wait(lambda: bool(sent))
    name, cb, opts = sent.pop()
    assert name == "compare_preview" and opts["pair"] == [None, 1]
    cb(dict(index=1, code="S", revision=0, pair=[None, 1], unavailable=True))
    assert not d.go.isEnabled() and "unpaired page" in d.view.canvas.message
    assert d.summary.text() == "4 findings"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_opts: ("rows.csv", ""))
    d.export.click()
    name, cb, opts = sent.pop()
    assert name == "compare_csv" and opts["align"] is True
    cb({"occupied": True})
    assert not d.go.isEnabled()
    d.accept()
    assert win.review_dialog is d
    d.table.setCurrentIndex(d.report.index(1, 0))
    wait(lambda: bool(sent))
    _, cb, opts = sent.pop()
    assert opts["index"] == 2 and opts["pair"] == [1, 2]
    cb(pixels(index=2, pair=[1, 2]))
    assert d.go.isEnabled() and not d.view.canvas.image.isNull()
    assert "Working 2" in d.position.text() and "Disk 3" in d.position.text()
    d.findings.click()
    assert d.page == 2 and d.table.currentIndex().row() == 2
    assert [d.report.index(4, c).data() for c in range(3)] == ["4", "—", "Unpaired working"]
    d.accept()
    assert win.index == 1 and win.review_dialog is None


def test_aligned_preview_expires_on_missing_pair(queued):
    _, win, sent = queued
    start(win, align=True)
    sent.pop()[1](report(align=True))
    d = win.review_dialog
    wait(lambda: bool(sent))
    sent.pop()[1](pixels())
    assert d.expired and not d.export.isEnabled()
    d.reject()


def test_identical_templates_remain_visible_in_findings(shell, tmp_path, monkeypatch):
    source, selected = tmp_path / "Templates.pdf", tmp_path / "More templates.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((72, 72), "Unique cover")
        doc.new_page()
        doc.new_page()
        doc.save(source)
        doc.new_page()
        doc.save(selected)
    (win,) = shell.open_paths(source)
    ready(win)
    pick(monkeypatch, selected)
    win.compare_pdfs(align=True)
    wait(lambda: win.review_dialog is not None)
    d = win.review_dialog
    wait(lambda: not d.view.canvas.image.isNull())
    assert d.report.codes == "=RRS" and d.report.rowCount() == 3
    assert d.report.index(0, 2).data() == "Check pairing"
    assert d.go.isEnabled() and d.page == 1
    target = tmp_path / "templates.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_opts: (str(target), ""))
    d.export.click()
    ready(win)
    assert target.read_bytes().count(b"Looks alike but pairing is uncertain") == 2


def test_real_inserted_sheet_alignment_and_csv(shell, tmp_path, monkeypatch):
    source, selected = tmp_path / "Survey.pdf", tmp_path / "Updated.pdf"
    original = field_notes(source)
    with pdf.open(source) as doc:
        doc.new_page(pno=2).insert_text((72, 110), "Extra page")
        doc.save(selected)
    other = selected.read_bytes()
    (win,) = shell.open_paths(source)
    ready(win)
    pick(monkeypatch, selected)
    menu = win.build_documents_menu()
    action = next(a for a in menu.actions() if a.text().startswith("Compare PDFs with shifted"))
    assert action.isEnabled()
    action.trigger()
    menu.deleteLater()
    wait(lambda: win.review_dialog is not None)
    d = win.review_dialog
    wait(lambda: not d.view.canvas.image.isNull())
    assert d.report.codes == "==S========" and not d.go.isEnabled()
    assert d.summary.text() == "1 finding" and d.report.index(0, 2).data() == "Unpaired disk"
    assert d.view.canvas.sizes[0] == (0, 0)
    capture(d, "unpaired")
    d.findings.click()
    d.table.setCurrentIndex(d.report.index(3, 0))
    wait(lambda: not d.view.canvas.image.isNull())
    assert d.report.pair(d.page) == (2, 3)
    assert d.go.isEnabled() and d.table.horizontalScrollBar().maximum() == 0
    capture(d, "aligned")
    d.resize(640, 320)
    QTest.qWait(40)
    capture(d, "aligned-compact")
    assert d.width() <= 640 and d.height() <= 320
    target = tmp_path / "shifted.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_opts: (str(target), ""))
    d.export.click()
    ready(win)
    rows = target.read_bytes().splitlines()
    assert len(rows) == 12 and rows[3] == b",3,Unpaired disk page"
    assert rows[4].startswith(b"3,4,") and rows[-1].startswith(b"10,11,")
    assert win.review_dialog is None
    assert source.read_bytes() == original and selected.read_bytes() == other


def test_shifted_change_controls_fit_compact_window(shell, tmp_path, monkeypatch):
    from benchmarks.review_samples import generate

    source, revised, _ = generate(tmp_path)
    (win,) = shell.open_paths(source)
    ready(win)
    pick(monkeypatch, revised)
    menu = win.build_documents_menu()
    next(a for a in menu.actions() if a.text().startswith("Compare PDFs with shifted")).trigger()
    menu.deleteLater()
    wait(lambda: win.review_dialog is not None)
    dialog = win.review_dialog
    dialog.table.setCurrentIndex(dialog.report.index(1, 0))
    view = dialog.view
    wait(lambda: bool(view.canvas.boxes))
    assert dialog.report.pair(dialog.page) == (1, 2)
    for width, label in ((640, "Outline"), (1000, "Outline changes"), (640, "Outline")):
        dialog.resize(width, 320)
        QTest.qWait(40)
        assert dialog.width() == width and dialog.height() == 320
        assert view.outlines.text() == label
        assert view.outlines.accessibleName() == "Outline changes"
        for button in (view.outlines, view.next):
            assert button.isVisible() and view.rect().contains(button.geometry())
        assert view.outlines.geometry().right() < view.next.geometry().left()
        assert dialog.table.horizontalScrollBar().maximum() == 0
    capture(dialog, "shifted-change-compact")
    view.outlines.click()
    assert not view.outlines.isChecked()
    dialog.reject()


def test_return_respects_focus_and_hide_releases_owner(queued):
    _, win, sent = queued
    win.compare_pdfs()
    sent.pop()[1](report())
    d = win.review_dialog
    QTest.qWait(15)
    d.findings.setFocus()
    QTest.keyClick(d.findings, Qt.Key.Key_Return)
    assert not d.findings.isChecked() and win.index == 0 and d.isVisible()
    d.dismiss.setFocus()
    QTest.keyClick(d.dismiss, Qt.Key.Key_Return)
    assert win.review_dialog is None and win.index == 0
    win.compare_pdfs()
    sent.pop()[1](report())
    d = win.review_dialog
    d.hide()
    assert win.review_dialog is None


def test_preview_during_base_render(queued):
    _, win, sent = queued
    win.compare_pdfs()
    sent.pop()[1](report())
    d = win.review_dialog
    wait(lambda: bool(sent))
    _, cb, _ = sent.pop()
    win.cache.clear()
    win.render(keep_scroll=True)
    assert not win.ready and sent[-1][0] == "render"
    cb(pixels())
    sent.pop()[1](_page(0))
    assert not d.view.canvas.image.isNull() and d.current()
    d.reject()


def test_other_modal_keeps_focus(queued):
    shell, win, sent = queued
    win.compare_pdfs()
    picker = QDialog(shell)
    picker.open()
    try:
        sent.pop()[1](report())
        assert win.review_dialog is None
        assert QApplication.activeModalWidget() is picker
    finally:
        picker.reject()


def test_expired_all_equal_report(queued):
    _, win, sent = queued
    win.compare_pdfs()
    sent.pop()[1](report("====="))
    d = win.review_dialog
    wait(lambda: bool(sent))
    assert "No visible" in d.summary.text()
    sent.pop()[1]({"error": "file changed"})
    assert d.expired and d.table.isHidden()
    assert "expired" in d.summary.text() and not d.go.isEnabled()
    d.reject()
    assert "expired" in win.note.text()


def test_filtered_list_saves_all_rows_including_equal_pages(shell, tmp_path, monkeypatch):
    source, selected = tmp_path / "Working.pdf", tmp_path / "Selected.pdf"
    target = tmp_path / "All pages.csv"
    first, second = field_notes(source), field_notes(selected, True)
    (win,) = shell.open_paths(source)
    ready(win)
    pick(monkeypatch, selected)
    win.compare_pdfs()
    wait(lambda: win.review_dialog is not None)
    d = win.review_dialog
    wait(lambda: bool(d.view.canvas.boxes))
    assert d.report.rowCount() == 8
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_opts: ("", ""))
    d.export.click()
    assert d.isVisible()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_opts: (str(target), ""))
    d.export.setFocus()
    QTest.keyClick(d.export, Qt.Key.Key_Return)
    ready(win)
    assert target.exists() and win.review_dialog is None and win.index == 0
    lines = target.read_bytes().splitlines()
    assert len(lines) == 11 and lines[1] == lines[6].replace(b"6,6,", b"1,1,")
    assert b"Appearance differs" in lines[2]
    assert lines[-1] == b"10,10,Page size or rotation differs"
    assert source.read_bytes() == first and selected.read_bytes() == second
    if folder := os.getenv("PDF_TEST_COMPARE"):
        (Path(folder) / "comparison.csv").write_bytes(target.read_bytes())


@pytest.mark.parametrize("switch", [False, True])
def test_unmatched_spot_ink_keeps_other_findings(shell, tmp_path, monkeypatch, switch):
    shorter, longer = tmp_path / "Ticket.pdf", tmp_path / "Tickets.pdf"
    shorter.write_bytes(_ticket(False))
    with pdf.open(shorter) as doc, pdf.open(stream=_ticket(True), filetype="pdf") as other:
        doc.insert_pdf(other)
        doc.save(longer)
    working, chosen = (longer, shorter) if switch else (shorter, longer)
    (win,) = shell.open_paths(working)
    ready(win)
    pick(monkeypatch, chosen)
    win.compare_pdfs()
    wait(lambda: win.review_dialog is not None)
    d = win.review_dialog
    wait(lambda: "extra page" in d.view.canvas.message or d.expired)
    assert d.report.codes == ("=W" if switch else "=S")
    assert not d.expired and d.export.isEnabled() and d.go.isEnabled() == switch
    assert d.view.canvas.image.isNull()
    d.findings.click()
    QTest.keyClick(d.table, Qt.Key.Key_Home)
    wait(lambda: not d.view.canvas.image.isNull())
    d.reject()


@pytest.mark.parametrize("reply", [{}, {"rows": 4}, {"rows": 5.0}, {"rows": 5, "other": 1}])
def test_no_unchecked_csv_success(queued, monkeypatch, reply):
    _, win, sent = queued
    win.compare_pdfs()
    sent.pop()[1](report())
    d = win.review_dialog
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_opts: ("rows.csv", ""))
    d.export.click()
    job, cb, _ = sent.pop()
    assert job == "compare_csv"
    cb(reply)
    assert "Could not confirm" in win.note.text()


@pytest.mark.parametrize("stage", ["queued", "between", "running"])
def test_cancel_csv_during_preview_handoff(queued, monkeypatch, stage):
    _, win, sent = queued
    win.compare_pdfs()
    sent.pop()[1](report())
    d = win.review_dialog
    wait(lambda: bool(sent))
    bridge = win.bridge
    bridge.active, bridge.current, _ = sent.pop()
    assert bridge.active == "compare_preview"
    bridge.cancel = Event()
    bridge.pipe = Mock()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_opts: ("rows.csv", ""))
    d.export.click()
    action, callback, args = sent.pop()
    assert d.pending and action == "compare_csv"
    bridge.queue[(action,)] = (dict(action=action, **args), callback)

    # receive() clears current, then schedules the next pump on a zero timer.
    # A dismissal can be delivered on either side of that timer.
    if stage == "queued":
        d.dismiss.click()
    bridge.receive({"data": pixels()})
    assert bridge.current is None and d.view.canvas.image.isNull()
    if stage == "between":
        d.dismiss.click()
    bridge.pump()
    if stage == "running":
        d.dismiss.click()
    assert win.review_dialog is None and bridge.active == "compare_csv"
    assert bridge.cancel.is_set() and not bridge.cancel_pending
    bridge.receive({"error": "Export cancelled."})
    assert not win.busy and "cancelled" in win.note.text()


def test_filename_retry_preserves_comparison_row(shell, tmp_path, monkeypatch):
    source, selected = tmp_path / "Left.pdf", tmp_path / "Right.pdf"
    field_notes(source)
    field_notes(selected, True)
    (win,) = shell.open_paths(source)
    ready(win)
    pick(monkeypatch, selected)
    win.compare_pdfs()
    wait(lambda: win.review_dialog is not None)
    d = win.review_dialog
    QTest.keyClick(d.table, Qt.Key.Key_End)
    taken = tmp_path / "Taken.csv"
    taken.write_bytes(b"untouched")
    target = tmp_path / "Report"
    choices = iter((tmp_path / "Wrong.txt", taken, target))
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_args, **_opts: (str(next(choices)), "")
    )
    d.export.click()
    assert d.page == 9 and "ending" in d.position.text()
    d.export.click()
    wait(lambda: not d.pending)
    assert d.page == 9 and d.isVisible() and not win.busy and d.export.isEnabled()
    assert "already in use" in d.position.text() and taken.read_bytes() == b"untouched"
    wait(lambda: not d.view.canvas.image.isNull())
    d.export.click()
    ready(win)
    assert win.review_dialog is None and target.with_suffix(".csv").exists()
    assert taken.read_bytes() == b"untouched"


def test_inactive_window_does_not_take_focus(queued):
    shell, win, sent = queued
    win.compare_pdfs()
    other = QDialog()
    other.show()
    other.activateWindow()
    try:
        wait(lambda: QApplication.activeWindow() is other)
        sent.pop()[1](report())
        assert win.review_dialog is None and QApplication.activeWindow() is other
    finally:
        other.close()
        shell.activateWindow()


def test_multiple_manual_pairs_review_remove_and_export(shell, tmp_path, monkeypatch):
    from tests.test_compare_align import edition

    source, disk = tmp_path / "Working.pdf", tmp_path / "Disk.pdf"
    with edition("ABCDEF") as left, edition("ZABYCDXEF") as right:
        left.save(source)
        right.save(disk)
    original = source.read_bytes(), disk.read_bytes()
    (win,) = shell.open_paths(source)
    ready(win)
    pick(monkeypatch, disk)
    start(win, align=True)
    wait(lambda: win.review_dialog is not None)

    def updated(previous, pin, focus):
        wait(lambda: win.review_dialog is not None and win.review_dialog is not previous)
        current = win.review_dialog
        assert current.pin == pin
        assert "Manual pair" in current.position.text()
        assert current.report.labels[current.report.codes[current.page]] in current.position.text()
        assert current.report.pair(current.page) == focus
        return current

    auto = win.review_dialog
    _choose_pair(auto, 4, 6)
    first = updated(auto, [3, 5], (3, 5))
    first.pair_button.click()
    choice = first.choice
    assert choice.mode.currentIndex() == 1
    choice.working.setFocus()
    choice.working.selectAll()
    QTest.keyClick(choice.working, Qt.Key.Key_Backspace)
    assert not choice.apply.isEnabled()
    QTest.keyClick(choice.working, Qt.Key.Key_Return)
    assert first.choice is choice and not choice.apply.isEnabled()
    QTest.keyClicks(choice.working, "4")
    assert choice.apply.isEnabled()
    choice.mode.setCurrentIndex(0)
    assert not choice.apply.isEnabled() and not choice.remove.isEnabled()
    choice.working.setValue(2)
    choice.disk.setValue(7)
    capture(choice, "crossing")
    assert not choice.apply.isEnabled() and choice.problem.isVisible()
    choice.accept()
    assert first.choice is choice and choice.isVisible()
    choice.disk.setValue(3)
    choice.apply.click()
    second = updated(first, [[1, 2], [3, 5]], (1, 2))
    second.pair_button.click()
    choice = second.choice
    assert choice.mode.count() == 3
    choice.mode.setCurrentIndex(2)
    assert (choice.working.value(), choice.disk.value()) == (4, 6)
    capture(choice, "edit-two")
    assert choice.working.geometry().bottom() < choice.disk.geometry().top()
    choice.remove.click()
    third = updated(second, [1, 2], (1, 2))
    third.pair_button.click()
    choice = third.choice
    choice.mode.setCurrentIndex(0)
    choice.working.setValue(5)
    choice.disk.setValue(8)
    choice.apply.click()
    last = updated(third, [[1, 2], [4, 7]], (4, 7))
    target = tmp_path / "pairs.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(target), ""))
    last.export.click()
    ready(win)
    rows = target.read_bytes().splitlines()
    manual = [line for line in rows if b"Manual pair - " in line]
    assert [line.split(b",")[:2] for line in manual] == [[b"2", b"3"], [b"5", b"8"]]
    assert not win.state["dirty"]
    assert original == (source.read_bytes(), disk.read_bytes())


def test_multi_pair_reply_must_include_earlier_pair(queued):
    _, win, sent = queued
    start(win, align=True)
    sent.pop()[1](report("S=====", align=True))
    _choose_pair(win.review_dialog, 2, 3)
    wait(lambda: bool(sent))
    sent.pop()[1](report("S=====", align=True))
    d = win.review_dialog
    d.pair_button.click()
    d.choice.mode.setCurrentIndex(0)
    d.choice.working.setValue(4)
    d.choice.disk.setValue(5)
    d.choice.apply.click()
    wait(lambda: bool(sent))
    _, cb, opts = sent.pop()
    assert opts["pin"] == [[1, 2], [3, 4]]
    cb(report("==S===", align=True))
    assert win.review_dialog is None


def test_accessible_selection_drives_pairing_without_keyboard_focus(queued):
    from PySide6.QtCore import QItemSelectionModel

    _, win, sent = queued
    start(win, align=True)
    sent.pop()[1](report("S=====", align=True))
    dialog = win.review_dialog
    if dialog.findings.isChecked():
        dialog.findings.click()
    selection = dialog.table.selectionModel()
    flags = QItemSelectionModel.SelectionFlag
    selection.select(dialog.report.index(3, 0), flags.ClearAndSelect | flags.Rows)
    assert dialog.page == 3
    assert dialog.table.currentIndex().row() == 3
    dialog.pair_button.click()
    assert (dialog.choice.working.value(), dialog.choice.disk.value()) == (3, 4)
    dialog.choice.reject()
    dialog.reject()
