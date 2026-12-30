"""Measure Reader navigation against a live or archived source tree.

Windows spawn reimports this module in the PDF worker. Import the GUI, psutil
and instrumentation only in main(), which runs exclusively in the parent.
"""


def main():
    import argparse
    import hashlib
    import json
    import math
    import os
    import platform
    import random
    import sys
    import tempfile
    from collections import Counter
    from pathlib import Path
    from statistics import median
    from time import perf_counter

    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "file",
        nargs="?",
        type=Path,
        help="100,000-page ID fixture from benchmarks.large",
    )
    parser.add_argument("--source-root", type=Path, default=root)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--dwell-ms", type=int, default=120)
    parser.add_argument(
        "--poll", action="store_true", help="Diagnostic only. Poll via QTest.qWait(3) as in desktop"
    )
    parser.add_argument("--compare", type=Path, help="Earlier report for exact image/word checks")
    args = parser.parse_args()
    if not 4 <= args.samples <= 100 or not 1 <= args.dwell_ms <= 2000:
        parser.error("Expected 4..100 samples and 1..2000 ms dwell")
    source = args.source_root.resolve(strict=True)
    if args.file is None:
        candidates = sorted((root / "build/fixtures").glob("large-*/pages-100000.pdf"))
        if not candidates:
            parser.error("Generate the fixture with python -m benchmarks.large or supply its path")
        args.file = candidates[0]
    fixture = args.file.resolve(strict=True)
    if args.compare:
        args.compare = args.compare.resolve(strict=True)
    sys.path.insert(0, str(source))
    os.chdir(source)

    import psutil
    import PySide6
    from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    if args.poll:
        from PySide6.QtTest import QTest

    import apps.window as ui
    import core.worker

    if any(
        not Path(module.__file__).resolve().is_relative_to(source) for module in (ui, core.worker)
    ):
        raise RuntimeError("Wrong source tree loaded")

    def digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    def stats(values):
        values = sorted(values)
        if not values:
            return None
        return [round(x, 3) for x in (median(values), values[math.ceil(0.95 * len(values)) - 1])]

    def now():
        return 1000 * (perf_counter() - epoch)

    epoch = perf_counter()
    phase = "setup"
    dispatched = []
    submissions = Counter()
    errors = []

    class SendObserver:
        """Observe accepted requests without modifying the receiver or its bytes."""

        def __init__(self, pipe):
            self.pipe = pipe

        def send_bytes(self, message):
            request = json.loads(message)
            action, index = request["action"], request.get("index")
            kind = "foreground" if action == "render" else action
            submitted = pending.pop((kind, index), None)
            dispatched.append(
                dict(phase=phase, kind=kind, index=index, submit=submitted, send=now())
            )
            self.pipe.send_bytes(message)

    pending = {}

    class Bridge(ui.Bridge):
        def start(self):
            super().start()
            self.pipe = SendObserver(self.pipe)

        def submit(self, action, callback, **kwargs):
            index = kwargs.get("index")
            kind = "foreground" if action == "render" else action
            submissions[phase, kind] += 1
            pending[kind, index] = now()
            super().submit(action, callback, **kwargs)

        def receive(self, reply):
            if "progress" not in reply:
                job = dispatched[-1]
                job["reply"] = now()
                if "error" in reply:
                    errors.append(reply["error"])
            super().receive(reply)
            monitor.check_cache()

    class Monitor(QObject):
        def __init__(self):
            super().__init__()
            self.loop = QEventLoop()
            self.timeout = QTimer()
            self.timeout.setSingleShot(True)
            self.timeout.setTimerType(Qt.TimerType.PreciseTimer)
            self.timeout.timeout.connect(self.loop.quit)
            self.target = None
            self.painted = None
            self.cache_max = 0
            self.gaps = []
            self.last = now()
            self.memory = []
            self.process = psutil.Process()
            self.timer = QTimer()
            self.timer.setTimerType(Qt.TimerType.PreciseTimer)
            self.timer.timeout.connect(self.tick)
            self.timer.start(10)
            self.sample = QTimer()
            self.sample.timeout.connect(self.rss)
            self.sample.start(100)

        def tick(self):
            tick = now()
            self.gaps.append(tick - self.last)
            self.last = tick

        def rss(self):
            tree = [self.process, *self.process.children(recursive=True)]
            self.memory.append([now(), sum(p.memory_info().rss for p in tree) / 2**20])

        def check_cache(self):
            size = sum(item["image"].sizeInBytes() for item in win.cache.values())
            tiles = getattr(win.canvas, "tiles", {})
            size += sum(item["image"].sizeInBytes() for item in tiles.values())
            self.cache_max = max(self.cache_max, size)
            if size > 48 * 2**20 or len(win.cache) > 8 or len(win.model.cache) > 36:
                errors.append("Cache limit exceeded")

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Paint and win.ready:
                stamp = now()
                data = win.canvas.data
                if (
                    not data
                    or data["index"] != win.index
                    or win.page.text() != str(win.index + 1)
                    or win.side.current != win.index
                    or not data["words"]
                    or data["words"][-1][4] != f"ID{win.index + 1:06d}"
                    or data["image"].isNull()
                    or data["image"].size().toTuple() != (data["width"], data["height"])
                    or data["zoom"] != win.zoom * win.devicePixelRatioF()
                ):
                    errors.append(f"Wrong content at page {win.index + 1}")
                if self.target is not None and self.painted is None:
                    if win.index != self.target:
                        errors.append(f"Expected {self.target}, painted {win.index}")
                    self.painted = stamp
                    self.loop.quit()
            return False

        def wait(self, delay):
            self.timeout.start(delay)
            self.loop.exec()
            self.timeout.stop()
            if errors:
                raise RuntimeError(errors)

        def navigate(self, targets, opening=False):
            group_start = now()
            for index in targets[:-1]:
                win.goto(index)
            index = targets[-1]
            self.target, self.painted = index, None
            start = now()
            if opening:
                win.open_file(fixture)
            else:
                win.goto(index)
            hit = win.ready and win.index == index
            if args.poll:
                while self.painted is None and not errors and now() - start < 10_000:
                    QTest.qWait(3)
            elif self.painted is None:
                self.wait(10_000)
            self.target = None
            if self.painted is None or errors:
                raise RuntimeError(errors or f"No paint for {index + 1} in {phase}")
            self.check_cache()
            result = dict(phase=phase, index=index, hit=hit, start=start, ms=self.painted - start)
            if len(targets) > 1:
                result["burst_ms"] = self.painted - group_start
            if not hit:
                job = next(
                    item
                    for item in reversed(dispatched)
                    if item["index"] == index
                    and item["kind"] in ("foreground", "prefetch")
                    and start <= item.get("reply", 0) <= self.painted
                )
                if job["submit"] is None and job["kind"] == "foreground":
                    raise RuntimeError(f"Missing foreground submission for {index}")
                submitted = max(start, job["submit"] or start)
                result.update(
                    kind=job["kind"],
                    prepare=submitted - start,
                    queue=max(0, job["send"] - submitted),
                    service=job["reply"] - max(start, job["send"]),
                    draw=self.painted - job["reply"],
                )
            data = win.canvas.data
            # Outside the timed interval. Keep no QImages alive between requests.
            result["pixels"] = hashlib.sha256(data["image"].constBits()).hexdigest()
            result["words"] = data["words"]
            return result

    def report(rows, label):
        selected = [item for item in rows if item["phase"] == label]
        counts = Counter(job["kind"] for job in dispatched if job["phase"] == label)
        return {
            "n": len(selected),
            "hits": sum(int(x["hit"]) for x in selected),
            **{
                k: stats(x[k] for x in selected if k in x)
                for k in ("ms", "queue", "service", "draw")
            },
            "submit": {k: v for (p, k), v in submissions.items() if p == label},
            "dispatch": dict(counts),
        }

    def sequence():
        n = args.samples
        rng = random.Random(137)
        for pace, delay, base in (("fast", 0, 1000), ("idle", args.dwell_ms, 40_000)):
            yield f"{pace}_forward", base, [[base + i] for i in range(1, n + 1)], delay
            end = base + 10000
            yield f"{pace}_reverse", end, [[end - i] for i in range(1, n + 1)], delay
            pages = rng.sample(range(base + 20000, base + 30000), n + 1)
            yield f"{pace}_random", pages[0], [[i] for i in pages[1:]], delay
        yield "burst", 90000, [list(range(i, i + 4)) for i in range(90001, 90001 + 4 * n, 4)], 0
        yield "bounce", 99000, [[99001 - (i % 2)] for i in range(n)], 0

    def fingerprints(rows):
        return [(row["phase"], row["index"], row["pixels"], row["words"]) for row in rows]

    output = root / "build/navigation"
    output.mkdir(exist_ok=True, parents=True)
    path = Path(tempfile.mkdtemp(prefix="run-", dir=output)) / "report.json"
    print(path, flush=True)
    checksums = {
        name: digest(source / name)
        for name in (
            "apps/window.py",
            "apps/view.py",
            "apps/bridge.py",
            "apps/navigation.py",
            "apps/theme.py",
            "core/worker.py",
            "core/engine.py",
        )
        if (source / name).is_file()
    }
    before = digest(fixture)
    ui.Bridge = Bridge
    app = QApplication([])
    app.setStyle("Fusion")
    win = ui.Window()
    monitor = Monitor()
    win.canvas.installEventFilter(monitor)
    win.bridge.fatal.connect(errors.append)
    win.bridge.paint_error.connect(errors.append)
    QMessageBox.exec = lambda box: errors.append(box.text())
    try:
        win.show()
        monitor.wait(150)
        monitor.last = now()
        monitor.gaps.clear()
        rows = [monitor.navigate([0], opening=True)]
        if win.state["count"] != 100000:
            raise ValueError("Expected the 100,000-page benchmark fixture")
        summary = {}
        for label, anchor, targets, delay in sequence():
            phase = "setup"
            rows.append(monitor.navigate([anchor]))
            monitor.wait(200)
            phase = label
            for group in targets:
                rows.append(monitor.navigate(group))
                if delay:
                    monitor.wait(delay)
            monitor.wait(200)
            summary[label] = report(rows, label)
            print(label, summary[label], flush=True)
        monitor.rss()
        worker = psutil.Process(win.bridge.proc.pid)
        qt = [m.path for m in worker.memory_maps() if Path(m.path).name.lower().startswith("qt6")]
        if qt or errors:
            raise RuntimeError(qt or errors)
        result = {
            "source": str(source),
            "hashes": checksums,
            "changed_during_run": [
                name for name in checksums if digest(source / name) != checksums[name]
            ],
            "sha256": before,
            "platform": platform.platform(),
            "python": sys.version,
            "pyside": PySide6.__version__,
            "poll": args.poll,
            "dwell_ms": args.dwell_ms,
            "refresh": win.screen().refreshRate(),
            "dpr": win.devicePixelRatioF(),
            "worker_qt": qt,
            "tree_peak_mib": round(max(i[1] for i in monitor.memory), 2),
            "cache_peak_mib": round(monitor.cache_max / 2**20, 2),
            "gaps_ms": stats(monitor.gaps),
            "max_gap": round(max(monitor.gaps), 2),
            "gaps_over_100ms": sum(gap > 100 for gap in monitor.gaps),
            "first_ms": round(rows[0]["ms"], 2),
        }
        print(result, flush=True)
        result.update(summary=summary, requests=rows, dispatched=dispatched, rss=monitor.memory)
        path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    finally:
        win.close()
    if digest(fixture) != before:
        raise RuntimeError("Input changed")
    if args.compare:
        prior = json.loads(args.compare.read_text(encoding="utf-8"))
        if (
            before != prior["sha256"]
            or prior["dwell_ms"] != args.dwell_ms
            or prior["dpr"] != result["dpr"]
            or fingerprints(rows) != fingerprints(prior["requests"])
        ):
            raise RuntimeError(
                "Source, dwell, display scale, page sequence, pixels or text diverged"
            )
        print(f"All {len(rows)} pages match {args.compare}")
    if result["gaps_over_100ms"]:
        raise RuntimeError("Qt heartbeat gap above 100 ms")


if __name__ == "__main__":
    main()
