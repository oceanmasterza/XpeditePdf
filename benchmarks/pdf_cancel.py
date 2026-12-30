"""Headless regression probe for PDF export state and real worker cancellation.

Run from the project root with python -m benchmarks.pdf_cancel.
All input, output and profile paths are local disposable fixtures. Only the
file picker and error presentation are replaced. The worker runs normally.
"""

import hashlib
import json
import os
import tempfile
import time
from copy import deepcopy
from pathlib import Path
from threading import Event

WORK = Path(__file__).resolve().parents[1] / "build"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check(ok, why):
    if not ok:
        raise AssertionError(why)


def log(*values):
    print(*values, flush=True)


def samples(root):
    from reportlab.pdfgen.canvas import Canvas

    from benchmarks.dense import make_pdf

    text = root / "Field notes.pdf"
    canvas = Canvas(str(text), pagesize=(450, 600), invariant=True)
    for i in range(3):
        canvas.setFillColorRGB(0.04, 0.2, 0.32)
        canvas.setFont("Helvetica-Bold", 26)
        canvas.drawString(40, 510, f"Field report {i + 1}")
        canvas.setFont("Helvetica", 12)
        canvas.drawString(40, 474, "A test of original sheet and revision integrity.")
        canvas.showPage()
    canvas.save()
    survey = root / "Survey.pdf"
    make_pdf(survey, count=4)
    check(survey.stat().st_size * 2 < 80 * 2**20, "fixture too large")
    return text, survey


