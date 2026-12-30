"""B06 packaged Editor proof on a generated, offset, rotated page.

Use --fixtures-only for the independent pypdf and PDFium oracle without a desktop.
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

import pypdfium2 as pdfium
from PIL import ImageChops
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject
from reportlab.pdfgen.canvas import Canvas

from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/crop-page-ui"
SOURCE, COPY = "Survey.pdf", "Cropped.pdf"
INITIAL, TRIMMED = (20, 20, 420, 320), (40, 35, 400, 305)
TITLES = ("Harbour survey 213", "Control sheet 814")


def fixture():
    data = BytesIO()
    canvas = Canvas(data, pagesize=(440, 340), invariant=True)
    for i, title in enumerate(TITLES):
        canvas.bookmarkPage(str(i))
        if not i:
            # The first sheet is stored sideways. Draw in its upright 300 x 400 view.
            canvas.translate(420, 20)
            canvas.rotate(90)
        canvas.setFillColorRGB(0.04, 0.24, 0.32)
        canvas.rect(0, 302, 440, 100, stroke=0, fill=1)
        canvas.setFillColorRGB(1, 1, 1)
        canvas.setFont("Helvetica-Bold", 20)
        canvas.drawString(32, 324, title)
        canvas.setFillColorRGB(0.88, 0.36, 0.17)
        canvas.rect(0, 0, 9, 302, stroke=0, fill=1)
        for j, height in enumerate((48, 72, 132, 96)):
            canvas.setFillColorRGB(0.04, 0.42 + j / 12, 0.5)
            canvas.rect(34 + j * 56, 116, 44, height, stroke=0, fill=1)
        canvas.setFont("Helvetica", 11)
        canvas.drawString(34, 70, "View other sheet")
        canvas.linkRect("", str(1 - i), (34, 66, 132, 82), relative=1, thickness=0)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(34, 6, "EDGEKEEP")
        canvas.showPage()
    canvas.save()
    writer = PdfWriter(clone_from=BytesIO(data.getvalue()))
    writer.pages[0].rotate(90)
    writer.pages[0].cropbox = RectangleObject(INITIAL)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def render(document, i):
    with closing(document[i]) as page, closing(page.render(scale=2, draw_annots=True)) as raster:
        require(page.get_rotation() == (0 if i else 90), "PDFium rotation changed")
        return raster.to_pil().convert("RGB")


def verify(original, result):
    """Compare to a direct pixel slice of the original, never to an app render."""
    before, after = (PdfReader(BytesIO(data), strict=True) for data in (original, result))
    pages = []
    with closing(pdfium.PdfDocument(original)) as src, closing(pdfium.PdfDocument(result)) as copy:
        require(len(before.pages) == len(after.pages) == len(src) == len(copy) == 2, "Page count")
        for i, (a, b) in enumerate(zip(before.pages, after.pages, strict=True)):
            require(a.mediabox == b.mediabox == [0, 0, 440, 340], "MediaBox changed")
            require(a.rotation == b.rotation == (0 if i else 90), "Rotation changed")
            require(tuple(a.cropbox) == (tuple(a.mediabox) if i else INITIAL), "Source crop")
            require(tuple(b.cropbox) == (tuple(a.mediabox) if i else TRIMMED), "Saved crop")
            require(a.get_contents().get_data() == b.get_contents().get_data(), "Content changed")
            text = b.extract_text()
            require(
                text == a.extract_text() and TITLES[i] in text and "EDGEKEEP" in text, "Text lost"
            )
            (old,), (new,) = a["/Annots"], b["/Annots"]
            link = new.get_object()
            dest, mode = link["/Dest"]
            require(
                link["/Subtype"] == "/Link"
                and link["/Rect"] == old.get_object()["/Rect"]
                and dest == after.pages[1 - i].indirect_reference
                and mode == "/Fit",
                "Internal link changed",
            )
            full, actual = render(src, i), render(copy, i)
            require(full.size == ((880, 680) if i else (600, 800)), "Source pixel dimensions")
            expected = full if i else full.crop((30, 40, 570, 760))
            require(actual.size == expected.size, "Saved pixel dimensions")
            difference = ImageChops.difference(expected, actual).getbbox()
            require(difference is None, f"PDFium page {i + 1} changed inside {difference}")
            pages.append(
                dict(
                    crop=list(b.cropbox),
                    rotation=b.rotation,
                    pixels=actual.size,
                    rgb_sha256=hashlib.sha256(actual.tobytes()).hexdigest(),
                )
            )
    return pages


def automate(app, source, report):
    profile = source.parent
    with editor(app, source, report, "crop") as (proc, gui, _worker):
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
        ]
        log = profile.parent / "automation.log"
        with log.open("xb") as stream:
            subprocess.run(
                command,
                cwd=profile,
                env=isolated_environment(profile),
                timeout=95,
                stdout=stream,
                stderr=subprocess.STDOUT,
                check=True,
            )
        require(b"Confirmed crop" in log.read_bytes(), "Incomplete UI check")
        require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")


def run(bundle, folder, report):
    profile = folder / "profile"
    profile.mkdir()
    source, copy = profile / SOURCE, profile / COPY
    original = fixture()
    with source.open("xb") as stream:
        stream.write(original)
    stamp, sha = identity(source), digest(source)
    report.update(source_sha256=sha, source_identity=stamp)
    with lock_source(source):
        if bundle is None:
            reference = PdfWriter(clone_from=BytesIO(original))
            reference.pages[0].cropbox = RectangleObject(TRIMMED)
            with copy.open("xb") as stream:
                reference.write(stream)
        else:
            files = check_folder(bundle)
            report.update(
                editor_sha256=files["Editor.exe"],
                manifest_sha256=digest(bundle / "files.sha256.json"),
            )
            automate(bundle / "Editor.exe", source, report)
            require(not any((profile / "PDFToRuleThemAll/Recovery").iterdir()), "Recovery residue")
        require(identity(source) == stamp and digest(source) == sha, "Original changed")
    with source.open("r+b"):  # No worker should still own a read-sharing handle.
        pass
    require(
        source.read_bytes() == original and stamp == identity(source), "Source changed on close"
    )
    require(
        set(profile.glob("*.pdf")) == {source, copy}
        and copy.is_file()
        and not copy.is_symlink()
        and copy.stat().st_nlink == 1
        and not copy.samefile(source),
        "Expected one independent saved copy",
    )
    require(not any(profile.rglob("*.dpapi")) and not any(profile.glob(".pdf-work-*")), "Residue")
    report.update(
        pages=verify(original, copy.read_bytes()),
        original_after=digest(source),
        copy_sha256=digest(copy),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument("--fixtures-only", action="store_true")
    args = parser.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = {"fixtures_only": args.fixtures_only}
    try:
        run(None if args.fixtures_only else args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    name = "fixtures.json" if args.fixtures_only else "verified.json"
    (folder / name).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        "Verified independent crop fixture." if args.fixtures_only else "Verified Editor page crop."
    )


if __name__ == "__main__":
    main()
