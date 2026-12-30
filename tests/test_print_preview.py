"""Print UI exercises. No test contacts a printer or opens a driver dialog."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QMarginsF, Qt
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from apps import printing
from apps.print_preview import Preview
from tests.test_desktop import app, wait, window  # noqa: F401


@pytest.fixture
def opened(window, source):  # noqa: F811
    window.open_file(source)
    wait(lambda: window.ready)
    original = source.read_bytes()
    yield window
    assert source.read_bytes() == original


@pytest.fixture
def preview(opened, monkeypatch):
    def fail(*_, **kwargs):
        pytest.fail("preview reached printer")

    monkeypatch.setattr(printing, "_printer", fail)
    monkeypatch.setattr(printing.PrintJob, "start", fail)
    dialog = Preview(opened)
    dialog.show()
    try:
        yield dialog
    finally:
        if not dialog.closed:
            dialog.reject()
        dialog.deleteLater()
        wait(lambda: not opened.busy)


def ready(dialog, index=0):
    wait(
        lambda: (
            dialog.sheet.data and dialog.sheet.data["index"] == index and dialog.action.isEnabled()
        )
    )


def test_settings_and_escape(preview):
    d = preview
    ready(d)
    assert d.first.value() == d.last.value() == 1
    assert d.layer_warning.isHidden()
    for field in [d.first, d.last, d.inspect]:
        assert field.lineEdit().width() >= field.fontMetrics().horizontalAdvance("100000")
    d.all.click()
    d.forward.click()
    d.sizes.setCurrentIndex(1)
    d.direction.setCurrentIndex(1)
    d.scale.setCurrentIndex(1)
    ready(d, 1)
    data = d.sheet.data
    assert data["width"] * data["height"] < 3_010_000
    assert d.mode() == "shrink"
    assert "279 × 216" in d.media.text()
    assert not d.host.index and not d.host.state["dirty"]
    QTest.keyClick(d, Qt.Key.Key_Escape)
    assert d.closed and not d.approved and d.sheet.data is None


def test_fast_seek_coalesces_and_close_discards(preview, monkeypatch):
    d = preview
    ready(d)
    jobs, cancellations = [], []
    host = d.host

    def hold(action, callback, title, **kwargs):
        assert not host.busy and action == "print_page"
        host.busy = True
        jobs.append((kwargs, callback))

    def cancel():
        cancellations.append(True)
        host.notify("Cancelling…")
        host.busy = False

    monkeypatch.setattr(host, "job", hold)
    monkeypatch.setattr(host, "cancel_job", cancel)
    d.all.click()
    d.inspect.setValue(2)
    wait(lambda: jobs)
    d.inspect.setValue(1)
    d.inspect.setValue(3)
    d.proceed()
    assert len(jobs) == 1 and d.pending and not d.action.isEnabled()
    assert jobs[0][0]["index"] == 1
    host.busy = False
    jobs[0][1]({"index": 1})
    wait(lambda: len(jobs) == 2)
    assert jobs[1][0]["index"] == 2
    d.reject()
    assert cancellations == [True]
    jobs[1][1]({"index": 2})
    assert d.closed and not d.sheet.data and d.approved is None
    assert host.note.toolTip() == "Preview closed."


def device():
    paper = QPageLayout(
        QPageSize(QPageSize.PageSizeId.Letter),
        QPageLayout.Orientation.Landscape,
        QMarginsF(24, 12, 24, 18),
        QPageLayout.Unit.Point,
    )
    return SimpleNamespace(
        pageLayout=lambda: paper, printerName=lambda: "Synthetic print device", copyCount=lambda: 2
    )


def test_settings_return_final_layout(preview, monkeypatch):
    d = preview
    ready(d)
    printer = device()
    target = printer, range(2, -1, -1)
    monkeypatch.setattr(printing, "choose", lambda *a, **kw: target)
    monkeypatch.setattr(printing, "_native", lambda p: p is printer)
    d.action.click()
    assert not d.approved and not d.closed
    ready(d, 2)
    assert d.sizes.isHidden() and d.direction.isHidden()
    assert "Letter" in d.paper_name.text() and "Landscape" in d.paper_name.text()
    assert "3 to 1" in d.message.text() and "2 copies" in d.message.text()
    assert d.action.text() == "Send to printer"
    d.reset.click()
    assert d.sizes.isVisible() and d.paper_name.isHidden() and d.selected is None
    d.action.click()
    ready(d, 2)
    d.scale.setCurrentIndex(1)
    d.action.click()
    assert d.closed and d.approved == (*target, "shrink")


@pytest.mark.parametrize("condition", ["epoch", "revision", "print", "tab", "dead"])
def test_change_during_settings_is_not_sent(preview, monkeypatch, condition):
    d = preview
    ready(d)

    def changed(host, **kw):
        if condition == "epoch":
            monkeypatch.setattr(host.model, "epoch", host.model.epoch + 1)
        elif condition == "revision":
            monkeypatch.setitem(host.state, "revision", object())
        elif condition == "print":
            monkeypatch.setitem(host.state, "can_print", False)
        elif condition == "tab":
            monkeypatch.setattr(host, "workspace", SimpleNamespace(current=lambda: None))
        else:
            monkeypatch.setattr(host.bridge, "dead", True)
        return device(), range(3)

    with monkeypatch.context() as m:
        m.setattr(printing, "choose", changed)
        d.proceed()
        assert d.closed and not d.approved


def test_preview_available_without_native_device(preview, monkeypatch):
    d = preview
    ready(d)
    monkeypatch.setattr(printing, "_printer", lambda: object())
    monkeypatch.setattr(printing, "_native", lambda p: False)
    d.action.click()
    assert "No Windows printer" in d.message.text()
    assert d.isVisible() and d.sheet.data
    d.all.click()
    d.forward.click()
    ready(d, 1)


def test_ctrl_p_then_close_does_not_print(opened, monkeypatch):
    def fail(*_):
        pytest.fail("unexpected output")

    monkeypatch.setattr(printing, "_printer", fail)
    monkeypatch.setattr(printing.PrintJob, "start", fail)
    opened.activateWindow()
    QTest.qWait(60)
    QTest.keyClick(opened, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier)
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, Preview)
    ready(dialog)
    dialog.reject()
    wait(lambda: not opened.busy)
    assert not opened.print_job and opened.print_button.isEnabled()


def test_layered_document_warns_without_changing_view(window, tmp_path):  # noqa: F811
    import pymupdf as pdf

    path = tmp_path / "layers.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        visible = doc.add_ocg("View only", on=True)
        doc.xref_set_key(visible, "Usage", "<</Print<</PrintState/OFF>>>>")
        page.draw_rect((0, 0, 160, 160), fill=(1, 0, 0), oc=visible)
        doc.save(path)
    original = path.read_bytes()
    window.open_file(path)
    wait(lambda: window.ready)
    before = window.canvas.data["image"].copy()
    assert before.pixelColor(40, 40).green() == 0
    d = Preview(window)
    try:
        d.show()
        ready(d)
        assert d.layer_warning.isVisible()
        assert d.sheet.data["image"].pixelColor(40, 40).green() == 255
    finally:
        d.reject()
        d.deleteLater()
    assert window.canvas.data["image"] == before and not window.state["dirty"]
    assert path.read_bytes() == original


@pytest.mark.parametrize("n", [2, 4])
def test_multi_page_preview(preview, monkeypatch, n):
    d = preview
    ready(d)
    d.all.click()
    d.last.setValue(3)
    d.group.setCurrentIndex(d.group.findData(n))
    ready(d)
    assert d.sheet.data["plan"] == (n, tuple(range(min(n, 3))))
    target = device(), range(2, -1, -1)
    monkeypatch.setattr(printing, "choose", lambda *a, **kw: target)
    monkeypatch.setattr(printing, "_native", lambda printer: True)
    d.action.click()
    ready(d, 2)
    assert [tile["index"] for tile in d.sheet.data["tiles"]] == list(target[1])[:n]
    if n == 2:
        d.forward.click()
        ready(d, 0)
        assert len(d.sheet.data["tiles"]) == 1
    d.action.click()
    assert d.approved == (*target, "fit", n)


def test_booklet_layout():
    for size in range(2, 260):
        indices = range(4, 4 + size)
        padded = (size + 3) // 4 * 4
        sides = [printing.booklet_side(indices, i) for i in range(padded // 2)]
        assert [printing.booklet_page(indices, i) for i in range(size)] == [
            (page, s, j)
            for s, side in enumerate(sides)
            for j, page in enumerate(side)
            if page is not None
        ]
        folded = []
        for i in range(0, len(sides), 2):
            folded.extend([sides[i][1], sides[i + 1][0]])
        for i in reversed(range(0, len(sides), 2)):
            folded.extend([sides[i + 1][1], sides[i][0]])
        assert folded == list(indices) + [None] * (padded - size)


def test_booklet_review(preview, monkeypatch):
    d = preview
    ready(d)
    d.all.click()
    d.last.setValue(3)
    d.inspect.setValue(3)
    d.group.setCurrentIndex(3)
    d.inspect.setValue(1)
    ready(d)
    assert d.sheet.data["plan"] == (2, (None, 0))
    assert d.sheet.data["tiles"][0]["slot"] == 1
    assert d.direction.currentIndex() == 1 and not d.direction.isEnabled()
    d.forward.click()
    ready(d, 1)
    assert d.sheet.data["plan"] == (2, (1, 2))
    printer = device()
    printer.copyCount = lambda: 1
    printer.duplex = lambda: printing.QPrinter.DuplexMode.DuplexNone
    target = printer, range(3)
    monkeypatch.setattr(printing, "choose", lambda *a, **kw: target)
    monkeypatch.setattr(printing, "_native", lambda p: True)
    d.action.click()
    assert not d.selected and "short edge" in d.message.text()
    printer.duplex = lambda: printing.QPrinter.DuplexMode.DuplexShortSide
    d.action.click()
    ready(d)
    d.action.click()
    assert d.approved == (*target, "fit", 2, True)


def test_booklet_output_limits():
    printer = device()
    printer.duplex = lambda: printing.QPrinter.DuplexMode.DuplexShortSide
    assert "forward" in printing.booklet_problem(printer, range(3, -1, -1))
    assert "two pages" in printing.booklet_problem(printer, range(1))
    assert "one booklet" in printing.booklet_problem(printer, range(4))
    printer.copyCount = lambda: 1
    assert not printing.booklet_problem(printer, range(4))
    assert printer.pageLayout().setLeftMargin(60)
    assert "centre fold" in printing.booklet_problem(printer, range(4))
    printer.pageLayout().setOrientation(QPageLayout.Orientation.Portrait)
    assert "landscape" in printing.booklet_problem(printer, range(4))


def test_poster_preview(preview, monkeypatch):
    d = preview
    ready(d)
    d.all.click()
    d.scale.setCurrentIndex(1)
    d.group.setCurrentIndex(4)
    d.first.setValue(2)
    ready(d, 1)
    assert not d.scale.isEnabled() and d.mode() == "fit"
    assert not d.all.isEnabled() and d.last.value() == 2
    for index, title in enumerate(("Top left", "Top right", "Bottom left", "Bottom right")):
        d.inspect.setValue(index + 1)
        assert d.summary.text() == title and d.sheet.panel == index
        assert not d.sheet.grab().isNull()
    printer = device()
    printer.copyCount = lambda: 1
    printer.duplex = lambda: printing.QPrinter.DuplexMode.DuplexShortSide
    target = printer, range(1, 2)
    monkeypatch.setattr(printing, "choose", lambda *a, **kw: target)
    monkeypatch.setattr(printing, "_native", lambda p: True)
    d.action.click()
    assert not d.selected and "single-sided" in d.message.text()
    printer.duplex = lambda: printing.QPrinter.DuplexMode.DuplexNone
    d.action.click()
    ready(d, 1)
    assert d.inspect.value() == 1 and d.selected
    d.action.click()
    assert d.approved == (*target, "fit", 1, False, True)