def exercise(app, source, dense):
    from pypdf import PdfReader
    from PySide6.QtCore import QEventLoop, Qt, QThread, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from apps.extract_choice import ExtractChoice
    from apps.window import Window
    from core import storage

    root = source.parent
    dest = root / "Extracted.pdf"
    existing = set(root.rglob("*.dpapi"))
    check(storage._protected_staging(root), "protected NTFS is required")
    original = digest(source)
    win = Window(True)
    errors, events, failures, signals = [], [], [], []
    case = None
    clicked = []
    start = time.perf_counter()
    display = win.notify
    win.show_error = errors.append
    win.output_path = lambda *args: str(dest)
    win.bridge.failed.connect(failures.append)
    win.bridge.pdf_activity.connect(signals.append)

    def wait(condition):
        if condition():
            return
        loop = QEventLoop()
        timer = QTimer()
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        until = time.monotonic() + 10
        timer.timeout.connect(
            lambda: loop.quit() if condition() or time.monotonic() > until else None
        )
        timer.start(3)
        loop.exec()
        timer.stop()
        check(condition(), (case, win.note.toolTip(), errors))

    def mouse(button):
        check(button.isEnabled() and button.isVisible(), button.accessibleName())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def cancel():
        check(win.cancel.accessibleName() == "Cancel", "incorrect accessible name")
        # Inspect metadata only. These handles are intentionally not reopened.
        staged = [p.stat().st_size for p in root.glob(".pdf-work-*/*.pdf")]
        clicked.append((round((time.perf_counter() - start) * 1000, 3), staged, win.bridge.active))
        mouse(win.cancel)
        check(win.bridge.cancel.is_set() or win.bridge.cancel_pending, "cancel not delivered")

    def notify(message):
        check(QThread.currentThread() == app.thread(), "UI updated on wrong thread")
        display(message)
        check(win.note.toolTip() == message, "status text disagreement")
        if case:
            events.append((round((time.perf_counter() - start) * 1000, 3), message))
            if not clicked and (
                (case == "write" and message.startswith("Writing PDF"))
                or (case == "check" and message.startswith("Checking PDF"))
            ):
                cancel()

    def choose_pages():
        dialog = QApplication.activeModalWidget()
        check(isinstance(dialog, ExtractChoice), "expected extraction dialog")
        dialog.set_pages(1, 4 if dense else 2)
        dialog.go.click()

    def settle():
        wait(lambda: not win.busy and win.ready and not win.bridge.current and not win.bridge.queue)
        QTest.qWait(6)

    def inspect():
        check(state == win.state and win.state["dirty"] and win.state["undo"], "revision changed")
        check(win.canvas.data["rotation"] == 90, "working rotation changed")
        check(win.note.toolTip() == events[-1][1], "late overwrite")
        check(
            win.rotate.isEnabled() and not win.cancel.isVisible() and not win.bridge.dead,
            "controls",
        )
        check(not list(root.glob(".pdf-work-*")), "stage left behind")
        check(digest(source) == original and digest(journal) == saved, "source or journal changed")

    def direct():
        win.job(
            "export",
            lambda _: win.notify("Exported " + str(dest)),
            "Preparing PDF",
            fmt="pdf",
            first=0,
            last=4 if dense else 2,
            path=str(dest),
        )

    win.notify = notify
    try:
        win.show()
        win.open_file(source)
        wait(lambda: win.ready and not win.busy)
        mouse(win.rotate)
        wait(lambda: win.ready and not win.busy and win.canvas.data["rotation"] == 90)
        settle()
        state = deepcopy(win.state)
        (journal,) = set(root.rglob("*.dpapi")) - existing
        saved = digest(journal)
        log(
            "Input",
            source.name,
            "bytes",
            source.stat().st_size,
            "original",
            original,
            "journal",
            saved,
        )
        for case in (
            ("write", "check", "queued-status") if dense else ("queued", "success", "collision")
        ):
            settle()
            start = time.perf_counter()
            for entries in (errors, events, failures, signals, clicked):
                entries.clear()
            if case == "queued":
                win.bridge.submit("thumb", lambda _: None, index=1, zoom=0.1)
                direct()
                check(
                    win.bridge.active == "thumb" and ("export",) in win.bridge.queue, "queue setup"
                )
                cancel()
                check(win.bridge.cancel_pending, "queued cancellation not pending")
            elif case == "queued-status":
                # Simulate a busy GUI. Signal a barrier in the receiving thread.
                # Cancel before pumping the already posted GUI events.
                written = Event()

                def on_status(packet):
                    if packet[0] == "write":
                        written.set()

                win.bridge.thread.pdf_activity.connect(
                    on_status, Qt.ConnectionType.DirectConnection
                )
                try:
                    direct()
                    check(written.wait(3), "worker did not emit a write status")
                    cancel()
                finally:
                    win.bridge.thread.pdf_activity.disconnect(on_status)
            else:
                QTimer.singleShot(0, choose_pages)
                win.export_as("pdf")
            settle()
            log(
                case,
                json.dumps(
                    dict(
                        events=events,
                        clicked=clicked,
                        signals=signals,
                        failed=failures,
                        errors=errors,
                    ),
                    ensure_ascii=True,
                ),
            )
            inspect()
            if case == "success":
                check(dest.is_file() and not (failures or errors), "missing output")
                boundary = signals.index(("check", 0, 2))
                check(boundary and all(a[0] == "write" for a in signals[:boundary]), signals)
                check(all(a[0] == "check" for a in signals[boundary:]), signals)
                check(signals[-1] == ("check", 2, 2), signals)
                check(
                    [e[1] for e in events].count("Finishing PDF…") == 1,
                    "Duplicate finishing status",
                )
                check(signals[boundary - 1][1] == dest.stat().st_size, "Byte report incomplete")
                check(events[-1][1] == "Exported " + str(dest), "success overwritten")
                with dest.open("rb") as f:
                    reader = PdfReader(f, strict=True)
                    check([pg.rotation for pg in reader.pages] == [90, 0], "wrong output rotation")
                    check("Field report 2" in reader.pages[1].extract_text(), "wrong contents")
                published = digest(dest)
            elif case == "collision":
                check(errors == failures and len(errors) == 1 and not signals, "failure events")
                check(digest(dest) == published, "existing output changed")
                dest.unlink()
            else:
                check(len(clicked) == 1 and not errors and len(failures) == 1, "cancel terminal")
                check("cancel" in failures[0].lower() and not dest.exists(), "cancel rollback")
                check(
                    [item[1] for item in events[-2:]] == ["Cancelling…", failures[0]],
                    "A queued notification replaced cancellation",
                )
                check(not win.bridge.cancel_pending, "queued cancellation persisted")
                if case == "queued":
                    check(not signals, "write happened despite queued cancel")
                else:
                    check(clicked[0][1] and signals[0][1] > 0, "no live protected stage")
                if case == "write":
                    check(
                        clicked[0][1][0] < source.stat().st_size - 4096,
                        "did not catch partial write",
                    )
        log(
            source.name,
            "postchecks: revision + undo + original + journal unchanged; no work directory",
        )
    finally:
        win.bridge.stop()
        win.hide()
        win.deleteLater()
        QTest.qWait(2)
    check(
        digest(source) == original and digest(journal) == saved,
        "shutdown changed source or journal",
    )


def main():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    WORK.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK, prefix="qt-cancel-") as td:
        os.environ.update(LOCALAPPDATA=td, APPDATA=td, TEMP=td, TMP=td)
        from PySide6.QtWidgets import QApplication

        app = QApplication([])
        check(app.platformName() == "offscreen", "offscreen platform unavailable")
        app.setStyle("Fusion")
        app.setQuitOnLastWindowClosed(False)
        log("Qt", app.platformName())
        text, survey = samples(Path(td))
        exercise(app, text, False)
        exercise(app, survey, True)
        log("passed")


if __name__ == "__main__":
    main()
