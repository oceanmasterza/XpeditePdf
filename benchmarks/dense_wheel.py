"""Trace reverse wheel latency on the existing dense P05 fixture from the repo root."""


def main():
    import argparse
    import hashlib
    import json
    import os
    import tempfile
    from collections import Counter
    from pathlib import Path
    from time import perf_counter

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    cli.add_argument("--turns", type=int, default=12)
    cli.add_argument("--idle-first", action="store_true")
    cli.add_argument(
        "--poll", action="store_true", help="Compare with the original QTest polling loop."
    )
    cli.add_argument(
        "--eager",
        action="store_true",
        help="Try an early directional prefetch in the test process.",
    )
    cli.add_argument("--bare", action="store_true", help="Use the pre-tab Window harness.")
    cli.add_argument("--turn-delay", type=int, help="Test a delay in ms. Use -1 for idle only.")
    cli.add_argument(
        "--jump-ms", type=int, nargs="+", help="Add unrelated jumps after these pauses."
    )
    cli.add_argument("--reverse-after", type=int, default=4, help="Turns before a reversal.")
    cli.add_argument("--jump-after", type=int, choices=(1, 2), default=1)
    cli.add_argument(
        "--short-runs",
        type=int,
        choices=(1, 2),
        default=1,
        help="Short runs of two turns before each six-turn run in --continue-ms.",
    )
    cli.add_argument(
        "--continue-ms",
        type=int,
        nargs="+",
        help="Alternate short runs with four further turns at each given cadence before an 8 ms jump.",
    )
    cli.add_argument("--dwell-ms", type=int, default=120)
    cli.add_argument("--reverse", action="store_true", help="Reverse direction every four turns.")
    args = cli.parse_args()
    if not 4 <= args.turns <= 32:
        cli.error("Use 4 to 32 turns per trial.")
    if not 1 <= args.dwell_ms <= 1000:
        cli.error("Expected 1 to 1000 ms dwell")
    if args.short_runs != 1 and not args.continue_ms:
        cli.error("--short-runs requires --continue-ms.")
    if args.continue_ms:
        if args.jump_ms or args.jump_after != 2:
            cli.error("--continue-ms requires --jump-after 2 and no --jump-ms.")
        if len(args.continue_ms) > 8 or any(not 1 <= n <= 1000 for n in args.continue_ms):
            cli.error("Use up to eight turn delays between 1 and 1000 ms.")
        if len(args.continue_ms) != len(set(args.continue_ms)):
            cli.error("Use distinct turn delays.")
    if args.jump_ms and (len(args.jump_ms) > 8 or any(not 1 <= n <= 1000 for n in args.jump_ms)):
        cli.error("Use up to eight jump delays between 1 and 1000 ms.")
    if args.jump_ms and len(set(args.jump_ms)) != len(args.jump_ms):
        cli.error("Use distinct jump delays.")
    if not 1 <= args.reverse_after <= args.turns:
        cli.error("Reversal stride must be within the run length.")
    if args.turn_delay is not None and (args.eager or not -1 <= args.turn_delay <= 42):
        cli.error("Choose either eager mode or an explicit delay between -1 and 42 ms.")
    source = args.file.resolve(strict=True)
    if source.stat().st_size < 1280 * 1536 * 1920 * 3:
        cli.error("Expected the full 1,280-page uncompressed P05 PDF.")
    output_root = Path(__file__).resolve().parents[1] / "build/p05-wheel"
    output_root.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(prefix="run-", dir=output_root))
    output = folder / "trace.json"
    print(output, flush=True)
    os.environ["LOCALAPPDATA"] = str(folder / "profile")

    import psutil
    from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QPointF, Qt, QTimer
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    import apps.bridge as transport
    import apps.navigation as navigation
    import apps.window as ui
    from apps.workspace import Workspace
    from benchmarks.dense_desktop import expected_rgb, require, stats

    modules = {"navigator": navigation.__file__, "window": ui.__file__, "probe": __file__}
    digests = {
        key: hashlib.sha256(Path(file).read_bytes()).hexdigest() for key, file in modules.items()
    }
    require(
        hasattr(navigation.Navigation, "after_turn"),
        "Install the matched navigation trial before running.",
    )
    origin = perf_counter()
    jobs, rows, errors = [], [], []
    phase, flight = "open", None

    def now():
        return (perf_counter() - origin) * 1000

    # Only one wire request is active. Observe the real receiver's RGB strip
    # transfer before Qt queues its signal. Keep no image or callback references.
    receive_image = transport.receive_image

    def read(pipe, width, height):
        job = flight
        job["header"] = now()
        job["rgb_bytes"] = width * height * 3
        image = receive_image(pipe, width, height)
        job["rgb_done"] = now()
        return image

    class Sender:
        def __init__(self, bridge):
            self.bridge = bridge
            self.pipe = bridge.pipe

        def send_bytes(self, message):
            nonlocal flight
            flight = self.bridge.current.trace
            flight["dispatch"] = now()
            self.pipe.send_bytes(message)

    class Bridge(ui.Bridge):
        def start(self):
            super().start()
            self.pipe = Sender(self)

        def submit(self, action, callback, **kwargs):
            job = dict(
                submit=now(), id=len(jobs), phase=phase, action=action, index=kwargs.get("index")
            )
            jobs.append(job)

            def tracked(data):
                job["callback"] = now()
                callback(data)
                job["done"] = now()

            tracked.trace = job
            super().submit(action, tracked, **kwargs)

        def receive(self, reply):
            nonlocal flight
            flight["receive"] = now()
            # A render can inherit the wire request of a promoted prefetch.
            self.current.trace["wire"] = flight["id"]
            if "error" in reply:
                errors.append(reply["error"])
            flight = None
            super().receive(reply)

    class Observer(QObject):
        target = stamp = None

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Paint and win.ready and win.index == self.target:
                self.stamp = now()
                self.target = None
                loop.quit()
            return False

    transport.receive_image = read
    ui.Bridge = Bridge
    app = QApplication([])
    require(app.platformName() == "windows", "Requires a visible Windows Qt desktop")
    app.setStyle("Fusion")
    QMessageBox.exec = lambda box: errors.append(box.text())
    shell = ui.Window() if args.bare else Workspace()
    win = shell if args.bare else shell.current()
    if args.eager or args.turn_delay == -1:
        win.navigation.after_turn = lambda generation: None
    elif args.turn_delay is not None:
        navigation.TURN_DELAY_MS = args.turn_delay
    timer_events = []
    original_after = win.navigation.after_turn

    def trace_turn(generation):
        original_after(generation)
        if win.navigation.turn_timer.isActive():
            timer_events.append(
                dict(action="armed", time=now(), index=win.index, generation=generation)
            )

    def trace_fire():
        timer_events.append(
            dict(
                action="timeout", time=now(), index=win.index, generation=win.navigation.generation
            )
        )

    win.navigation.after_turn = trace_turn
    win.navigation.turn_timer.timeout.connect(trace_fire)
    shell.resize(1200, 850)
    win.bridge.fatal.connect(errors.append)
    win.bridge.paint_error.connect(errors.append)
    loop = QEventLoop()
    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)

    def dwell(delay):
        if args.poll:
            QTest.qWait(delay)
        else:
            timer.start(delay)
            loop.exec()
            timer.stop()

    observer = Observer()
    win.canvas.installEventFilter(observer)

    def measure(index, operation):
        observer.target, observer.stamp = index, None
        start = now()
        operation()
        if args.poll:
            while observer.stamp is None and not errors and now() - start < 60_000:
                QTest.qWait(3)
        elif observer.stamp is None and not errors:
            dwell(60_000)
        require(
            not errors and observer.stamp is not None, errors or f"Page {index + 1} paint timeout"
        )
        data = win.canvas.data
        text = " ".join(w[4] for w in data["words"])
        require(
            win.ready
            and win.index == data["index"] == win.side.current == index
            and win.page.text() == str(index + 1)
            and text == f"Field report ID{index + 1:06d}",
            f"Wrong identity for page {index + 1}: {text}",
        )
        image = data["image"]
        rgb = image.pixelColor(image.width() // 2, image.height() // 2).getRgb()[:3]
        require(max(abs(a - b) for a, b in zip(rgb, expected_rgb(index))) <= 2, f"Wrong RGB {rgb}")
        cache_bytes = sum(frame["image"].sizeInBytes() for frame in win.cache.values())
        require(
            len(win.cache) <= navigation.CACHE_PAGES and cache_bytes <= navigation.CACHE_BYTES,
            "Cache exceeded",
        )
        return dict(
            cache_bytes=cache_bytes,
            detail=bool(data.get("detail")),
            phase=phase,
            page=index + 1,
            start=start,
            paint=observer.stamp,
            total=observer.stamp - start,
            rgb=rgb,
            text=text,
        )

    def turn(direction, jump=None):
        previous_paint = observer.stamp
        index = win.index + direction if jump is None else jump
        bar = win.paper.verticalScrollBar()
        bar.setValue(0 if direction == -1 else bar.maximum())
        viewport = win.paper.viewport()
        center = viewport.rect().center()
        event = QWheelEvent(
            QPointF(center),
            QPointF(viewport.mapToGlobal(center)),
            QPoint(),
            QPoint(0, -120 * direction),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        rev, _, zoom, ratio = win.key
        hit = (rev, index, zoom, ratio) in win.cache
        inflight = flight["id"] if flight else None
        queued = [callback.trace["id"] for _, callback in win.bridge.queue.values()]
        first = len(jobs)
        resume = win.navigation.resume

        def predict():
            resume()
            if win.ready and win.index == index and win.flow is None:
                win.navigation.prefetch()

        if args.eager and jump is None:
            win.navigation.resume = predict
        try:
            if jump is None:
                row = measure(index, lambda: app.sendEvent(viewport, event))
            else:
                require(not hit, "Expected an uncached jump.")
                row = measure(index, lambda: win.goto(index))
        finally:
            win.navigation.resume = resume
        row.update(hit=hit, inflight=inflight, queued=queued, dwell=row["start"] - previous_paint)
        render = [j for j in jobs[first:] if j["action"] == "render" and j["index"] == index]
        require(len(render) == int(not hit), f"Unexpected foreground request: {render}")
        if render:
            request = render[0]
            wire = jobs[request["wire"]]
            sent = wire["dispatch"]
            reply = wire["receive"]
            submit = request["submit"]
            callback = request["callback"]
            row.update(
                job=request["id"],
                wire=wire["id"],
                promoted=wire["action"] == "prefetch",
                prepare=submit - row["start"],
                queue=max(0, sent - submit),
                service=reply - max(submit, sent),
                dispatch_to_receive=reply - sent,
                to_header=wire["header"] - sent,
                transfer=wire["rgb_done"] - wire["header"],
                qt_delivery=reply - wire["rgb_done"],
                receive_to_callback=callback - reply,
                callback_to_paint=row["paint"] - callback,
                callback_time=request["done"] - callback,
                after_callback=row["paint"] - request["done"],
            )
        rows.append(row)

    def summary():
        selected = [r for r in rows if r["phase"] == phase]
        fields = (
            "total",
            "dwell",
            "prepare",
            "queue",
            "service",
            "dispatch_to_receive",
            "to_header",
            "transfer",
            "qt_delivery",
            "receive_to_callback",
            "callback_to_paint",
            "callback_time",
            "after_callback",
        )
        return dict(
            peak_cache=max(r["cache_bytes"] for r in selected),
            first_ms=selected[0]["total"],
            subsequent_ms=stats(r["total"] for r in selected[1:]),
            hits=sum(r["hit"] for r in selected),
            promoted=sum(r.get("promoted", False) for r in selected),
            inflight=Counter(
                jobs[r["inflight"]]["action"] if r["inflight"] is not None else "none"
                for r in selected
            ),
            sent=Counter(j["action"] for j in jobs if j["phase"] == phase and "dispatch" in j),
            median_p95_max_ms={
                k: stats(r[k] for r in selected if k in r)
                for k in fields
                if any(k in r for r in selected)
            },
        )

    result = dict(
        bare=args.bare,
        turn_delay=None
        if args.eager
        else (-1 if args.turn_delay == -1 else navigation.TURN_DELAY_MS),
        modules=digests,
        timer_events=timer_events,
        turns=args.turns,
        idle_first=args.idle_first,
        jump_ms=args.jump_ms,
        continue_ms=args.continue_ms,
        short_runs=args.short_runs,
        jump_after=args.jump_after,
        reverse_after=args.reverse_after,
        poll=args.poll,
        eager=args.eager,
        reverse=args.reverse,
        dwell_ms=args.dwell_ms,
        bytes=source.stat().st_size,
        scale=win.devicePixelRatioF(),
        hz=win.screen().refreshRate(),
        jobs=jobs,
        rows=rows,
        summary={},
    )
    try:
        shell.show()
        dwell(150)
        measure(0, lambda: win.open_file(source) if args.bare else shell.open_paths([source]))
        require(win.state["count"] == 1280, "Wrong page count")
        for anchor, delay in zip(
            (1279, 1246), (args.dwell_ms, 0) if args.idle_first else (0, args.dwell_ms)
        ):
            phase = "anchor"
            measure(anchor, lambda: win.goto(anchor))
            phase = "idle" if delay else "immediate"
            for step in range(args.turns):
                if delay:
                    dwell(delay)
                turn(1 if args.reverse and (step // args.reverse_after) % 2 else -1)
            result["summary"][phase] = summary()
            print(phase, json.dumps(result["summary"][phase], indent=2), flush=True)
        for trial, pause in enumerate(args.jump_ms or args.continue_ms or []):
            # A prediction in the previous direction can occupy the worker just
            # as a different uncached sheet becomes the foreground target.
            phase = "anchor"
            measure(1180, lambda: win.goto(1180))
            for step in range(args.turns):
                phase = "before_jump"
                for _ in range(args.jump_after):
                    turn(1 if step % 2 else -1)
                if args.continue_ms and step % (args.short_runs + 1) == args.short_runs:
                    for ordinal in (3, 4, 5, 6):
                        phase = f"continued_{pause}_{ordinal}"
                        dwell(pause)
                        turn(1 if step % 2 else -1)
                dwell(8 if args.continue_ms else pause)
                phase = f"jump_{pause}"
                # Keep adjacent predictions out of the previous hot neighbourhood.
                turn(0, jump=10 + (11 * (trial * args.turns + step)) % 1100)
            result["summary"][phase] = summary()
            print(phase, json.dumps(result["summary"][phase]), flush=True)
            if args.continue_ms:
                for ordinal in (3, 4, 5, 6):
                    phase = f"continued_{pause}_{ordinal}"
                    result["summary"][phase] = summary()
                    print(phase, json.dumps(result["summary"][phase]), flush=True)
        result["peak_working_sets"] = {
            name: proc.memory_info().peak_wset
            for name, proc in (
                ("parent", psutil.Process()),
                ("worker", psutil.Process(win.bridge.proc.pid)),
            )
        }
        require(not errors and not win.state["dirty"], errors or "Unexpected edit")
        if args.turn_delay != -1 and not args.eager:
            require(
                any(e["action"] == "armed" for e in timer_events),
                "No eligible turn. Check zoom and display scale.",
            )
            if navigation.TURN_DELAY_MS < args.dwell_ms - 5:
                require(
                    any(e["action"] == "timeout" for e in timer_events),
                    "Predictions were not exercised",
                )
        else:
            require(not timer_events, "Unexpected trial timer")
        result["verified"] = True
    finally:
        win.bridge.stop()
        shell.hide()
        output.write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
