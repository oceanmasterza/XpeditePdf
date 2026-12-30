"""Process a fixed list of local PDFs. Each JSON line reports progress or an outcome."""

import argparse
import json
import os
import signal
import sys
from pathlib import Path

from core.batch import run


def _emit(record):
    print(json.dumps(record, ensure_ascii=True, separators=(",", ":")), flush=True)


class _Pause:
    def __init__(self, root):
        self.marker = root / ".astra-pause"

    def is_set(self):
        return os.path.lexists(self.marker)


class _Stop:
    def __init__(self, marker):
        self.marker = marker
        self.stopped = False

    def interrupt(self, *_):
        self.stopped = True

    def is_set(self):
        # The batch API pins the output directory before checking this flag.
        if not self.stopped and self.marker is not None and os.path.lexists(self.marker):
            self.stopped = True
        return self.stopped


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation",
        choices=("text", "json", "words", "xml", "translate", "ocr", "compress", "flow", "watch"),
    )
    parser.add_argument("sources", nargs="*", metavar="PDF")
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="Read a UTF-8 JSON array of PDF paths from standard input.",
    )
    parser.add_argument(
        "--output", required=True, help="Existing local NTFS directory. Never replaces files."
    )
    parser.add_argument(
        "--pair", choices=("en-es", "es-en"), help="Translation direction (default en-es)."
    )
    parser.add_argument("--language", help="OCR languages joined by + (default eng).")
    parser.add_argument("--workflow", help="Local workflow JSON for flow or watch.")
    parser.add_argument("--inbox", help="Local watch directory, separate from output.")
    parser.add_argument("--delay", type=float, help="Seconds before the first watch cycle.")
    parser.add_argument("--interval", type=float, help="Seconds between watch cycles (default 10).")
    parser.add_argument(
        "--settle", type=float, help="Seconds to check input stability (default 5)."
    )
    parser.add_argument("--cycles", type=int, help="Stop after this many watch cycles.")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Create and check per-file Windows account receipts for safe retries.",
    )
    parser.add_argument(
        "--pause-file",
        action="store_true",
        help="Wait between documents while .astra-pause exists in the output directory.",
    )
    parser.add_argument(
        "--stop-file",
        action="store_true",
        help="Cancel when .astra-stop appears in the output directory.",
    )
    args = parser.parse_args(argv)
    workflow = args.operation in ("flow", "watch")
    watching = args.operation == "watch"
    if workflow != (args.workflow is not None):
        parser.error("Use --workflow with flow or watch.")
    if workflow and args.resume:
        parser.error("Workflows always verify receipts. Omit --resume.")
    schedule = {
        key: getattr(args, key)
        for key in ("delay", "interval", "settle", "cycles")
        if getattr(args, key) is not None
    }
    if watching:
        if not args.inbox or args.sources or args.stdin:
            parser.error("Watch requires --inbox instead of an input list.")
    elif schedule or args.inbox is not None:
        parser.error("Folder and scheduling options require watch.")
    elif args.stdin == bool(args.sources):
        parser.error("Supply PDF paths or --stdin, exclusively.")
    if args.pair is not None and args.operation != "translate":
        parser.error("--pair requires translate.")
    if args.language is not None and args.operation != "ocr":
        parser.error("--language requires ocr.")
    previous = signal.getsignal(signal.SIGINT)
    try:
        sources = args.sources
        if args.stdin:
            limit = 16 * 1024**2
            raw = sys.stdin.buffer.read(limit + 1)
            if len(raw) > limit:
                raise ValueError
            sources = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(sources, list) or not all(isinstance(p, str) for p in sources):
                raise ValueError
        stop = _Stop(Path(args.output).absolute() / ".astra-stop" if args.stop_file else None)
        signal.signal(signal.SIGINT, stop.interrupt)
        pause = _Pause(Path(args.output).absolute()) if args.pause_file else None
        controls = dict(cancel=stop, pause=pause, progress=_emit)
        if workflow:
            from .batch_flow import load_flow, run_flow

            plan = load_flow(args.workflow)
            if watching:
                from .batch_watch import watch

                counts = watch(args.inbox, args.output, plan, **controls, **schedule)
                _emit(dict(status="summary", counts=counts))
                if stop.stopped or "pending" in counts or "cancelled" in counts:
                    return 130
                return 1 if set(counts) - {"completed", "verified", "skipped"} else 0
            results = run_flow(sources, args.output, plan, **controls)
        else:
            results = run(
                sources,
                args.output,
                args.operation,
                pair=args.pair or "en-es",
                language=args.language if args.language is not None else "eng",
                resume=args.resume,
                **controls,
            )
        counts = {}
        for row in results:
            key = row["status"]
            counts[key] = counts.get(key, 0) + 1
            if key == "pending" and not workflow:
                _emit(row)
        _emit(dict(status="summary", counts=counts))
        if "pending" in counts or "cancelled" in counts:
            return 130
        success = sum(counts.get(key, 0) for key in ("completed", "verified", "skipped"))
        return 0 if success == len(results) else 1
    except KeyboardInterrupt:
        _emit(dict(status="cancelled", code="interrupted_input"))
        return 130
    except (OSError, ValueError, RecursionError):
        _emit(dict(status="error", code="check_inputs_and_destination"))
        return 2
    finally:
        signal.signal(signal.SIGINT, previous)
