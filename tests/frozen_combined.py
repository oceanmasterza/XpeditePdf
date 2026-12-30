"""A03/A07 packaged Editor proof. Use only freshly generated, private inputs."""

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
from PIL import Image, ImageChops
from pypdf import PdfReader

from benchmarks.placements import HEIGHT, SLOTS, WIDTH, scan
from benchmarks.service_review import TITLES, reference, replacement
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/combined-check"
SOURCE, REPLACEMENT = "Service review.pdf", "Replacement.png"
TEXT, COMBINED = "After text.pdf", "After image.pdf"


def text_style(page):
    """Inspect actual PDF text operands, including tracked replacement glyphs."""
    fonts = page["/Resources"]["/Font"]
    face, size, spacing = None, 0, 0
    for args, op in page.get_contents().operations:
        if op == b"Tf":
            face, size = fonts[args[0]]["/BaseFont"], float(args[1])
        elif op == b"Tc":
            spacing = float(args[0])
        elif op in (b"Tj", b"TJ"):
            for part in args[0] if op == b"TJ" else args:
                if isinstance(part, str):
                    yield from ((char, face, size, spacing) for char in part)


def raster(doc, index):
    with closing(doc[index]) as sheet, closing(sheet.get_textpage()) as text:
        require(sheet.get_size() == (WIDTH, HEIGHT) and sheet.get_rotation() == 0, "Page shape")
        with closing(sheet.render(scale=2, draw_annots=True)) as bitmap:
            return text.get_text_range().split(), bitmap.to_pil().convert("RGB")


def verify(raw, *, edited, replaced, cropped=False):
    truth = reference(edited, replaced)
    document = PdfReader(BytesIO(raw), strict=True)
    model = PdfReader(BytesIO(truth), strict=True)
    require(len(document.pages) == 2, "Missing PDF page")
    require(
        [(o.title, document.get_destination_page_number(o)) for o in document.outline]
        == list(zip(TITLES, range(2), strict=True)),
        "Outline changed",
    )
    refs, images, pages = [], [], []
    with closing(pdfium.PdfDocument(raw)) as saved, closing(pdfium.PdfDocument(truth)) as expected:
        require(len(saved) == 2, "PDFium page count")
        for i, page in enumerate(document.pages):
            require(
                list(page.cropbox) == list(page.mediabox) == [0, 0, WIDTH, HEIGHT], "Sheet boxes"
            )
            (link,) = [o.get_object() for o in page["/Annots"]]
            dest, fit = link["/Dest"]
            require(
                link["/Subtype"] == "/Link"
                and link["/Rect"] == [48, 337, 194, 356]
                and fit == "/Fit"
                and dest.idnum == document.pages[1 - i].indirect_reference.idnum,
                "Internal link changed",
            )
            tokens = page.extract_text().split()
            require(tokens == model.pages[i].extract_text().split(), f"pypdf page {i + 1} text")
            require(list(text_style(page)) == list(text_style(model.pages[i])), "PDF text runs")
            require(tokens.count("October") == 2 - int(edited and i == 0), "Other October changed")
            require(tokens.count("August") == int(edited and i == 0), "August occurrences")
            objects = page["/Resources"]["/XObject"]
            calls = [args[0] for args, op in page.get_contents().operations if op == b"Do"]
            require(len(calls) == (2, 1)[i], "Image count")
            for key in calls:
                ref = objects.raw_get(key)
                obj = ref.get_object()
                new = replaced and not refs
                with Image.open(BytesIO(replacement() if new else scan(False))) as png:
                    require(
                        obj["/Subtype"] == "/Image"
                        and obj["/BitsPerComponent"] == 8
                        and not any(k in obj for k in ("/Mask", "/SMask", "/ImageMask"))
                        and (obj["/Width"], obj["/Height"]) == png.size
                        and obj.get_data() == png.tobytes(),
                        f"Image shape or decoded bytes changed at placement {len(refs) + 1}",
                    )
                    images.append(
                        dict(size=png.size, rgb_sha256=hashlib.sha256(png.tobytes()).hexdigest())
                    )
                refs.append(ref.idnum)
            actual_words, actual = raster(saved, i)
            expected_words, frame = raster(expected, i)
            require(actual_words == expected_words, f"PDFium page {i + 1} text")
            require(actual.size == (2 * WIDTH, 2 * HEIGHT), "Raster size")
            if cropped and i == 0:
                # SERVICE is on white paper. Its left quarter and top fifth
                # disappear, with no scaling or movement of the remaining pixels.
                _, left, top, right, bottom = SLOTS[0]
                area = tuple(2 * v for v in (left, top, right, bottom))
                keep = (
                    2 * left + (right - left) // 2,
                    2 * top + 2 * (bottom - top) // 5,
                    2 * right,
                    2 * bottom,
                )
                visible = frame.crop(keep)
                frame.paste((255, 255, 255), area)
                frame.paste(visible, keep)
            box = ImageChops.difference(actual, frame).getbbox()
            require(box is None, f"PDFium page {i + 1} differs inside {box}")
            pages.append(
                dict(rgb_sha256=hashlib.sha256(actual.tobytes()).hexdigest(), text=actual_words)
            )
    require(refs[1] == refs[2] and (refs[0] != refs[1]) == replaced, "Incorrect image sharing")
    return dict(sha256=hashlib.sha256(raw).hexdigest(), pages=pages, images=images, image_refs=refs)


def run(bundle, folder, report):
    report["phase"] = "package"
    files = check_folder(bundle)
    app = bundle / "Editor.exe"
    report.update(
        editor_sha256=files["Editor.exe"], manifest_sha256=digest(bundle / "files.sha256.json")
    )
    profile = folder / "profile"
    profile.mkdir()
    source, png = profile / SOURCE, profile / REPLACEMENT
    original, picture = reference(), replacement()
    source.write_bytes(original)
    png.write_bytes(picture)
    stamp = source.stat()
    report["source"] = verify(original, edited=False, replaced=False)
    report["phase"] = "automation"
    with editor(app, source, report, "combined") as (proc, gui, _worker):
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
        log = folder / "automation.log"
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
        require(b"Confirmed both edits" in log.read_bytes(), "Incomplete UI check")
        require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")
    report["phase"] = "reopen"
    require(
        os.path.samestat(stamp, source.stat())
        and source.stat().st_mtime_ns == stamp.st_mtime_ns
        and source.read_bytes() == original
        and png.read_bytes() == picture,
        "Source changed",
    )
    require(not any((profile / "PDFToRuleThemAll/Recovery").iterdir()), "Unexpected recovery files")
    require({p.name for p in profile.glob("*.pdf")} == {SOURCE, TEXT, COMBINED}, "Unexpected copy")
    for dest in (TEXT, COMBINED):
        copy = profile / dest
        require(not copy.is_symlink() and copy.stat().st_nlink == 1, "Dependent saved copy")
        report[dest] = verify(copy.read_bytes(), edited=True, replaced=dest == COMBINED)
    report.update(original_after=digest(source), phase="verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    args = parser.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = {}
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified tracked replacement, isolated image, two undos, two redos and both PDF copies.")


if __name__ == "__main__":
    main()
