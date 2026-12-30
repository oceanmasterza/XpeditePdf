"""Check Batch.exe pause, resume and stop markers without an interactive console."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from benchmarks.batch_documents import generate, inspect_output, read_pdf, snapshot


def wait_paused(process, log, errors):
    deadline = monotonic() + 30
    while monotonic() < deadline:
        # Only parse a complete flushed line. Reading a pipe directly here can
        # block indefinitely if a broken CLI never announces the pause.
        line, newline, _ = log.read_bytes().partition(b"\n")
        if newline:
            event = json.loads(line)
            assert event["status"] == "paused" and event["index"] == 1, event
            return
        if process.poll() is not None:
            raise AssertionError((process.returncode, errors.read_bytes()[-500:]))
        sleep(0.05)
    raise TimeoutError("No pause event before document 1.")


def exercise(command, cwd, root, sources, stop):
    trial = root / ("stop" if stop else "resume")
    output, profile = trial / "output", trial / "profile"
    output.mkdir(parents=True)
    profile.mkdir()
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    for key in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP"):
        env[key] = str(profile)
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH"):
        env.pop(key, None)
    diagnostics = []
    for key in ("PYMUPDF_MESSAGE", "PYMUPDF_LOG"):
        path = trial / key
        path.write_bytes(b"keep")
        env[key] = f"path:{path}"
        diagnostics.append(path)
    pause, cancel = output / ".astra-pause", output / ".astra-stop"
    pause.write_bytes(b"hold")
    args = [*command, "text", *sources, "--output", output, "--pause-file", "--stop-file"]
    log, errors = trial / "events.jsonl", trial / "stderr.txt"
    with log.open("xb") as stdout, errors.open("xb") as stderr:
        with subprocess.Popen(
            args,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ) as process:
            try:
                wait_paused(process, log, errors)
                sleep(0.25)
                assert process.poll() is None and set(output.iterdir()) == {pause}
                assert len(log.read_bytes().splitlines()) == 1, "Work advanced while paused."
                assert pause.read_bytes() == b"hold"
                if stop:
                    cancel.write_bytes(b"stop")
                else:
                    pause.unlink()
                code = process.wait(timeout=60)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)
    assert code == (130 if stop else 0) and not errors.stat().st_size, (
        code,
        errors.read_bytes()[-500:],
        log.read_bytes()[-500:],
    )
    events = [json.loads(line) for line in log.read_bytes().splitlines()]
    assert all(p.read_bytes() == b"keep" for p in diagnostics)
    status = "pending" if stop else "completed"
    assert events[-1] == {"status": "summary", "counts": {status: len(sources)}}
    rows = [e for e in events[:-1] if e["status"] not in ("paused", "running")]
    assert [row["index"] for row in rows] == [1, 2]
    assert all(row["status"] == status for row in rows)
    if stop:
        assert not any(e["status"] == "running" for e in events)
        assert all(row["output"] is None for row in rows)
        assert set(output.iterdir()) == {pause, cancel}
        assert pause.read_bytes() == b"hold" and cancel.read_bytes() == b"stop"
    else:
        names = ["000001-text.txt", "000002-text.txt"]
        assert [row["output"] for row in rows] == names
        assert set(output.iterdir()) == {output / name for name in names}
        for name, source in zip(names, sources, strict=True):
            inspect_output(output / name, read_pdf(source))
    assert not list(trial.rglob(".pdf-work-*")) and not list(trial.rglob("*.dpapi"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", nargs="?", type=Path)
    parser.add_argument(
        "--source", action="store_true", help="Run the source CLI with this Python."
    )
    args = parser.parse_args()
    if not __debug__ or os.name != "nt":
        parser.error("Requires Windows and enabled assertions.")
    if args.source == bool(args.bundle):
        parser.error("Supply a package directory or --source.")
    command = (
        [sys.executable, "-B", "-m", "tools.batch"]
        if args.source
        else [(args.bundle / "Batch.exe").resolve(strict=True)]
    )
    with TemporaryDirectory(prefix="astra-pause-") as temp:
        root = Path(temp).resolve()
        inputs = root / "input"
        inputs.mkdir()
        sources = generate(inputs)[::2]
        expected = snapshot(inputs)
        cwd = Path(__file__).resolve().parents[1] if args.source else root
        for stop in (False, True):
            exercise(command, cwd, root, sources, stop)
            assert snapshot(inputs) == expected
            print("Verified stop while paused" if stop else "Verified pause and resume", flush=True)


if __name__ == "__main__":
    main()
