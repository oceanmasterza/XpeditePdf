"""Opt-in B08 keyboard review of generated pages in a packaged Editor.

Use --fixtures-only to check the independent pypdf/PDFium oracle without a desktop.
"""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import Image
from pypdf import PdfReader

from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/review-ui"
SOURCE = "Inspection.pdf"
LABELS = ("Inspection 142", "", "Inspection 147", "", "Inspection 147")


def fixture():
    """Five independent pages. Only one digit distinguishes the two report designs."""
    with pdf.open() as doc:
        for number, label in enumerate(LABELS, 1):
            page = doc.new_page(width=420, height=300)
            if label:
                page.draw_rect((0, 0, 420, 88), color=None, fill=(0.03, 0.21, 0.31))
                page.insert_text((30, 57), label, fontname="hebo", fontsize=22, color=(1, 1, 1))
                for n, height in enumerate((85, 120, 60, 103)):
                    start = 30 + 92 * n
                    page.draw_rect(
                        (start, 250 - height, start + 64, 250),
                        color=None,
                        fill=(0.04, 0.42 + n / 12, 0.50),
                    )
            elif number == 4:
                png = BytesIO()
                Image.new("RGB", (420, 300), "white").save(png, format="PNG")
                page.insert_image(page.rect, stream=png.getvalue())
            # Page 2 has no Contents at all, unlike the white raster on page 4.
        return doc.tobytes(deflate=True, no_new_id=True)


def verify(original):
    """Prove the UI expectations without consulting the app's reviewer."""
    source = PdfReader(BytesIO(original), strict=True)
    require(len(source.pages) == 5, "Unexpected PDF length")
    require(len({p.indirect_reference.idnum for p in source.pages}) == 5, "Aliased pages")
    require("/Contents" not in source.pages[1], "Page 2 has content")
    (scan,) = source.pages[3]["/Resources"]["/XObject"].values()
    image = scan.get_object()
    require(
        image["/Subtype"] == "/Image"
        and (image["/Width"], image["/Height"]) == (420, 300)
        and image.get_data() == b"\xff" * (420 * 300 * 3),
        "Page 4 must be an all-white RGB scan",
    )
    commands = [source.pages[i].get_contents().get_data() for i in (0, 2, 4)]
    require(commands[0] != commands[1] == commands[2], "Expected only the last report to repeat")
    hashes = []
    with closing(pdfium.PdfDocument(original)) as doc:
        require(len(doc) == 5, "PDFium page count")
        for i, label in enumerate(LABELS):
            require(source.pages[i].extract_text().strip() == label, f"pypdf text on page {i + 1}")
            with closing(doc[i]) as page, closing(page.get_textpage()) as text:
                require(text.get_text_range().strip() == label, f"PDFium text on page {i + 1}")
                with closing(page.render(scale=2, draw_annots=True)) as bitmap:
                    rgb = bitmap.to_pil().convert("RGB")
                    require(rgb.size == (840, 600), "Unexpected page dimensions")
                    white = rgb.getextrema() == ((255, 255),) * 3
                    require(white == (not label), f"Unexpected blank on page {i + 1}")
                    hashes.append(hashlib.sha256(rgb.tobytes()).hexdigest())
    require(hashes[0] != hashes[2] == hashes[4], "PDFium repeat should match page 3 only")
    return hashes


def automate(app, source, report):
    profile = source.parent
    million = report.get("million", False)
    with editor(app, source, report, "review") as (proc, gui, _worker):
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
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
        ]
        if million:
            command.append("-Million")
        log = profile.parent / "automation.log"
        with log.open("xb") as stream:
            subprocess.run(
                command,
                cwd=profile,
                env=isolated_environment(profile),
                timeout=480 if million else 105,
                stdout=stream,
                stderr=subprocess.STDOUT,
                check=True,
            )
        marker = (
            b"Confirmed page review limit, navigation to 1000000 and clean exit"
            if million
            else b"Confirmed page review, keyboard navigation to 5 and 3, Close and clean exit"
        )
        require(marker in log.read_bytes(), "Incomplete UI check")
        require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")
        if million:
            require(b"Verified 1000000 rows and one omission" in log.read_bytes(), "Missing limit")
            report.update(checked=1_000_001, omitted=1, navigation=[1, 1_000_000])
        else:
            report.update(reviewed_pages=[2, 4, 5], navigation=[1, 5, 3, 3])


def run(bundle, folder, report):
    profile = folder / "profile"
    profile.mkdir()
    source = profile / SOURCE
    million = report.get("million", False)
    if million:
        from benchmarks.large import make_pdf
        from benchmarks.review_table import verify as verify_blank

        require(__debug__, "Enable assertions for independent page verification")
        make_pdf(source, 1_000_001, blank=True)
        verify_blank(source, 1_000_001)
        report.update(source_bytes=source.stat().st_size)
    else:
        original = fixture()
        with source.open("xb") as stream:
            stream.write(original)
        report.update(rgb_sha256=verify(original))
    stamp, sha = identity(source), digest(source)
    report.update(source_sha256=sha, source_identity=stamp)
    with lock_source(source):
        if bundle is not None:
            files = check_folder(bundle)
            report.update(
                editor_sha256=files["Editor.exe"],
                manifest_sha256=digest(bundle / "files.sha256.json"),
            )
            automate(bundle / "Editor.exe", source, report)
        require(identity(source) == stamp and digest(source) == sha, "Original changed")
    with source.open("r+b"):  # The application and its document worker must have released it.
        pass
    require(identity(source) == stamp and digest(source) == sha, "Source changed on close")
    journal = profile / "PDFToRuleThemAll/Recovery"
    require(not journal.exists() or not any(journal.iterdir()), "Unexpected recovery state")
    require(
        set(profile.rglob("*.pdf")) == {source}
        and not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*")),
        "Unexpected output from read-only page review",
    )
    report.update(original_after=digest(source))


def retire_fixture(folder, report):
    """Keep changed fixtures for diagnosis, including on an interrupted run."""
    if not report.get("million") or "source_sha256" not in report:
        return
    source = folder / "profile" / SOURCE
    require(source.resolve(strict=True) == source and folder.parent == BASE, "Redirected fixture")
    require(source.stat().st_nlink == 1, "Unexpected fixture link")
    require(digest(source) == report["source_sha256"], "Changed fixture")
    require(identity(source) == report["source_identity"], "Replaced fixture")
    source.unlink()
    report["fixture_removed"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument("--fixtures-only", action="store_true")
    parser.add_argument("--million", action="store_true", help="Review 1,000,001 synthetic pages")
    args = parser.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = {"fixtures_only": args.fixtures_only, "million": args.million}
    try:
        try:
            run(None if args.fixtures_only else args.bundle.resolve(strict=True), folder, report)
        finally:
            retire_fixture(folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    name = "fixtures.json" if args.fixtures_only else "verified.json"
    (folder / name).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified independent fixture." if args.fixtures_only else "Verified Editor page review.")


if __name__ == "__main__":
    main()
