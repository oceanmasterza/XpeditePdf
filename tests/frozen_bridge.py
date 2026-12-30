"""Opt-in packaged Reader or Editor review of generated bridge notes and a shifted edition."""

import argparse
import configparser
import csv
import hashlib
import json
import os
import subprocess
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pypdfium2 as pdfium
from pypdf import PdfReader

from benchmarks.review_samples import generate
from core import compare, compare_csv, mark_review
from core.engine import Session
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/bridge-ui"
NOTES = [
    [0, "Text", "Add the upstream view to the site record."],
    [2, "Text", "Match the west marker to photograph 04."],
    [2, "Text", "Check the east drainage outlet after the next rain."],
]
CSV = [
    [
        "Working page",
        "File on disk page",
        "Suggested alignment - Screen comparison (maximum edge 1536 px)",
    ],
    ["", "1", "Unpaired disk page"],
    ["1", "2", "No visible difference at checked resolution"],
    ["2", "3", "Appearance differs"],
    ["3", "4", "No visible difference at checked resolution"],
]


def oracle(source, revised, *, double_click=False):
    with closing(PdfReader(source, strict=True)) as reader:
        notes = []
        authors = []
        for index, page in enumerate(reader.pages):
            for ref in page.get("/Annots", []):
                mark = ref.get_object()
                if mark["/Subtype"] == "/Text":
                    authors.append(str(mark["/T"]))
                    notes.append([index, "Text", str(mark["/Contents"])])
                    if double_click and len(notes) == 3:
                        # The script targets the centre at (543, 653) from the upper left.
                        require(
                            tuple(page.cropbox) == (0, 0, 612, 792)
                            and page.rotation == 0
                            and tuple(mark["/Rect"]) == (535, 131, 551, 147)
                            and not mark.get("/F", 0) & (1 | 2 | 32),
                            "Unexpected location or visibility of the drainage note",
                        )
        require(notes == NOTES, "Unexpected bridge notes or order")
        require(authors == ["Site team", "Office team", "Site team"], "Wrong note authors")
    with closing(pdfium.PdfDocument(source)) as old, closing(pdfium.PdfDocument(revised)) as new:
        require(len(old) == 3 and len(new) == 4, "Wrong bridge sample page count")
        codes = "S"
        for index in range(3):
            with closing(old[index]) as left, closing(new[index + 1]) as right:
                require(left.get_size() == right.get_size() == (612, 792), "Wrong sheet size")
                if index == 1:
                    with closing(left.get_textpage()) as a, closing(right.get_textpage()) as b:
                        text = a.get_text_range()
                        require(
                            "12 May" in text
                            and text.replace("12 May", "19 May") == b.get_text_range(),
                            "Wrong midspan date",
                        )
                with closing(left.render(scale=2)) as a, closing(right.render(scale=2)) as b:
                    codes += "=" if bytes(a.buffer) == bytes(b.buffer) else "D"
    require(codes == "S=D=", "PDFium did not find just the cover and revised schedule")
    return codes


def check_engine(source, revised, codes, output):
    cancel = Event()
    with patch.dict(os.environ, LOCALAPPDATA=str(source.parent)), closing(Session(source)) as doc:
        before = doc.state()
        require(mark_review.document_marks(doc, cancel, None) == {"rows": NOTES}, "Wrong mark list")
        mark = mark_review.review(doc, 2, cancel)["marks"][1]
        require(mark["identifier"] is None and mark["comment"] == NOTES[-1][-1], "Wrong note")
        args = dict(path=str(revised), revision=doc.revision, align=True)
        report = compare.scan(doc, cancel, None, **args)
        require(report["align"] is True and report["codes"] == codes, "Unexpected alignment")
        result = compare_csv.save(
            doc,
            cancel,
            None,
            **args,
            stamp=report["stamp"],
            expected=hashlib.sha256(codes.encode("ascii")).hexdigest(),
            target=str(output),
        )
        require(result == {"rows": 4} and doc.state() == before, "Unexpected export state")


def automate(app, source, report):
    profile = source.parent
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if os.getenv("ASTRA_CHECK_DESKTOP"):
        from tests.private_desktop import verify_runner

        verify_runner()
        require(not report["align_pointer"], "Pointer movement disabled on private desktops")
    with editor(app, source, report, "bridge") as (proc, gui, _worker):
        if isolated := os.environ.get("ASTRA_CHECK_DESKTOP"):
            from tests.private_desktop import confirm_window

            confirm_window(isolated, gui)
        log = profile.parent / "automation.log"
        with log.open("xb") as stream:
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
                    "-SelectedSHA256",
                    report["selected_sha256"],
                    *(["-Editor"] if app.name == "Editor.exe" else []),
                    *(["-DoubleClick"] if report["double_click"] else []),
                    *(["-CommentsJson"] if report["comments_json"] else []),
                    *(["-AlignPointer"] if report["align_pointer"] else []),
                ],
                cwd=profile,
                env=isolated_environment(profile),
                check=True,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=110,
            )
        evidence = f"Confirmed bridge review in {app.stem}".encode("ascii")
        data = log.read_bytes()
        require(evidence in data, f"Incomplete {app.stem} UI evidence")
        if report["double_click"]:
            require(b"Confirmed double-click on drainage note" in data, "Missing note evidence")
        require(proc.wait(timeout=10) == 0, f"{app.stem} exited unexpectedly")


