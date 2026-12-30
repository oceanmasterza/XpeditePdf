"""Opt-in packaged Reader comparison of two generated editions of a field report."""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pypdfium2 as pdfium

from core.engine import Session
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tests.test_compare import field_notes, scan, show
from tools.verify_bundle import check_folder

BASE = ROOT / "build/compare-ui"


def oracle(original, revised):
    """Classify the two editions independently of the production renderer."""
    codes = []
    with closing(pdfium.PdfDocument(original)) as a, closing(pdfium.PdfDocument(revised)) as b:
        require(len(a) == len(b) == 10, "Expected two ten-page reports")
        for i in range(10):
            with closing(a[i]) as left, closing(b[i]) as right:
                if i == 1:
                    for page, word in ((left, "Open"), (right, "Closed")):
                        with closing(page.get_textpage()) as text:
                            require(word in text.get_text_range(), "Wrong page 2 status")
                if (left.get_rotation(), left.get_size()) != (
                    right.get_rotation(),
                    right.get_size(),
                ):
                    codes.append("G")
                    continue
                with closing(left.render(scale=2)) as old, closing(right.render(scale=2)) as new:
                    codes.append("=" if bytes(old.buffer) == bytes(new.buffer) else "D")
    require("".join(codes) == "=DDDD=DDGG", "Unexpected PDFium differences")
    return "".join(codes)


def automate(app, source, report):
    profile = source.parent
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with editor(app, source, report, "compare") as (proc, gui, _worker):
        command = [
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
            "-SelectedSHA256",
            report["selected_sha256"],
        ]
        log = profile.parent / "automation.log"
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
        require(b"Confirmed comparison" in log.read_bytes(), "Incomplete UI evidence")
        require(proc.wait(timeout=10) == 0, "Unexpected Reader exit")


def run(bundle, folder, report):
    require(__debug__, "This test requires Python assertions")
    profile = folder / "profile"
    profile.mkdir()
    source, selected = profile / "Survey.pdf", profile / "Revised.pdf"
    inputs = {source: field_notes(source), selected: field_notes(selected, revised=True)}
    with lock_source(source), lock_source(selected):
        for name, path in (("source", source), ("selected", selected)):
            report[name + "_sha256"] = digest(path)
            report[name + "_identity"] = identity(path)
        codes = report["pdfium"] = oracle(inputs[source], inputs[selected])
        if bundle is None:
            with patch.dict(os.environ, LOCALAPPDATA=str(profile)), closing(Session(source)) as doc:
                before = doc.state()
                result = scan(doc, selected)
                require(result["codes"] == codes, "Engine and PDFium disagree")
                meta, _ = show(doc, selected, result, 1)
                require(meta["boxes"], "Missing page 2 outlines")
                require(doc.state() == before and not doc.doc.is_dirty, "Changed working document")
        else:
            files = check_folder(bundle)
            report.update(
                reader_sha256=files["Reader.exe"],
                manifest_sha256=digest(bundle / "files.sha256.json"),
            )
            automate(bundle / "Reader.exe", source, report)
        for path, data in inputs.items():
            require(path.read_bytes() == data, "Changed a locked input")

    require(set(profile.rglob("*.pdf")) == set(inputs), "Unexpected output")
    for name, path in (("source", source), ("selected", selected)):
        require(
            not path.is_symlink()
            and path.stat().st_nlink == 1
            and identity(path) == report[name + "_identity"],
            "Lost original file identity",
        )
        with path.open("r+b") as stream:  # Reader and worker must have released both locks.
            require(stream.read() == inputs[path], "Input changed on exit")
        report[name + "_after"] = digest(path)
        require(report[name + "_after"] == report[name + "_sha256"], "Changed input digest")
    journal = profile / "PDFToRuleThemAll/Recovery"
    require(
        not any(journal.glob("*"))
        and not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*")),
        "Recovery or staging residue",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument(
        "--fixtures-only", action="store_true", help="Run headless engine and PDFium checks only"
    )
    args = parser.parse_args()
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
    print("Verified comparison fixtures." if args.fixtures_only else "Verified Reader comparison.")


if __name__ == "__main__":
    main()
