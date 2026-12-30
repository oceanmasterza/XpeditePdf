"""Exercise continuous scrolling on the generated 100,000-page ID book.

Windows workers reimport this module. Keep all GUI and measurement imports
in the main process. Run from the project root with python -m benchmarks.flow.
"""


def motion_summary(rows, started):
    """Count distinct scroll positions after Qt finishes a top-level update.

    Measure from timer start through the last input or its final paint. A slow
    first frame or a dropped tail must not make the measured rate look faster.
    These are application updates, not monitor presentations.
    """
    import math
    from statistics import median

    frames = [row for row in rows if "completed" in row]
    elapsed = max(rows[-1]["end"], frames[-1]["completed"] if frames else 0) - started
    complete = [row for row in frames if row["coverage"] == "full"]
    gaps = sorted(b["completed"] - a["completed"] for a, b in zip(complete, complete[1:]))
    return dict(
        duration_ms=round(elapsed, 3),
        moved=sum(row["old"] != row["bar"] for row in rows),
        updates=len(frames),
        full=len(complete),
        partial=sum(row["coverage"] == "partial" for row in frames),
        empty=sum(row["coverage"] == "empty" for row in frames),
        full_updates_per_second=round(1000 * len(complete) / elapsed, 2) if elapsed > 0 else None,
        full_gap_ms=[
            round(value, 3)
            for value in (median(gaps), gaps[math.ceil(0.95 * len(gaps)) - 1], gaps[-1])
        ]
        if gaps
        else None,
    )


