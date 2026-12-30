"""Interrupt and restart a private text batch with --resume on every invocation."""

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from benchmarks.batch_documents import generate, inspect_output, read_pdf, snapshot


def interrupt(process, log, output):
    """Arm the next pause while the first worker starts, then stop between documents."""
    deadline = monotonic() + 60
    pause = output / ".astra-pause"
    consumed = 0
    completed = False
    while monotonic() < deadline:
        # Read only complete flushed lines. Never block on stdout of a hung child.
        lines = log.read_bytes().split(b"\n")[:-1]
        for line in lines[consumed:]:
            event = json.loads(line)
            consumed += 1
            if consumed == 1:
                assert event["status"] == "running" and event["index"] == 1, event
                pause.touch(exist_ok=False)
            if event["status"] == "completed":
                assert event["index"] == 1
                completed = True
            if event["status"] == "paused":
                assert completed and event["index"] == 2
                (output / ".astra-stop").touch(exist_ok=False)
                return
        if process.poll() is not None:
            raise AssertionError(("Exited before pausing", process.returncode, lines[-2:]))
        sleep(0.01)
    raise TimeoutError("No pause before document 2.")


def invoke(command, cwd, env, output, sources, name, code, statuses, operation="text"):
    args = [
        *command,
        operation,
        *sources,
        "--output",
        output,
        "--resume",
        "--pause-file",
        "--stop-file",
    ]
    log = output.parent / f"{name}.jsonl"
    errors = output.parent / f"{name}.stderr"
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
                if code == 130:
                    interrupt(process, log, output)
                actual = process.wait(timeout=90)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)
    assert actual == code and not errors.stat().st_size, (
        name,
        actual,
        errors.read_bytes()[-500:],
        log.read_bytes()[-500:],
    )
    events = [json.loads(line) for line in log.read_bytes().splitlines()]
    assert events[-1] == dict(status="summary", counts=dict(Counter(statuses))), events[-1]
    rows = [e for e in events[:-1] if e["status"] not in ("running", "paused")]
    assert [row["status"] for row in rows] == statuses, rows
    for n, row in enumerate(rows, 1):
        assert row["index"] == n
        suffix = "ocr.pdf" if operation == "ocr" else "text.txt"
        missing = row["status"] in ("pending", "failed")
        assert row["output"] == (None if missing else f"{n:06d}-{suffix}")
    if code == 130:
        assert all(e["index"] == 1 for e in events if e["status"] == "running")
        (output / ".astra-stop").unlink()
        (output / ".astra-pause").unlink()
    assert not list(output.parent.rglob(".pdf-work-*"))
    return rows


def scans(command, cwd, env, root):
    from contextlib import closing

    from pypdf import PdfReader

    from tests.ocr.test_overlay import pixels_and_text, scan_pdf

    inputs, output = root / "scans", root / "searchable"
    output.mkdir()
    paths, truth = [], {}
    for i, rotation in enumerate((0, 90, None, 180, 270), 1):
        path = inputs / str(i) / "Invoice.pdf"
        path.parent.mkdir(parents=True)
        paths.append(path)
        if rotation is None:
            path.write_bytes(b"%PDF-1.7\nUnfinished synthetic invoice")
            continue
        lines = (f"Invoice number {7820 + i}", "The final amount is 250 dollars")
        data, boxes = scan_pdf(lines, rotation)
        path.write_bytes(data)
        truth[i] = (" ".join(lines), boxes)
    original = snapshot(inputs)
    args = command, cwd, env, output, paths
    invoke(*args, "ocr-stop", 130, ["completed"] + ["pending"] * 4, "ocr")
    saved = snapshot(output)
    assert len(saved) == 2
    statuses = ["verified", "completed", "failed", "completed", "completed"]
    rows = invoke(*args, "ocr-retry", 1, statuses, "ocr")
    assert snapshot(inputs) == original and saved.items() <= snapshot(output).items()
    assert len(snapshot(output)) == 8
    for i, (expected, boxes) in truth.items():
        row = rows[i - 1]
        assert row["pages"] == row["recognized"] == 1
        target = output / row["output"]
        before, empty = pixels_and_text(paths[i - 1].read_bytes())
        after, actual = pixels_and_text(target.read_bytes(), boxes)
        assert not empty and before == after and actual == expected, (i, actual)
        with closing(PdfReader(target, strict=True)) as document:
            assert len(document.pages) == 1
            assert " ".join(document.pages[0].extract_text().split()) == expected
    assert not list(root.rglob("*.dpapi"))
    print(
        "Verified OCR restart, corrupt neighbor, four rotations, pixels, order and word positions."
    )


def exercise(command, cwd, root, ocr=False):
    inputs, output, profile = root / "inputs", root / "output", root / "profile"
    output.mkdir()
    profile.mkdir()
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    for key in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP"):
        env[key] = str(profile)
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "PYMUPDF_MESSAGE", "PYMUPDF_LOG"):
        env.pop(key, None)
    sources = []
    for n in range(3):
        folder = inputs / str(n)
        folder.mkdir(parents=True)
        sources.extend(generate(folder)[::2])
    original = snapshot(inputs)
    args = command, cwd, env, output, sources
    remaining = len(sources) - 1

    invoke(*args, "interrupt", 130, ["completed"] + ["pending"] * remaining)
    assert snapshot(inputs) == original
    prior = snapshot(output)
    first = output / "000001-text.txt"
    receipt = output / ".astra-000001-text.receipt"
    assert set(output.iterdir()) == {first, receipt} and receipt.stat().st_size > 0
    inspect_output(first, read_pdf(sources[0]))

    invoke(*args, "restart", 0, ["verified"] + ["completed"] * remaining)
    assert snapshot(inputs) == original
    resumed = snapshot(output)
    assert prior.items() <= resumed.items()
    assert len(resumed) == 2 * len(sources)
    for n, source in enumerate(sources, 1):
        inspect_output(output / f"{n:06d}-text.txt", read_pdf(source))
        blob = (output / f".astra-{n:06d}-text.receipt").read_bytes()
        assert 0 < len(blob) <= 4096
        for encoding in ("utf-8", "utf-16-le"):
            assert source.name.encode(encoding) not in blob
            assert "The library received".encode(encoding) not in blob
    print("Verified restart after a live stop", flush=True)

    # Same byte count and modification time, different text. Never accept the previous receipt or
    # replace the changed file when the original command runs again.
    before = first.read_bytes()
    stamp = first.stat()
    changed = before.replace(b"121", b"921", 1)
    assert before != changed and len(changed) == len(before)
    first.write_bytes(changed)
    os.utime(first, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert first.stat().st_mtime_ns == stamp.st_mtime_ns
    tampered = snapshot(output)
    invoke(*args, "modified", 1, ["existing"] + ["verified"] * remaining)
    assert snapshot(output) == tampered and snapshot(inputs) == original
    print("Verified modified output preserved and refused", flush=True)
    if ocr:
        scans(command, cwd, env, root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", nargs="?", type=Path)
    parser.add_argument("--ocr", action="store_true", help="Include interrupted rotated scan jobs.")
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
    with TemporaryDirectory(prefix="astra-resume-") as temp:
        root = Path(temp).resolve()
        cwd = Path(__file__).resolve().parents[1] if args.source else root
        exercise(command, cwd, root, args.ocr)


if __name__ == "__main__":
    main()
