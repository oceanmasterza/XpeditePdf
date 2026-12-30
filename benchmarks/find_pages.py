"""Measure Reader page-list searches and event loop gaps on the 100,000 page kit."""


def main():
    import argparse
    import hashlib
    import json
    import os
    import tempfile
    from math import ceil
    from pathlib import Path
    from statistics import median
    from time import perf_counter

    import psutil
    from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from apps.navigation import CACHE_BYTES, CACHE_PAGES
    from apps.search_pages import FindPages
    from apps.window import Window

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    args = cli.parse_args()
    path = args.file.resolve(strict=True)

    def verify():
        with path.open("rb") as f:
            assert (
                hashlib.file_digest(f, "sha256").hexdigest()
                == "4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7"
            )

    verify()
    base = Path("build")
    base.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="find-pages-")).resolve()
    print(folder, flush=True)
    os.environ["LOCALAPPDATA"] = str(folder / "profile")
    app = QApplication([])
    app.setStyle("Fusion")
    w = Window()
    w.show()

    def wait(check):
        limit = perf_counter() + 60
        while not check():
            assert perf_counter() < limit and not w.bridge.dead, w.note.text()
            QTest.qWait(3)

    def elapsed(t):
        return round((perf_counter() - t) * 1000, 3)

    def dialog():
        widget = app.activeModalWidget()
        return widget if isinstance(widget, FindPages) else None

    ticks = []
    memory = []
    process = psutil.Process()

    def sample():
        try:
            memory.append(
                sum(p.memory_info().rss for p in [process, *process.children(recursive=True)])
                / 2**20
            )
        except psutil.NoSuchProcess:
            pass

    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.timeout.connect(lambda: ticks.append(perf_counter()))
    sampler = QTimer()
    sampler.timeout.connect(sample)

    def start(text):
        w.show_find()
        w.search.setText(text)
        t = perf_counter()
        QTest.mouseClick(w.find_pages_button, Qt.MouseButton.LeftButton)
        assert w.searching
        return t

    record = {"hz": w.screen().refreshRate(), "scale": w.devicePixelRatioF()}
    try:
        w.open_file(path)
        wait(lambda: w.ready and not w.busy)
        assert w.state["count"] == 100000
        QTest.qWait(250)
        sampler.start(150)
        timer.start(10)
        t = start("ID100000")
        wait(dialog)
        record["cold_list_ms"] = elapsed(t)
        d = dialog()
        assert list(d.matches.pages) == [99999]
        d.reject()
        wait(lambda: not dialog())
        QTest.qWait(80)
        t = start("report")
        QTest.qWait(90)
        assert w.searching
        jump = perf_counter()
        w.goto(92345)
        wait(lambda: w.ready and w.canvas.data["index"] == 92345)
        record["navigate_ms"] = elapsed(jump)
        assert w.searching
        wait(dialog)
        record["all_list_ms"] = elapsed(t)
        d = dialog()
        assert len(d.matches.pages) == 100000
        record["array_bytes"] = d.matches.pages.__sizeof__()
        assert all(i == number for i, number in enumerate(d.matches.pages))
        t = perf_counter()
        d.start.setText("97531")
        assert d.target == 97530
        wait(lambda: not d.preview.pixmap().isNull())
        record["preview_ms"] = elapsed(t)
        d.grab().save(str(folder / "matches.png"))
        t = perf_counter()
        QTest.mouseClick(d.go, Qt.MouseButton.LeftButton)
        wait(lambda: w.ready and not w.busy and w.index == 97530 and w.canvas.hits)
        record["open_target_ms"] = elapsed(t)
        assert len(w.canvas.hits) == 1 and w.canvas.data["words"][-1][4] == "ID097531"
        w.grab().save(str(folder / "target.png"))
        start("Field")
        QTest.qWait(110)
        assert w.searching
        t = perf_counter()
        QTest.keyClick(w, Qt.Key.Key_Escape)
        wait(lambda: not w.busy and not w.searching)
        assert not dialog() and w.index == 97530 and not w.state["dirty"]
        record["cancel_ms"] = elapsed(t)
        t = start("absent987654")
        wait(lambda: not w.busy)
        assert not dialog() and "No matching pages" in w.note.text()
        record["missing_ms"] = elapsed(t)

        # Check the complete navigation path independently of result counting.
        # A page label changing before its raster arrives is insufficient.
        pages = []

        def check_page(index):
            wait(
                lambda: (
                    w.ready and not w.busy and w.index == index and w.canvas.data["index"] == index
                )
            )
            assert w.side.current == index and w.page.text() == str(index + 1)
            data = w.canvas.data
            assert not data["image"].isNull()
            assert " ".join(word[4] for word in data["words"]) == f"Field report ID{index + 1:06d}"
            assert len(w.cache) <= CACHE_PAGES and len(w.model.cache) <= 36
            size = sum(v["image"].sizeInBytes() for v in w.cache.values())
            assert size <= CACHE_BYTES
            pages.append(dict(page=index + 1, cache_bytes=size, cache_count=len(w.cache)))
            sample()

        t = perf_counter()
        w.goto(99999)
        check_page(99999)
        record["last_ms"] = elapsed(t)
        viewport = w.paper.viewport()
        centre = viewport.rect().center()
        for index in range(99998, 99986, -1):
            w.paper.verticalScrollBar().setValue(0)
            wheel = QWheelEvent(
                QPointF(centre),
                QPointF(viewport.mapToGlobal(centre)),
                QPoint(),
                QPoint(0, 120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            app.sendEvent(viewport, wheel)
            check_page(index)
        t = perf_counter()
        w.goto(0)
        check_page(0)
        record["return_ms"] = elapsed(t)
        record["cache_peak_bytes"] = max(item["cache_bytes"] for item in pages)
        record["navigation_pages"] = [item["page"] for item in pages]
        assert not w.state["dirty"] and not w.canvas.hits
        QTest.qWait(120)
        gaps = sorted((b - a) * 1000 for a, b in zip(ticks, ticks[1:]))
        record["timer_gaps_median_p95_max_ms"] = [
            round(x, 3) for x in [median(gaps), gaps[ceil(len(gaps) * 0.95) - 1], max(gaps)]
        ]
        record["over_100ms"] = sum(g > 100 for g in gaps)
        record["peak_mib"] = round(max(memory), 3)
        verify()
        assert not list(folder.rglob("*.dpapi"))
        data = json.dumps(record, indent=2)
        (folder / "results.json").write_text(data)
        print(data)
    finally:
        timer.stop()
        sampler.stop()
        if dialog():
            dialog().reject()
        if w.busy:
            w.bridge.stop()
            w.hide()
        else:
            w.close()


if __name__ == "__main__":
    main()