def main():
    import argparse
    import hashlib
    import json
    import math
    import platform
    import sys
    import tempfile
    from collections import Counter
    from contextlib import closing
    from pathlib import Path
    from statistics import median
    from time import perf_counter

    import psutil
    import PySide6
    from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QPointF, QRect, Qt, QTimer
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    from apps.view import Canvas
    from apps.window import Window

    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("--events", type=int, default=90, help="Wheel events per direction")
    parser.add_argument("--interval-ms", type=int, default=16)
    parser.add_argument(
        "--search-load",
        action="store_true",
        help="Compare wheel paint latency before and during search for ID100000.",
    )
    parser.add_argument(
        "--search-reference",
        action="store_true",
        help="Run the same search after control scrolling but without concurrent input.",
    )
    args = parser.parse_args()
    if args.search_reference and args.search_load:
        parser.error("Choose only one search workload.")
    if not 10 <= args.events <= 600 or not 4 <= args.interval_ms <= 100:
        parser.error("Use 10..600 events, 4..100 ms apart.")
    fixture = args.file or next(
        iter(sorted((root / "build/fixtures").glob("large-*/pages-100000.pdf"))), None
    )
    if not fixture:
        parser.error("Generate the fixture with python -m benchmarks.large --pages 100000")
    fixture = fixture.resolve(strict=True)

    def digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    source_hash = digest(fixture)
    if source_hash != "4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7":
        parser.error("Only the deterministic 100,000-page benchmarks.large fixture is supported.")
    names = (
        "apps/flow.py",
        "apps/flow_layout.py",
        "apps/navigation.py",
        "apps/view.py",
        "apps/window.py",
        "apps/bridge.py",
        "core/engine.py",
        "core/worker.py",
        "benchmarks/flow.py",
    )
    hashes = {name: digest(root / name) for name in names}
    folder = root / "build/flow"
    folder.mkdir(exist_ok=True, parents=True)
    report = Path(tempfile.mkdtemp(prefix="run-", dir=folder)) / "report.json"
    print(report, flush=True)
    errors = []
    app = QApplication([])
    app.setStyle("Fusion")
    QMessageBox.exec = lambda box: errors.append(box.text())

    class MeasuredWindow(Window):
        motion = None

        def event(self, event):
            if self.motion is None or event.type() != QEvent.Type.UpdateRequest:
                return super().event(event)
            # Several child paints can belong to the same backing store flush.
            self.motion.painted = False
            handled = super().event(event)
            if self.motion is not None and self.motion.painted:
                self.motion.updated()
            return handled

    win = MeasuredWindow()
    win.resize(1200, 850)
    win.bridge.fatal.connect(errors.append)
    win.bridge.paint_error.connect(errors.append)
    origin = perf_counter()

    def clock():
        return (perf_counter() - origin) * 1000

    def stats(values):
        """Median, nearest-rank p95 and maximum in ms."""
        values = sorted(values)
        if values:
            return [
                round(v, 3)
                for v in (median(values), values[math.ceil(len(values) * 0.95) - 1], values[-1])
            ]

    def wait(predicate, timeout=8000):
        start = clock()
        loop = QEventLoop()
        timer = QTimer()
        timer.setTimerType(Qt.TimerType.PreciseTimer)

        def check():
            if predicate() or errors or clock() - start > timeout:
                loop.quit()

        timer.timeout.connect(check)
        timer.start(5)
        loop.exec()
        timer.stop()
        if errors or not predicate():
            raise RuntimeError(errors or f"Timeout in {probe.phase} at page {win.index + 1}")

    def settle(delay=160):
        end = clock() + delay
        wait(lambda: clock() >= end)

    def marker(raw, width, height, stride):
        """Hash the title band of a letter-size page without Qt row padding."""
        band = hashlib.sha256()
        for y in range(height * 40 // 792, height * 95 // 792):
            band.update(raw[y * stride : y * stride + width * 3])
        return band.hexdigest()

    class Probe(QObject):
        def __init__(self):
            super().__init__()
            self.phase = "setup"
            self.keys = set()
            self.markers = {}
            self.peak = Counter()
            self.counts = {}
            self.memory = []
            self.gaps = []
            self.rows = []
            self.jumps = []
            self.pending = self.jump = None
            self.last = clock()
            self.process = psutil.Process()
            self.heartbeat = QTimer(self)
            self.heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
            self.heartbeat.timeout.connect(self.tick)

        def images(self):
            # Distinct backing stores, including visible canvases outside the LRU.
            stores = {}
            tiles = 0
            for data in win.cache.values():
                image = data["image"]
                stores[image.cacheKey()] = image.sizeInBytes()
            for page in set(win.flow.pages.values()) | {win.canvas}:
                if page.data:
                    image = page.data["image"]
                    stores[image.cacheKey()] = image.sizeInBytes()
                for data in page.tiles.values():
                    image = data["image"]
                    stores[image.cacheKey()] = image.sizeInBytes()
                    tiles += 1
            for key, value in dict(
                managed_bytes=sum(stores.values()),
                tiles=tiles,
                cache=len(win.cache),
                canvases=len(win.flow.pages),
                thumbnails=len(win.model.cache),
            ).items():
                self.peak[key] = max(self.peak[key], value)

        def validate(self, i, page):
            data = page.data
            image = data["image"]
            if (
                data["index"] != i
                or not data["words"]
                or data["words"][-1][4] != f"ID{i + 1:06d}"
                or image.isNull()
                or image.size().toTuple() != (data["width"], data["height"])
                or data["zoom"] != win.zoom * win.devicePixelRatioF()
            ):
                errors.append(f"Page {i + 1} identity or zoom mismatch in {self.phase}")
            for pos, tile in page.tiles.items():
                if (
                    (tile["x"], tile["y"]) != pos
                    or tile["index"] != i
                    or tile["zoom"] != data["zoom"]
                ):
                    errors.append(f"Wrong tile at {pos} on page {i + 1}")
            key = (i, data["zoom"], image.cacheKey())
            if key not in self.keys:
                self.keys.add(key)
                code = marker(
                    image.constBits(), image.width(), image.height(), image.bytesPerLine()
                )
                if self.markers.setdefault(key[:2], code) != code:
                    errors.append(f"Pixels changed for page {i + 1}")

        def inspect(self, sample):
            counts = self.counts.setdefault(self.phase, Counter())
            counts[sample] += 1
            viewport = win.flow.viewport()
            # Uniform 612 x 792 pt sheets. Reconstruct visibility independently
            # from the real scrollbar, rather than asking Flow which pages fit.
            start = win.flow.verticalScrollBar().value()
            stop = start + viewport.height()
            height = round(792 * win.zoom)
            stride = height + 16
            expected = {
                i
                for i in range(start // stride, (stop - 1) // stride + 1)
                if i * stride + height > start
            }
            shown = []
            for i, page in win.flow.pages.items():
                if page.data and page.isVisible():
                    area = QRect(page.mapTo(viewport, QPoint()), page.size())
                    if viewport.rect().intersects(area):
                        self.validate(i, page)
                        if i not in expected or area.top() != i * stride - start:
                            errors.append(f"Wrong page geometry for {i + 1} in {self.phase}")
                        point = viewport.rect().intersected(area).center()
                        if viewport.childAt(point) is not page:
                            errors.append(f"Page {i + 1} is not hittable in {self.phase}")
                        shown.append(i)
            if not shown:
                counts[sample + "_empty"] += 1
            elif expected.difference(shown):
                counts[sample + "_partial"] += 1
            if win.index not in shown:
                counts[sample + "_active_missing"] += 1
            self.images()
            return shown

        def tick(self):
            stamp = clock()
            self.gaps.append(stamp - self.last)
            self.last = stamp
            self.inspect("tick")
            if not self.memory or stamp - self.memory[-1][0] >= 50:
                self.memory.append(
                    [stamp, self.process.memory_info().rss, self.worker.memory_info().rss]
                )

        def eventFilter(self, obj, event):
            if event.type() != QEvent.Type.Paint:
                return False
            viewport = obj is win.flow.viewport()
            if not viewport and not isinstance(obj, Canvas):
                return False
            stamp = clock()
            if viewport or obj in win.flow.pages.values():
                self.painted = True
            shown = self.inspect("viewport" if viewport else "canvas")
            if self.pending is not None and shown:
                self.pending.setdefault("paint", stamp)
                if win.ready and win.index in shown:
                    self.pending["active"] = stamp
                    self.pending = None
            if self.jump is not None and obj is win.canvas and win.ready and win.index in shown:
                if win.index == self.jump["target"]:
                    self.jump["paint_ms"] = stamp - self.jump["start"]
                    self.jump = None
            return False

        def updated(self):
            stamp = clock()
            offset = win.flow.verticalScrollBar().value()
            if offset == self.last_offset:
                return
            row = self.latest
            if row is None or row.get("bar") != offset or "completed" in row:
                return
            self.last_offset = offset
            counts = self.counts[self.phase]
            partial = counts["completed_partial"]
            shown = self.inspect("completed")
            row["completed"] = stamp
            row["coverage"] = (
                "empty"
                if not shown
                else "partial"
                if counts["completed_partial"] > partial
                else "full"
            )

        def stable(self):
            if (
                not win.ready
                or win.index not in self.inspect("settled")
                or win.flow.pages.get(win.index) is not win.canvas
                or win.page.text() != str(win.index + 1)
                or win.side.current != win.index
            ):
                raise RuntimeError(f"Unsettled Reader in {self.phase}, page {win.index + 1}")

        def goto(self, target):
            self.phase = "jump"
            self.jump = dict(target=target, start=clock())
            self.jumps.append(self.jump)
            win.goto(target)
            wait(lambda: self.jump is None)
            self.stable()
            # The ID starts near the top of the physical page. Verify mouse
            # routing and actual selection after timed jump measurements.
            x, y, r, b = win.canvas.data["words"][-1][:4]
            pos = QPoint(round((x + r) * win.zoom / 2), round((y + b) * win.zoom / 2))
            viewport = win.flow.viewport()
            hit = viewport.childAt(win.canvas.mapTo(viewport, pos))
            if hit is not win.canvas:
                raise RuntimeError(f"Cannot click page {target + 1}")
            QTest.mouseClick(hit, Qt.MouseButton.LeftButton, pos=pos)
            if win.canvas.text() != f"ID{target + 1:06d}":
                raise RuntimeError(f"Wrong selected text at page {target + 1}")

        def wheels(self, label, delta):
            self.phase = "settle"
            settle()
            self.stable()
            self.phase = label
            bar = win.flow.verticalScrollBar()
            viewport = win.flow.viewport()
            center = viewport.rect().center()
            rows = []
            before = win.index
            self.latest = None
            self.last_offset = bar.value()
            win.motion = self
            drive = QTimer()
            drive.setTimerType(Qt.TimerType.PreciseTimer)

            def step():
                event = QWheelEvent(
                    QPointF(center),
                    QPointF(viewport.mapToGlobal(center)),
                    QPoint(),
                    QPoint(0, delta),
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.NoScrollPhase,
                    False,
                )
                self.pending = row = dict(
                    phase=label, start=clock(), old=bar.value(), searching=win.searching
                )
                rows.append(row)
                self.latest = row
                app.sendEvent(viewport, event)
                row.update(end=clock(), bar=bar.value(), index=win.index)
                if len(rows) == args.events:
                    drive.stop()

            drive.timeout.connect(step)
            started = clock()
            drive.start(args.interval_ms)
            try:
                wait(lambda: not drive.isActive(), args.events * args.interval_ms * 3 + 3000)
                settle(120)
            finally:
                drive.stop()
                win.motion = None
            self.stable()
            self.pending = None
            if (win.index - before) * delta >= 0:
                errors.append(f"No page traversal during {label}")
            paints = [row["paint"] for row in rows if "paint" in row]
            self.rows.extend(rows)
            return dict(
                pages=[before + 1, win.index + 1],
                painted=len(paints),
                motion=motion_summary(rows, started),
                during_search=sum(r["searching"] for r in rows),
                active_painted=sum("active" in r for r in rows),
                wheel_ms=stats(r["end"] - r["start"] for r in rows),
                to_paint_ms=stats(r["paint"] - r["start"] for r in rows if "paint" in r),
                to_active_ms=stats(r["active"] - r["start"] for r in rows if "active" in r),
                paint_gap_ms=stats(b - a for a, b in zip(paints, paints[1:])),
                counts=self.counts[label],
            )

    probe = Probe()
    try:
        win.show()
        settle()
        win.open_file(fixture)
        wait(lambda: win.ready)
        if win.state["count"] != 100_000:
            raise RuntimeError("Unexpected page count")
        win.toggle_flow()
        wait(lambda: win.ready and win.flow is not None and bool(win.flow.pages))
        settle()
        probe.worker = psutil.Process(win.bridge.proc.pid)
        probe.last = clock()
        app.installEventFilter(probe)
        probe.heartbeat.start(10)
        probe.goto(1200)
        summary = {}
        if args.search_load or args.search_reference:
            summary["control"] = probe.wheels("control", -120)
            probe.goto(2400)
            win.search.setText("ID100000")
            started = clock()
            win.find(1)
            if args.search_load:
                summary["search"] = probe.wheels("search", -120)
            probe.phase = "finish_search"
            wait(lambda: not win.searching and win.ready, 120000)
            elapsed = clock() - started
            settle()
            probe.stable()
            summary["search_result"] = dict(
                page=win.index + 1, hits=len(win.canvas.hits), elapsed_ms=round(elapsed, 3)
            )
            if win.index != 99999 or len(win.canvas.hits) != 1:
                errors.append("Search did not find the unique last page ID")
            if args.search_load and summary["search"]["during_search"] != args.events:
                errors.append("Search did not overlap every wheel input")
        else:
            for label, delta in (("forward", -120), ("reverse", 120)):
                summary[label] = probe.wheels(label, delta)
            for target in (99999, 84, 54260, 120, 80000, 10, 64901, 98800):
                probe.goto(target)
            summary["fast_reverse"] = probe.wheels("fast_reverse", 360)
            probe.phase = "zoom"
            win.scale(7)
            wait(lambda: win.ready and bool(win.canvas.tiles))
            summary["detail"] = probe.wheels("detail", -360)
        probe.heartbeat.stop()
        app.removeEventFilter(probe)
        summary["jump_ms"] = stats(r["paint_ms"] for r in probe.jumps)
        summary["heartbeat_ms"] = stats(probe.gaps)
        summary["over_100ms"] = sum(t > 100 for t in probe.gaps)
        summary["peak"] = probe.peak
        summary["rss_peak_mib"] = round(
            max(gui + child for _, gui, child in probe.memory) / 2**20, 2
        )
        summary["peak_working_set_mib"] = {
            key: round(p.memory_info().peak_wset / 2**20, 2)
            for key, p in (("gui", probe.process), ("worker", probe.worker))
        }
        meta = dict(
            hashes=hashes,
            fixture=source_hash,
            platform=platform.platform(),
            python=sys.version,
            pyside=PySide6.__version__,
            search_mode="moving"
            if args.search_load
            else "stationary"
            if args.search_reference
            else None,
            qt_platform=app.platformName(),
            refresh=win.screen().refreshRate(),
            dpr=win.devicePixelRatioF(),
            interval=args.interval_ms,
            events=args.events,
            viewport=win.flow.viewport().size().toTuple(),
        )
    finally:
        probe.heartbeat.stop()
        app.removeEventFilter(probe)
        win.close()

    # Reopen after measuring memory. Compare GUI title pixels to fresh native renders.
    from core.engine import Session

    with closing(Session(fixture)) as session:
        for (index, zoom), expected in probe.markers.items():
            data, raw = session.render(index, zoom, preview=True)
            if marker(raw, data["width"], data["height"], data["width"] * 3) != expected:
                errors.append(f"Native title pixels differ on page {index + 1}")
    summary["checked_page_scales"] = len(probe.markers)
    if digest(fixture) != source_hash:
        errors.append("Fixture changed")
    if any(digest(root / name) != code for name, code in hashes.items()):
        errors.append("Source changed during measurement")
    if (
        probe.peak["managed_bytes"] > 48 * 2**20
        or probe.peak["cache"] > 8
        or probe.peak["thumbnails"] > 36
    ):
        errors.append("Image budget exceeded")
    if summary["over_100ms"]:
        errors.append("Heartbeat gap over 100 ms")
    result = dict(
        **meta,
        summary=summary,
        errors=errors,
        counts=probe.counts,
        jumps=probe.jumps,
        rows=probe.rows,
        gaps=probe.gaps,
        memory=probe.memory,
        markers=[[i, zoom, code] for (i, zoom), code in probe.markers.items()],
    )
    report.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    if errors:
        raise RuntimeError(errors[:5])


if __name__ == "__main__":
    main()
