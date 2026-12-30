"""Offscreen Reader search and cancellation on a generated 100,000-page manual."""

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter


def run(folder, *, listing=False):
    import psutil
    import pymupdf as pdf
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from apps.review_marks import ReviewMarks
    from apps.window import Window
    from benchmarks.large import make_pdf

    source = folder / "Comment search.pdf"
    make_pdf(source, 100_000)
    last = 99_999
    with pdf.open(source) as doc:
        for index in (0, last):
            doc[index].add_text_annot((60, 70), f"Check sheet {index + 1}")
        doc.saveIncr()
    original = hashlib.sha256(source.read_bytes()).hexdigest()

    def wait(check):
        deadline = perf_counter() + 60
        while not check():
            if perf_counter() > deadline:
                raise TimeoutError(win.note.toolTip())
            QTest.qWait(5)

    app = QApplication(["Reader"])
    assert app.platformName() == "offscreen"
    app.setStyle("Fusion")
    if "Segoe UI" not in QFontDatabase.families():
        for name in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
            font = Path(os.environ["SystemRoot"]) / "Fonts" / name
            assert QFontDatabase.addApplicationFont(str(font)) >= 0
    win = Window()
    win.show()
    ticks = []
    progress = []
    timer = QTimer(win)
    timer.timeout.connect(lambda: ticks.append(perf_counter()))
    win.bridge.progress.connect(lambda done, total: progress.append((done, total)))
    elapsed = []
    try:
        win.open_file(source)
        wait(lambda: win.ready and not win.busy)
        assert win.index == 0 and win.state["count"] == last + 1
        worker = psutil.Process(win.bridge.proc.pid)
        timer.start(10)
        if listing:
            win.all_comments()
        else:
            win.find_marks(1)
        wait(lambda: progress or not win.busy)
        total = last + 1 if listing else last
        assert win.busy and progress[0] == (0, total)
        cancel = perf_counter()
        win.cancel.click()
        wait(lambda: not win.busy)
        cancelled = (perf_counter() - cancel) * 1000
        assert win.index == 0 and "cancelled" in win.note.toolTip().lower(), (
            win.index,
            win.note.toolTip(),
        )
        assert not app.activeModalWidget()
        listed = []
        for direction in (1, -1) * 3:
            progress.clear()
            dest = last if direction > 0 else 0
            started = perf_counter()
            if listing:
                win.all_comments()
                wait(lambda: win.review_dialog is not None)
                listed.append(round((perf_counter() - started) * 1000, 2))
                report = win.review_dialog
                assert report.model.rowCount() == 2 and progress[-1] == (total, total)
                report.search.setText(f"sheet {dest + 1}")
                # "sheet 1" also matches "sheet 100000". The first row wins.
                assert report.selected() == (1 if direction > 0 else 0)
                report.go.click()
            else:
                win.find_marks(direction)
            wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
            elapsed.append(round((perf_counter() - started) * 1000, 2))
            dialog = app.activeModalWidget()
            assert win.index == win.canvas.data["index"] == dest
            assert dialog.comment.value() == f"Check sheet {dest + 1}"
            assert dialog.comment.isReadOnly() and progress[-1] == (total, total)
            dialog.close_button.click()
        timer.stop()
        assert (
            not win.state["dirty"] and hashlib.sha256(source.read_bytes()).hexdigest() == original
        )
        return dict(
            pages=last + 1,
            bytes=source.stat().st_size,
            sha256=original,
            document_list_ms=listed,
            search_to_review_ms=elapsed,
            median_ms=round(median(elapsed), 2),
            p95_ms=max(elapsed),  # Nearest rank for six samples.
            cancel_ms=round(cancelled, 2),
            largest_timer_gap_ms=round(max(b - a for a, b in zip(ticks, ticks[1:])) * 1000, 2),
            worker_peak_working_set_mib=round(worker.memory_info().peak_wset / 2**20, 2),
        )
    finally:
        win.bridge.stop(discard=True)
        win.hide()


if __name__ == "__main__":
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("Use Windows with assertions enabled.")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    build = Path(__file__).resolve().parents[1] / "build"
    build.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build) as temp:
        os.environ["LOCALAPPDATA"] = temp
        print(json.dumps(run(Path(temp), listing="--list" in sys.argv), indent=2))
