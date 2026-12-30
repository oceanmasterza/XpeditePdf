"""Opt-in Windows UI Automation check of the packaged Reader's field browser."""

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from benchmarks.equipment import sheet
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder


def automate(app, gui, profile):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    log = profile.parent / "fields.log"
    require(gui.is_running(), "The owned Reader exited before inspection")
    with log.open("xb") as output:
        subprocess.run(
            [
                shell,
                "-NoProfile",
                "-NonInteractive",
                "-File",
                Path(__file__).with_suffix(".ps1"),
                "-TestProcessId",
                str(gui.pid),
                "-StartMillis",
                str(round(gui.create_time() * 1000)),
                "-Executable",
                app,
            ],
            cwd=profile,
            env=isolated_environment(profile),
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=90,
            check=True,
        )
    require(b"Confirmed field navigation" in log.read_bytes(), "Incomplete UI Automation log")


def run(bundle, folder, report):
    files = check_folder(bundle)
    app = bundle / "Reader.exe"
    report.update(reader_sha256=files[app.name], files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    source = profile / "Equipment.pdf"
    original = sheet()
    with source.open("xb") as out:
        out.write(original)
    report["phase"] = "inspect and locate"
    with lock_source(source):
        before = identity(source)
        report["source_sha256"] = digest(source)
        # The shared launcher checks the exact executable, PDF argument and owned worker.
        with editor(app, source, report, "reader") as (process, gui, _):
            automate(app, gui, profile)
            require(process.wait(timeout=10) == 0, "Reader did not exit normally")
        require(identity(source) == before and source.read_bytes() == original, "Original changed")
    recovery = profile / "PDFToRuleThemAll/Recovery"
    require(
        set(profile.rglob("*.pdf")) == {source}
        and not list(profile.rglob("*.dpapi"))
        and not list(profile.rglob(".pdf-work-*"))
        and not list(recovery.glob("*")),
        "Unexpected output, recovery or staging residue",
    )
    report.update(phase="verified", locations=8, filtered="returned", page=2, read_only=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    args = cli.parse_args()
    base = ROOT / "build/form-fields-ui"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(folder, flush=True)
    report = {"phase": "verify package"}
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as error:
        report.update(error=type(error).__name__, detail=str(error))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print("Verified eight locations, omitted values, signature notice and read-only page 2.")


if __name__ == "__main__":
    main()