def installed_files(bundle, portable):
    """Accept only the two extra files from a matching unregistered test install."""
    from tools.local_kit import _inventory
    from tools.verify_bundle import MANIFEST

    files = check_folder(portable)
    expected = {**files, MANIFEST: digest(portable / MANIFEST)}
    marker = configparser.ConfigParser(interpolation=None)
    marker_name = ".pdfsuite.ini" if portable.name == "PDFSuite" else ".xpeditepdf.ini"
    marker.read(bundle / marker_name, encoding="ascii")
    build = marker["Build"]
    require(build["Registered"] == "0", "Expected an unregistered test install")
    require(build["Manifest"] == expected[MANIFEST], "Wrong installer checkpoint")
    actual = _inventory(bundle)
    actual.pop(marker_name)
    require(actual.pop("Uninstall.exe") == build["Uninstaller"].lower(), "Wrong uninstaller")
    require(actual == expected, "Installed files differ from portable reference")
    return files


def run(bundle, folder, report, *, use_editor=False, samples=None, reference=None):
    from tests.frozen_ocr import check_bridge_samples

    profile = folder / "profile"
    profile.mkdir()
    source, revised, scans = generate(profile)
    output = profile / "Bridge comparison.csv"
    require(not os.path.lexists(output), "Expected a fresh CSV path")
    inputs = {"source": source, "selected": revised, "scans": scans}
    if samples:
        check_bridge_samples(samples, inputs.values())
        report["samples_sha256"] = digest(samples)
    with ExitStack() as locks:
        for key, path in inputs.items():
            locks.enter_context(lock_source(path))
            report[key + "_identity"] = identity(path)
            report[key + "_sha256"] = digest(path)
        codes = report["pdfium"] = oracle(source, revised, double_click=report["double_click"])
        if bundle is None:
            check_engine(source, revised, codes, output)
        else:
            app = bundle / ("Editor.exe" if use_editor else "Reader.exe")
            report["application"] = app.stem
            files = installed_files(bundle, reference) if reference else check_folder(bundle)
            report["installed"] = bool(reference)
            report[app.stem.lower() + "_sha256"] = files[app.name]
            report["manifest_sha256"] = digest(bundle / "files.sha256.json")
            automate(app, source, report)

    for key, path in inputs.items():
        require(
            not path.is_symlink()
            and path.stat().st_nlink == 1
            and identity(path) == report[key + "_identity"]
            and digest(path) == report[key + "_sha256"],
            "Changed bridge sample",
        )
        with path.open("r+b"):  # The application and worker must have released all source locks.
            pass
    require(set(profile.rglob("*.pdf")) == {source, revised}, "Unexpected PDF output")
    require(
        set(profile.rglob("*.csv")) == {output}
        and not output.is_symlink()
        and output.stat().st_nlink == 1
        and 0 < output.stat().st_size < 1024,
        "Unexpected CSV output",
    )
    with output.open(encoding="ascii", newline="") as stream:
        require(list(csv.reader(stream, strict=True)) == CSV, "Incorrect comparison CSV")
    report.update(rows=4, csv_sha256=digest(output))
    if report["comments_json"]:
        path = profile / "Filtered marks.json"
        require(
            not path.is_symlink() and path.stat().st_nlink == 1 and 0 < path.stat().st_size < 512,
            "Unexpected comments export",
        )
        expected = {"marks": [{"page": 3, "type": "Text", "comment": NOTES[-1][2]}]}
        require(json.loads(path.read_bytes()) == expected, "Unexpected filtered comment content")
        report["comments_sha256"] = digest(path)
    require(
        not any((profile / "PDFToRuleThemAll/Recovery").glob("*"))
        and not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*")),
        "Recovery or staging residue",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed-reference", type=Path, help="Matching portable directory")
    parser.add_argument(
        "--align-pointer",
        action="store_true",
        help="Briefly move the pointer to the tested note on an idle desktop",
    )
    parser.add_argument(
        "--comments-json", action="store_true", help="Verify filtered comment export"
    )
    parser.add_argument("--samples", type=Path, help="Verify all three inputs against a sample ZIP")
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument(
        "--double-click", action="store_true", help="Reopen the drainage note from its page icon"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--editor", action="store_true", help="Launch Editor instead of Reader")
    mode.add_argument(
        "--fixtures-only",
        action="store_true",
        help="Check samples and engine without starting either application",
    )
    args = parser.parse_args()
    if args.align_pointer and not args.double_click:
        parser.error("--align-pointer requires --double-click")
    if (args.double_click or args.comments_json) and args.fixtures_only:
        parser.error("Note activation and comment export require a packaged application")
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = dict(
        fixtures_only=args.fixtures_only,
        double_click=args.double_click,
        comments_json=args.comments_json,
    )
    report["align_pointer"] = args.align_pointer
    try:
        bundle = None if args.fixtures_only else args.bundle.resolve(strict=True)
        run(
            bundle,
            folder,
            report,
            use_editor=args.editor,
            samples=args.samples,
            reference=args.installed_reference,
        )
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    name = "fixtures.json" if args.fixtures_only else "verified.json"
    (folder / name).write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.fixtures_only:
        print("Verified bridge fixtures.")
    else:
        print(f"Verified {report['application']} bridge review.")


if __name__ == "__main__":
    main()
