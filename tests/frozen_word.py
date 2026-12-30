"""Exercise editable Word export or an explicit refusal in the packaged Windows Editor."""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

import pymupdf as pdf
import pypdfium2 as pdfium

from core.storage import identity, lock_source
from tests.frozen_management import automate
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tests.test_docx_reference import (
    check_paragraphs,
    check_parts,
    check_photo,
    check_table,
    source,
)
from tools.verify_bundle import check_folder


def hidden_fixture(profile, *, spot=False):
    """PDFium sees eight stored digits but only the first four affect the pixels."""

    def draw(digits):
        if spot:
            from tests.test_ink import _ticket

            return _ticket(len(digits) == 8)
        with pdf.open() as doc:
            page = doc.new_page(width=390, height=180)
            page.insert_text((20, 31), "Approved report")
            cut = 44 + pdf.get_text_length("1234", fontsize=24)
            page.draw_rect((cut, 47, 250, 87), color=None, fill=(0, 0, 0))
            page.insert_text((44, 78), digits, fontsize=24)
            return doc.tobytes()

    def verify(raw, digits):
        pixels = {}
        with closing(pdfium.PdfDocument(raw)) as doc, closing(doc[0]) as page:
            require(len(doc) == 1, "Expected one generated page")
            with closing(page.get_textpage()) as text:
                require(
                    text.get_text_range().split()
                    == (
                        ["Ticket", "Quantity", digits, "42"]
                        if spot
                        else ["Approved", "report", digits]
                    ),
                    "Unexpected PDFium source text",
                )
            for scale in (1, 2, 4):
                with closing(page.render(scale=scale)) as frame:
                    pixels[str(scale * 72)] = hashlib.sha256(frame.to_pil().tobytes()).hexdigest()
        return pixels

    original = profile / "Packet.pdf"
    with original.open("xb") as stream:
        stream.write(draw("12345678"))
    pixels = verify(original.read_bytes(), "12345678")
    require(pixels == verify(draw("1234"), "1234"), "Expected four invisible digits")
    return original, pixels


def refuse_hidden(app, gui, profile, checksum, *, spot=False):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    log = profile.parent / "reject-hidden.log"
    require(gui.is_running(), "The test Editor stopped")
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
                checksum,
                *(["-Spot"] if spot else []),
            ],
            cwd=profile,
            env=isolated_environment(profile),
            check=True,
            stdout=stream,
            stderr=subprocess.STDOUT,
            timeout=100,
        )
    require(b"Confirmed hidden-digit refusal" in log.read_bytes(), "Missing refusal evidence")


def check_no_output(profile):
    for pattern in ("*.docx", ".pdf-work-*", "*.dpapi"):
        require(not any(profile.rglob(pattern)), f"Unexpected output or residue {pattern}")
    journal = profile / "PDFToRuleThemAll" / "Recovery"
    require(not journal.exists() or not any(journal.iterdir()), "Recovery folder not empty")


def run_rejection(bundle, folder, report, *, spot=False):
    files = check_folder(bundle)
    app = bundle / "Editor.exe"
    report.update(editor_sha256=files["Editor.exe"], files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    original, pixels = hidden_fixture(profile, spot=spot)
    report["fixture"] = "spot" if spot else "contrast"
    with lock_source(original):
        before = identity(original), digest(original)
        report.update(input=before[1], pdfium_reference_matches_sha256_by_dpi=pixels)
        with editor(app, original, report, "rejection", profile=profile) as (proc, gui, _):
            refuse_hidden(app, gui, profile, before[1], spot=spot)
            require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")
        require(before == (identity(original), digest(original)), "Source changed")
    check_no_output(profile)
    report.update(phase="verified", refused=True, source_unchanged=True, no_output_or_journal=True)


def run(bundle, folder, report):
    require(__debug__, "Independent XML assertions must be enabled")
    files = check_folder(bundle)
    report.update(editor_sha256=files["Editor.exe"], files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    base = folder / "Report.pdf"
    source(base)
    original = profile / "Packet.pdf"
    with pdf.open(base) as doc:
        doc.new_page().insert_text((30, 50), "EXCLUDED-WORD-5283")
        doc.save(original)
    with lock_source(original):
        before = identity(original), digest(original)
        report["input"] = before[1]
        app = bundle / "Editor.exe"
        with editor(app, original, report, "word", profile=profile) as (proc, gui, _):
            automate("word", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")
        require(before == (identity(original), digest(original)), "Source changed")
    output = profile / "Harbour.docx"
    require(list(profile.rglob("*.docx")) == [output], "Unexpected output")
    require(
        not list(profile.rglob("*.dpapi")) and not list(profile.rglob(".pdf-work-*")), "Residue"
    )
    parts, body = check_parts(output)
    require(not any(b"EXCLUDED-WORD" in data for data in parts.values()), "Excluded text")
    check_paragraphs(parts, body)
    check_table(body)
    check_photo(parts, body)
    report.update(output_sha256=digest(output), phase="verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    refusal = parser.add_mutually_exclusive_group()
    refusal.add_argument("--reject-spot", action="store_true", help="Nonmarking spot ink")
    refusal.add_argument(
        "--reject-hidden", action="store_true", help="Check refusal of hidden digits instead"
    )
    args = parser.parse_args()
    reject = args.reject_hidden or args.reject_spot
    prefix = "word-hidden-ui-" if reject else "word-ui-"
    folder = Path(tempfile.mkdtemp(dir=ROOT / "build", prefix=prefix))
    print(folder, flush=True)
    report = {}
    try:
        bundle = args.bundle.resolve(strict=True)
        if reject:
            run_rejection(bundle, folder, report, spot=args.reject_spot)
        else:
            run(bundle, folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    if reject:
        print("Verified hidden-digit refusal, unchanged source and no output or journal.")
    else:
        print("Verified editable body, headings, lists, grid, picture and excluded sheet.")


if __name__ == "__main__":
    main()
