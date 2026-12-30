"""Measure uncached render requests through the real worker and Qt receiver.

Keep imports local. A Windows worker reimports this module when it spawns.
"""


def main():
    import hashlib
    import json
    import math
    import tempfile
    from pathlib import Path
    from statistics import median
    from time import perf_counter

    import psutil
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

    from apps.bridge import Bridge
    from benchmarks.large import make_pdf

    app = QCoreApplication([])
    bridge = Bridge()
    loop = QEventLoop()
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    errors = []
    for signal in (bridge.failed, bridge.paint_error, bridge.fatal):
        signal.connect(errors.append)
        signal.connect(loop.quit)

    def request(action, **args):
        result = []

        def done(data):
            result.append(data)
            loop.quit()

        timeout.start(10_000)
        start = perf_counter()
        bridge.submit(action, done, **args)
        loop.exec()
        elapsed = (perf_counter() - start) * 1000
        timeout.stop()
        if errors or not result:
            raise RuntimeError(errors or "Request timed out")
        return elapsed, result.pop()

    def sample(zoom):
        elapsed, data = request("render", index=0, zoom=zoom)
        assert data["words"][-1][4] == "ID000001"
        image = data["image"]
        # Ignore any storage padding beyond the last pixel in a row.
        stride = image.bytesPerLine()
        raw = image.constBits()
        digest = hashlib.sha256()
        for y in range(image.height()):
            digest.update(raw[y * stride : y * stride + image.width() * 3])
        return elapsed, digest.hexdigest(), [image.width(), image.height()]

    def report():
        proc = psutil.Process()
        measures = {}
        delay, state = request("open", path=str(source))
        assert state["count"] == 100
        worker = psutil.Process(bridge.proc.pid)
        measures["open_ms"] = round(delay, 2)
        for zoom in (4 / 3, 3, 6):
            _, expected, size = sample(zoom)
            times = []
            for _ in range(20):
                elapsed, digest, bounds = sample(zoom)
                assert digest == expected and bounds == size
                times.append(round(elapsed, 3))
            measures[str(zoom)] = {
                "size": size,
                "sha256": expected,
                "samples_ms": times,
                "median_p95_ms": [
                    round(median(times), 3),
                    sorted(times)[math.ceil(len(times) * 0.95) - 1],
                ],
                "gui_peak_mib": round(proc.memory_info().peak_wset / 2**20, 2),
                "worker_peak_mib": round(worker.memory_info().peak_wset / 2**20, 2),
            }
        return measures

    base = Path("build/startup")
    base.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="ipc-"))
    source = folder / "test.pdf"
    make_pdf(source, 100)
    try:
        results = report()
        (folder / "report.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(folder, results)
    finally:
        bridge.stop()
        app.processEvents()


if __name__ == "__main__":
    main()
