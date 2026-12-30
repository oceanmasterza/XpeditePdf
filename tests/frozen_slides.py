"""Opt-in Windows UIA proof of packaged Reader presentation and return to page one."""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import closing
from io import BytesIO
from pathlib import Path

from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require

SOURCE = "Harbour slides.pdf"
PAGES = (
    (432, 576, "01   North pier", (6, 113, 105)),
    (576, 432, "02   Main channel", (159, 67, 28)),
    (432, 576, "03   South pier", (38, 79, 130)),
)


def fixture():
    """A small, deterministic deck with alternate orientation and distinct centre marks."""
    from reportlab.pdfgen.canvas import Canvas

    out = BytesIO()
    deck = Canvas(out, invariant=True)
    deck.setTitle("Harbour survey")
    for width, height, caption, rgb in PAGES:
        deck.setPageSize((width, height))
        deck.setFillColorRGB(*(v / 255 for v in rgb))
        deck.rect(28, height - 52, width - 56, 9, stroke=0, fill=1)
        deck.circle(width / 2, height / 2, 44, stroke=0, fill=1)
        deck.setFont("Helvetica-Bold", 24)
        deck.drawString(28, height - 101, caption)
        deck.showPage()
    deck.save()
    return out.getvalue()


def verify(data):
    """Independently verify the input deck. No screen pixels are collected."""
    import pypdfium2 as pdfium
    from pypdf import PdfReader

    with (
        closing(PdfReader(BytesIO(data), strict=True)) as pdf,
        closing(pdfium.PdfDocument(data)) as rendered,
    ):
        require(len(pdf.pages) == len(rendered) == 3, "Expected a three-page deck")
        for i, (w, h, caption, rgb) in enumerate(PAGES):
            page = pdf.pages[i]
            require(
                page.rotation == 0
                and (page.mediabox.width, page.mediabox.height) == (w, h)
                and page.extract_text().split() == caption.split(),
                f"Incorrect source slide {i + 1}",
            )
            with closing(rendered[i]) as sheet, closing(sheet.get_textpage()) as text:
                require(
                    sheet.get_size() == (w, h)
                    and sheet.get_rotation() == 0
                    and text.get_text_range().split() == caption.split(),
                    f"Incorrect rendered slide {i + 1}",
                )
                with closing(sheet.render(scale=1)) as raster:
                    centre = raster.to_pil().getpixel((w // 2, h // 2))
                    require(centre[:3] == rgb, f"Wrong centre mark on slide {i + 1}")


def automate(app, gui, profile, checksum):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    log = profile.parent / "slides.log"
    require(gui.is_running(), "The test Reader exited before the presentation")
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
            ],
            cwd=profile,
            env=isolated_environment(profile),
            stdout=stream,
            stderr=subprocess.STDOUT,
            timeout=140,
            check=True,
        )
    evidence = log.read_bytes().splitlines()
    require(
        [line for line in evidence if line.startswith(b"Rendered slide ")]
        == [f"Rendered slide {n} of 3".encode() for n in (1, 2, 1, 2)]
        and evidence.count(b"Confirmed page 1") == 2
        and b"Confirmed presentation and Reader exit" in evidence,
        "Incomplete presentation evidence",
    )
    return evidence.count(b"Revealed presentation controls")


def run(bundle, folder, report):
    from core.storage import identity, lock_source
    from tools.verify_bundle import check_folder

    files = check_folder(bundle)
    app = bundle / "Reader.exe"
    report.update(reader_sha256=files[app.name], files_verified=len(files), phase="fixture")
    profile = folder / "profile"
    profile.mkdir()
    source = profile / SOURCE
    raw = fixture()
    verify(raw)
    with source.open("xb") as stream:
        stream.write(raw)
    with lock_source(source):
        stamp, checksum = identity(source), digest(source)
        require(source.read_bytes() == raw, "Unexpected deck before launch")
        report.update(source_sha256=checksum, phase="present")
        with editor(app, source, report, "reader", profile=profile) as (process, gui, _):
            report["controls_revealed"] = automate(app, gui, profile, checksum)
            require(process.wait(timeout=10) == 0, "Abnormal Reader exit")
        report["phase"] = "verify source"
        require(
            identity(source) == stamp and digest(source) == checksum and source.read_bytes() == raw,
            "Presentation changed the source",
        )
    require(
        list(profile.rglob("*.pdf")) == [source]
        and not source.is_symlink()
        and source.stat().st_nlink == 1
        and not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*"))
        and not any((profile / "PDFToRuleThemAll/Recovery").glob("*")),
        "Unexpected output or recovery residue",
    )
    with source.open("r+b"):
        pass  # A surviving read-share lock would prevent this writable reopen.
    report.update(
        phase="verified",
        rendered_slides=[1, 2, 1, 2],
        reader_page_after=1,
        source_unchanged=True,
        display="Reader monitor",
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    cli.add_argument(
        "--fixtures-only", action="store_true", help="Verify the deck without opening Reader."
    )
    args = cli.parse_args()
    if args.fixtures_only:
        verify(fixture())
        print("Verified portrait, landscape and portrait fixture with pypdf and PDFium.")
        return
    base = ROOT / "build/slides-ui"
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
    print("Verified full-screen slide sequence 1, 2, 1, 2 and return to Reader page 1.")


if __name__ == "__main__":
    main()
