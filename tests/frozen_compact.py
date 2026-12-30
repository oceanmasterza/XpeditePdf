"""Opt-in packaged Editor compression check. --fixtures-only runs no GUI."""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

from benchmarks.compact import compare, generate
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/b11-mkt"


def headless(source, copy):
    from core.compact import save
    from core.engine import Session

    with patch.dict(os.environ, LOCALAPPDATA=str(source.parent)), closing(Session(source)) as doc:
        state = doc.state()
        report = save(doc, Event(), lambda *_: None, revision=0, path=copy)
        require(doc.state() == state and not doc.past, "Working document changed")
        require(report["original"] == source.stat().st_size, "Wrong original size")
        require(report["written"] and report["written"] == copy.stat().st_size, "Wrong output size")


def automate(app, source, report):
    profile = source.parent
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with editor(app, source, report, "editor") as (proc, gui, _worker):
        log = profile.parent / "automation.log"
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
                    "-SourceSHA256",
                    report["source_sha256"],
                ],
                cwd=profile,
                env=isolated_environment(profile),
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=110,
                check=True,
            )
        require(b"Confirmed compressed copy" in log.read_bytes(), "Incomplete UI evidence")
        require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")


def run(bundle, folder, report):
    profile = folder / "profile"
    profile.mkdir()
    source, copy = generate(profile), profile / "Smaller.pdf"
    with lock_source(source):
        original, stamp = source.read_bytes(), identity(source)
        report.update(source_sha256=digest(source), source_identity=stamp, original=len(original))
        if bundle is None:
            headless(source, copy)
        else:
            files = check_folder(bundle)
            report.update(editor_sha256=files["Editor.exe"], files_verified=len(files))
            automate(bundle / "Editor.exe", source, report)
        require(
            set(profile.rglob("*.pdf")) == {source, copy}
            and copy.is_file()
            and not copy.is_symlink()
            and copy.stat().st_nlink == 1
            and not source.samefile(copy),
            "Expected exactly one new independent PDF",
        )
        recovery = profile / "PDFToRuleThemAll/Recovery"
        require(
            not any(profile.rglob("*.dpapi"))
            and not any(profile.rglob(".pdf-work-*"))
            and not (recovery.exists() and any(recovery.iterdir())),
            "Recovery or staging residue",
        )
        with lock_source(copy):
            size = copy.stat().st_size
            require(0 < size < len(original), "Expected a smaller copy")
            compare(source, copy)
            report.update(written=size, copy_sha256=digest(copy), independent_reopen=True)
    for path in (source, copy):
        with path.open("r+b"):
            pass
    require(identity(source) == stamp and source.read_bytes() == original, "Original changed")
    report.update(original_after=digest(source))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    cli.add_argument("--fixtures-only", action="store_true")
    args = cli.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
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
        "Verified compressed fixture." if args.fixtures_only else "Verified packaged compression."
    )


if __name__ == "__main__":
    main()
