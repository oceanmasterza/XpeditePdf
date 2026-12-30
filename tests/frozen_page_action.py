"""Shared harness for an isolated Editor page command on generated input."""

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from tests.frozen_recovery import ROOT, editor, isolated_environment, require


def automate(app, source, report, module, stage, *, log_name="automation.log"):
    profile = source.parent
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with editor(app, source, report, stage) as (proc, gui, _worker):
        command = [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            Path(module).with_suffix(".ps1"),
            "-TestProcessId",
            str(gui.pid),
            "-StartMillis",
            str(round(gui.create_time() * 1000)),
            "-Executable",
            app,
            "-SourceSHA256",
            report["source_sha256"],
        ]
        log = profile.parent / log_name
        with log.open("xb") as output:
            subprocess.run(
                command,
                cwd=profile,
                env=isolated_environment(profile),
                check=True,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=95,
            )
        require(f"Confirmed {stage}".encode("ascii") in log.read_bytes(), "Incomplete UI evidence")
        require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")


def exercise(description, base, run, title):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument(
        "--fixtures-only", action="store_true", help="Run headless engine and oracle only"
    )
    args = parser.parse_args()
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(folder, flush=True)
    report = dict(fixtures_only=args.fixtures_only)
    try:
        run(None if args.fixtures_only else args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    name = "fixtures.json" if args.fixtures_only else "verified.json"
    (folder / name).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"Verified {title} fixture." if args.fixtures_only else f"Verified packaged Editor {title}."
    )
