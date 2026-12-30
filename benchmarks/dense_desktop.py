"""Measure visible Windows Reader navigation and search on the dense P05 fixture.

Run from the repository root. Windows spawn imports this module again in the
PDF worker. Keep all GUI and monitoring imports in the parent.
"""


def expected_rgb(index):
    # Independent check of the fixture's centre mark, using zero-based pages.
    code = index * 719 % 1280
    return 24 + 14 * (code % 16), 24 + 14 * ((code // 16) % 16), 30 + 48 * (code // 256)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def stats(values):
    from math import ceil
    from statistics import median

    values = sorted(values)
    return [round(v, 3) for v in (median(values), values[ceil(len(values) * 0.95) - 1], values[-1])]


def main():
    import argparse
    import json
    import os
    import platform
    import sys
    import tempfile
    from pathlib import Path
    from time import perf_counter

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="Existing 1,280-page RGB P05 fixture")
    parser.add_argument("--timeout", type=float, default=90, help="Seconds per wait")
    args = parser.parse_args()
    root = Path.cwd()
    if not (root / "apps/window.py").is_file() or not 1 <= args.timeout <= 600:
        parser.error("Run from the repository root with a timeout of 1 to 600 seconds.")
    path = args.file.resolve(strict=True)
    before = path.stat()
    if not path.is_file() or before.st_size < 1280 * 1536 * 1920 * 3:
        parser.error("Expected the dense 1,280-page uncompressed RGB fixture.")
    output = root / "build/p05-desktop"
    output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=output, prefix="run-"))
    print(run, flush=True)
    os.environ["LOCALAPPDATA"] = str(run / "profile")
    sys.path.insert(0, str(root))

    import psutil
    import PySide6
    from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, QTimer
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    from apps.window import Window

    def now():
        return perf_counter() * 1000

    app = QApplication([])
    require(app.platformName() == "windows", "Requires a visible Windows Qt desktop")
    app.setStyle("Fusion")
    errors = []
    QMessageBox.exec = lambda box: errors.append(box.text())
    win = Window()
    win.resize(1200, 850)
    win.bridge.fatal.connect(errors.append)
    win.bridge.paint_error.connect(errors.append)
    process = psutil.Process()
    samples, ticks, rows = [], [], []

    def sample():
        try:
            ui = process.memory_info().rss
            children = sum(p.memory_info().rss for p in process.children(recursive=True))
            samples.append((ui, children, ui + children))
        except psutil.NoSuchProcess:
            pass

    def timer(interval, callback):
        clock = QTimer()
        clock.setTimerType(Qt.TimerType.PreciseTimer)
        clock.timeout.connect(callback)
        clock.start(interval)
        return clock

    class Observer(QObject):
        """Time the first ready paint for only the requested page."""

        target = None
        stamp = None

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Paint and win.ready and self.target == win.index:
                self.stamp = now()
                self.target = None
            return False

    probe = Observer()
    win.canvas.installEventFilter(probe)

    def wait(label, check):
        deadline = now() + args.timeout * 1000
        while True:
            require(not errors and not win.bridge.dead, f"{label}: {errors or win.note.text()}")
            require(now() < deadline, f"{label} timeout on page {win.index + 1}: {win.note.text()}")
            if check():
                return
            QTest.qWait(3)

    def check_page(index):
        data = win.canvas.data
        require(
            win.ready
            and data
            and win.index == data["index"] == win.side.current == index
            and win.page.text() == str(index + 1),
            f"Wrong selection for page {index + 1}",
        )
        text = " ".join(w[4] for w in data["words"])
        require(text == f"Field report ID{index + 1:06d}", f"Wrong page text {text!r}")
        image = data["image"]
        require(not image.isNull(), f"Missing image on page {index + 1}")
        rgb = image.pixelColor(image.width() // 2, image.height() // 2).getRgb()[:3]
        require(
            max(abs(a - b) for a, b in zip(rgb, expected_rgb(index))) <= 2,
            f"Wrong RGB centre mark {rgb} on page {index + 1}",
        )
        return rgb

    def paint(label, index, operation):
        probe.target, probe.stamp = index, None
        start = now()
        operation()
        wait(label, lambda: probe.stamp is not None)
        elapsed = round(probe.stamp - start, 3)
        rows.append(dict(step=label, page=index + 1, ms=elapsed, rgb=check_page(index)))
        return elapsed

    def previous():
        viewport = win.paper.viewport()
        center = viewport.rect().center()
        event = QWheelEvent(
            QPointF(center),
            QPointF(viewport.mapToGlobal(center)),
            QPoint(),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        app.sendEvent(viewport, event)

    def search():
        win.show_find()
        win.search.setText("ID001280")
        QTest.keyClick(win.search, Qt.Key.Key_Return)
        require(win.busy and win.searching, "Search did not start")

    result = dict(
        file=path.name,
        bytes=before.st_size,
        os=platform.platform(),
        python=platform.python_version(),
        qt=PySide6.__version__,
        hz=win.screen().refreshRate(),
        scale=win.devicePixelRatioF(),
        paints=rows,
    )
    win.show()
    QTest.qWait(150)
    sample()
    ticks.append(now())
    heartbeat = timer(10, lambda: ticks.append(now()))
    memory = timer(100, sample)
    try:
        result["first_paint_ms"] = paint("open", 0, lambda: win.open_file(path))
        require(win.state["count"] == 1280 and not win.busy, "Unexpected fixture")
        result["jump_ms"] = paint("jump", 1279, lambda: win.goto(1279))
        previous_ms = []
        for index in range(1278, 1270, -1):
            win.paper.verticalScrollBar().setValue(0)
            previous_ms.append(paint("wheel", index, previous))
        result["wheel_median_p95_max_ms"] = stats(previous_ms)
        paint("before_cancel_trial", 0, lambda: win.goto(0))

        # Dispatch navigation on the first real continuation. Qt can then
        # schedule a foreground render before sending the following slice.
        progress = win.progress
        started = None

        def on_progress(done, total):
            nonlocal started
            progress(done, total)
            if started is None and win.searching and 0 < done < total:
                result["pages_scanned_before_jump"] = done
                probe.target, probe.stamp = 640, None
                started = now()
                win.goto(640)

        win.progress = on_progress
        search()
        wait(
            "mid-search jump",
            lambda: probe.stamp is not None and started is not None or not win.searching,
        )
        win.progress = progress
        require(
            win.searching and started is not None and probe.stamp is not None,
            "Search finished before navigation. No cancellation sample.",
        )
        result["mid_search_jump_ms"] = round(probe.stamp - started, 3)
        rows.append(
            dict(
                step="during_search", page=641, ms=result["mid_search_jump_ms"], rgb=check_page(640)
            )
        )
        require(win.cancel.isVisible() and win.cancel.isEnabled(), "Cancel unavailable")
        start = now()
        QTest.mouseClick(win.cancel, Qt.MouseButton.LeftButton)
        wait("cancel", lambda: not win.busy and not win.searching)
        result["cancel_ms"] = round(now() - start, 3)
        require("cancel" in win.note.text().lower() and not win.canvas.hits, win.note.text())
        check_page(640)
        paint("restart", 0, lambda: win.goto(0))
        result["search_last_id_ms"] = paint("search", 1279, search)
        require(not win.busy and len(win.canvas.hits) == 1, "Expected one result rectangle")
        hit = win.canvas.hits[0]
        word = win.canvas.data["words"][-1]
        require(max(abs(a - b) for a, b in zip(hit, word[:4])) < 1, "Hit misses last ID")
        result["hit"] = hit
        result["return_ms"] = paint("return", 0, lambda: win.goto(0))
        QTest.qWait(200)
        check_page(0)
        require(not errors and not win.state["dirty"] and not win.canvas.hits, str(errors))
        sample()
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        result["timer_gaps_median_p95_max_ms"] = stats(gaps)
        result["timer_over_100ms"] = sum(g > 100 for g in gaps)
        result["timer_count"] = len(gaps)
        result["memory_samples"] = len(samples)
        for key, column in zip(("app", "children", "combined"), zip(*samples)):
            result[f"{key}_peak_sample_mib"] = round(max(column) / 2**20, 3)
        require(result["children_peak_sample_mib"] > 0, "No worker RSS sample")
    finally:
        heartbeat.stop()
        memory.stop()
        win.bridge.stop()
        win.hide()

    after = path.stat()
    require(
        (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
        "Source metadata changed",
    )
    require(not list(run.rglob("*.dpapi")), "Unexpected recovery journal")
    report = json.dumps(result, indent=2)
    (run / "results.json").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
