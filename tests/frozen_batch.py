"""End-to-end batch checks on a private package, without interactive windows."""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from pypdf import PdfReader

from benchmarks.batch_documents import SENTINEL, generate, inspect_output, read_pdf, snapshot
from tests.ocr.targets import SAMPLES
from tests.ocr.test_overlay import scan_pdf


def exercise(exe, root, operation, sources, expected, resume=False):
    output = root / operation
    output.mkdir()
    profile = root / "profile"
    profile.mkdir(exist_ok=True)
    env = dict(
        os.environ,
        LOCALAPPDATA=str(profile),
        APPDATA=str(profile),
        USERPROFILE=str(profile),
        TEMP=str(profile),
        TMP=str(profile),
        QT_QPA_PLATFORM="offscreen",
    )
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH"):
        env.pop(key, None)

    def invoke(inputs, code, *, verify=False):
        options = ["--resume"] if verify else []
        proc = subprocess.run(
            [exe, operation, "--stdin", "--output", str(output), *options],
            env=env,
            input=json.dumps([str(path) for path in inputs]).encode(),
            cwd=root,
            capture_output=True,
            timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert proc.returncode == code and not proc.stderr, (
            proc.returncode,
            proc.stderr[-500:],
            proc.stdout[-500:],
        )
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        assert events[-1]["status"] == "summary"
        rows = [e for e in events[:-1] if e["status"] != "running"]
        assert [r["index"] for r in rows] == list(range(1, len(inputs) + 1))
        return rows

    if operation == "compress":
        from benchmarks.compact import compare

        rows = invoke(sources, 0)
        target = output / "000001-compress.pdf"
        assert rows == [
            dict(
                index=1,
                output=target.name,
                pages=4,
                status="completed",
                code="ok",
                original=sources[0].stat().st_size,
                written=target.stat().st_size,
            )
        ]
        assert 0 < rows[0]["written"] < rows[0]["original"]
        compare(sources[0], target)
        again = invoke([sources[0], target], 1)
        assert again[0]["status"] == "existing"
        assert again[1]["status"] == "unchanged" and again[1]["code"] == "not_smaller"
        assert set(output.iterdir()) == {target}
    elif operation == "ocr":
        rows = invoke(sources, 1 if len(sources) == 2 else 0)
        assert rows[:1] == [
            dict(
                index=1,
                status="completed",
                code="ok",
                output="000001-ocr.pdf",
                pages=1,
                recognized=1,
            )
        ]
        target = output / "000001-ocr.pdf"
        with closing(PdfReader(target, strict=True)) as doc:
            assert len(doc.pages) == 1
            assert " ".join(doc.pages[0].extract_text().split()) == " ".join(SAMPLES["eng"])
        assert read_pdf(target) == [" ".join(SAMPLES["eng"])]
        if len(sources) == 2:
            assert rows[1] == dict(
                index=2,
                status="review",
                code="check_text_layer",
                output="000002-ocr.pdf",
                pages=6,
                recognized=2,
                mixed=[3, 4, 5],
            )
            pages = read_pdf(output / rows[1]["output"])
            assert len(pages) == 6 and "Invoice" in pages[0]
            assert pages[2:] == read_pdf(sources[1])[2:]
    else:
        rows = invoke(sources, 1)
        assert [r["status"] for r in rows] == ["completed", "failed", "completed"], rows
        suffix = "txt" if operation == "text" else "html"
        for n in (1, 3):
            name = f"{n:06d}-{operation}.{suffix}"
            assert rows[n - 1]["output"] == name
            inspect_output(output / name, read_pdf(sources[n - 1]))
        assert len(list(output.iterdir())) == 2
        sentinel = output / f"000002-{operation}.{suffix}"
        sentinel.write_bytes(SENTINEL)
        before = snapshot(output)
        assert all(r["status"] == "existing" for r in invoke(sources, 1))
        assert snapshot(output) == before
    if resume:
        output = root / f"{operation}-resume"
        output.mkdir()
        first = invoke(sources[:1], 0, verify=True)
        assert first[0]["status"] == "completed"
        before = snapshot(output)
        assert len(before) == 2
        assert invoke(sources[:1], 0, verify=True) == [dict(first[0], status="verified")]
        assert snapshot(output) == before
        if operation == "ocr" and len(sources) == 2:
            verified, review = invoke(sources, 1, verify=True)
            assert verified["status"] == "verified" and review == rows[1]
            assert not (output / ".astra-000002-ocr.receipt").exists()
            assert invoke(sources, 1, verify=True)[1]["status"] == "existing"
    assert snapshot(root / "input") == expected
    assert not list(root.rglob("*.dpapi")) and not list(root.rglob(".pdf-work-*"))
    print("Verified", operation, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--mixed", action="store_true", help="Require skipped scan warnings.")
    parser.add_argument("--resume", action="store_true", help="Check verified retries.")
    parser.add_argument("--compress", action="store_true", help="Check lossless compression.")
    parser.add_argument(
        "--translate", action="store_true", help="Also require the app-local offline pack."
    )
    args = parser.parse_args()
    if not __debug__ or os.name != "nt":
        parser.error("Requires Windows and enabled assertions.")
    exe = (args.bundle / "Batch.exe").resolve(strict=True)
    with tempfile.TemporaryDirectory(dir="build", prefix="frozen-batch-") as folder:
        root = Path(folder).resolve()
        inputs = root / "input"
        inputs.mkdir()
        sources = generate(inputs)
        scan = inputs / "scan.pdf"
        scan.write_bytes(scan_pdf(SAMPLES["eng"])[0])
        scans = [scan]
        if args.mixed:
            from benchmarks.mixed_scan_audit import generate as ledger

            scans.append(inputs / "mixed.pdf")
            ledger(scans[-1])
        if args.compress:
            from benchmarks.compact import generate as linked

            compact = linked(inputs)
        expected = snapshot(inputs)
        exercise(exe, root, "text", sources, expected, args.resume)
        exercise(exe, root, "ocr", scans, expected, args.resume)
        if args.compress:
            exercise(exe, root, "compress", [compact], expected, args.resume)
        if args.translate:
            exercise(exe, root, "translate", sources, expected, args.resume)


if __name__ == "__main__":
    main()
