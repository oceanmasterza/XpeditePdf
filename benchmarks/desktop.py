"""Measure page paints, search and event-loop lag from the source UI.

On Windows, multiprocessing reimports this module in the document worker.
Keep Qt and benchmark instrumentation exclusively in the UI process.
"""


def main():
    import json
    import math
    import sys
    from pathlib import Path
    from statistics import median
    from time import perf_counter

    import psutil
    from PySide6.QtCore import QEvent, QObject, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from apps.window import Window

    class Observer(QObject):
        def __init__(self, window):
            super().__init__()
            self.window = window
            self.last = None
            self.gaps = []
            self.paint = None
            self.peaks = []
            self.timer = QTimer()
            self.timer.timeout.connect(self.tick)
            self.timer.start(10)
            self.process = psutil.Process()
            self.sample = QTimer()
            self.sample.timeout.connect(self.memory)
            self.sample.start(100)
            window.canvas.installEventFilter(self)

        def tick(self):
            now = perf_counter()
            if self.last:
                self.gaps.append((now - self.last) * 1000)
            self.last = now

        def memory(self):
            try:
                self.peaks.append(
                    sum(
                        p.memory_info().rss
                        for p in [self.process, *self.process.children(recursive=True)]
                    )
                    / 2**20
                )
            except psutil.NoSuchProcess:
                pass

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Paint and self.window.ready and self.paint is None:
                self.paint = perf_counter()
            return False

        def measure(self, operation):
            self.paint = None
            start = perf_counter()
            operation()
            while not self.paint:
                if perf_counter() - start > 40:
                    raise RuntimeError("Timeout waiting for page paint")
                QTest.qWait(3)
            return round(1000 * (self.paint - start), 2)

    def stats(values):
        return [
            round(median(values), 2),
            round(sorted(values)[math.ceil(0.95 * len(values)) - 1], 2),
            round(max(values), 2),
        ]

    path = Path(sys.argv[1]).resolve(strict=True)
    app = QApplication([])
    app.setStyle("Fusion")
    win = Window()
    win.show()
    QTest.qWait(100)
    observer = Observer(win)
    try:
        first = observer.measure(lambda: win.open_file(path))
        count = win.state["count"]
        assert count >= 1000
        jump = observer.measure(lambda: win.goto(count - 1))
        assert win.canvas.data["index"] == count - 1
        seek = [observer.measure(lambda i=i: win.goto(i)) for i in range(count - 2, count - 22, -1)]
        win.search.setText(f"ID{count:06d}")
        observer.measure(lambda: win.goto(0))
        start = perf_counter()
        win.find(1)
        while win.busy or not win.ready:
            QTest.qWait(5)
            if perf_counter() - start > 60:
                raise RuntimeError("Search timed out")
        assert win.index == count - 1 and win.canvas.hits
        duration = (perf_counter() - start) * 1000
        QTest.qWait(200)
        win.grab().save("build/large-window.png")
        print(
            json.dumps(
                {
                    "count": count,
                    "first_paint_start_ms": first,
                    "jump_paint_ms": jump,
                    "previous_page_ms_median_p95_max": stats(seek),
                    "search_ms": round(duration, 2),
                    "peak_sample_mib": round(max(observer.peaks), 2),
                    "timer_gaps_ms_median_p95_max": stats(observer.gaps),
                    "over_100ms": sum(gap > 100 for gap in observer.gaps),
                    "refresh": win.screen().refreshRate(),
                    "dpi_scale": win.devicePixelRatioF(),
                },
                indent=2,
            )
        )
    finally:
        win.close()


if __name__ == "__main__":
    main()
