"""Reflow three selected lines using the packaged Editor in a private Windows profile."""

import argparse
import json
import tempfile
from pathlib import Path

from benchmarks.reflow import sheet
from core.storage import identity, lock_source
from tests.frozen_management import automate
from tests.frozen_recovery import ROOT, digest, editor, require
from tests.test_reflow_reference import compare
from tools.verify_bundle import check_folder


def run(bundle, folder, report):
    require(__debug__, "Independent assertions must be enabled")
    files = check_folder(bundle)
    report.update(editor_sha256=files["Editor.exe"], files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    source = profile / "Packet.pdf"
    output = profile / "Combined.pdf"
    source.write_bytes(sheet())
    with lock_source(source):
        before = identity(source), digest(source)
        report["input"] = before[1]
        app = bundle / "Editor.exe"
        with editor(app, source, report, "reflow", profile=profile) as (proc, gui, _):
            automate("reflow", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")
        require(before == (identity(source), digest(source)), "Source changed")
    require(set(profile.rglob("*.pdf")) == {source, output}, "Unexpected output")
    require(
        not list(profile.rglob("*.dpapi")) and not list(profile.rglob(".pdf-work-*")), "Residue"
    )
    compare(sheet(revised=True), output.read_bytes())
    report.update(output_sha256=digest(output), phase="verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    args = parser.parse_args()
    folder = Path(tempfile.mkdtemp(dir=ROOT / "build", prefix="reflow-ui-"))
    print(folder, flush=True)
    report = {}
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print("Verified paragraph preview, overflow refusal, undo, redo and Save Copy.")


if __name__ == "__main__":
    main()
