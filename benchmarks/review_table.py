"""Exercise the real Editor worker, transport and table on generated blank pages."""

import argparse
import hashlib
import json
import os
import tempfile
from contextlib import closing
from pathlib import Path
from time import perf_counter

import psutil
import pypdfium2 as pdfium

from benchmarks.large import make_pdf


def verify(path, count):
    with closing(pdfium.PdfDocument(path)) as document:
        assert len(document) == count
        for i in {0, count // 2, count - 1, min(count, 1_000_000) - 1}:
            with closing(document[i]) as page, closing(page.render(scale=0.25)) as pixels:
                assert pixels.to_pil().convert("RGB").getextrema() == ((255, 255),) * 3


def run(path, count):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    from apps.workspace import Workspace

    def wait(condition, timeout=150):
        end = perf_counter() + timeout
        while not condition():
            if errors or perf_counter() > end:
                raise RuntimeError(errors or "Timed out")
            QTest.qWait(3)

    app = QApplication([])
    app.setStyle("Fusion")
    errors = []
    QMessageBox.exec = lambda box: errors.append(box.text())
    shell = Workspace(editor=True)
    shell.show()
    (win,) = shell.open_paths(path)
    try:
        wait(lambda: win.ready and not win.busy and win.path)
        gui = psutil.Process()
        worker = psutil.Process(win.bridge.proc.pid)
        before = gui.memory_info().rss
        events = []
        timer = QTimer(shell)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.timeout.connect(lambda: events.append(perf_counter()))
        timer.start(10)
        events.append(perf_counter())
        win.review_pages()
        wait(lambda: win.review_dialog is not None and win.review_dialog.isVisible())
        table = win.review_dialog.table
        end = perf_counter()
        QTest.qWait(25)
        timer.stop()
        after = gui.memory_info()
        assert table.model().rowCount() == count and win.page_report.extra == 0
        assert not win.page_report.skipped
        jump = perf_counter()
        QTest.keyClick(table, Qt.Key.Key_End)
        wait(lambda: table.currentIndex().row() == count - 1)
        index = table.currentIndex()
        app.processEvents()
        assert table.visualRect(index).intersects(table.viewport().rect())
        assert index.data() == f"{count:,}"
        jump_ms = (perf_counter() - jump) * 1000
        rows = win.page_report.rows
        assert len(rows.content) == 8 * count and all(
            item == (i, "empty", -1) for i, item in enumerate(rows)
        )
        QTest.keyClick(table, Qt.Key.Key_Return)
        wait(lambda: win.ready and win.index == count - 1)
        assert win.review_dialog is None and not win.state["dirty"]
        return dict(
            count=count,
            review_ms=round((end - events[0]) * 1000, 2),
            gui_max_gap_ms=round(max(b - a for a, b in zip(events, events[1:])) * 1000, 2),
            gui_ticks=len(events) - 1,
            end_key_ms=round(jump_ms, 2),
            data_bytes=len(rows.content),
            gui_rss_change_mib=round((after.rss - before) / 2**20, 2),
            gui_peak_mib=round(after.peak_wset / 2**20, 2),
            worker_peak_mib=round(worker.memory_info().peak_wset / 2**20, 2),
            dpr=shell.devicePixelRatioF(),
        )
    finally:
        if win.review_dialog:
            win.review_dialog.reject()
        win.bridge.stop()
        shell.close()
        app.processEvents()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pages", type=int, default=100_000)
    args = cli.parse_args()
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    Path("build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir="build") as folder:
        os.environ["LOCALAPPDATA"] = str(Path(folder).resolve())
        path = Path(folder).resolve() / "Unpainted.pdf"
        make_pdf(path, args.pages, blank=True)
        original = hashlib.sha256(path.read_bytes()).hexdigest()
        verify(path, args.pages)
        result = run(path, args.pages)
        assert original == hashlib.sha256(path.read_bytes()).hexdigest()
        assert not list(Path(folder).rglob("*.dpapi"))
        print(json.dumps(dict(result, sha256=original), indent=2))


if __name__ == "__main__":
    main()
