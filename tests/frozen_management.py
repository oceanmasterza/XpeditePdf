"""Packaged Editor page management and conversion proof using generated PDFs only."""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path

import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageStat
from pypdf import PdfReader

from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/management-qa"
TITLES = [
    "Aster 101",
    "Café 202",
    "Fern 303",
    "Orchid 404",
    "Willow 505",
]
PARTS = {"Pages-001-002.pdf": (0, 2), "Pages-003-004.pdf": (2, 4), "Pages-005.pdf": (4, 5)}


def generate(folder):
    """Different sizes, orientations, crop offsets, artwork and one markup per PDF."""
    packet = folder / "Packet.pdf"
    appendix = folder / "Appendix.pdf"
    for path, indices in ((packet, range(3)), (appendix, range(3, 5))):
        with pdf.open() as doc:
            for i in indices:
                width, height = 380 + 18 * i, 460 + 12 * i
                page = doc.new_page(width=width, height=height)
                page.insert_text((48, 72), TITLES[i], fontsize=22, fontname="hebo")
                page.draw_rect(
                    (46, 100, width - 55, 220), fill=((i + 1) / 6, 0.35, 0.55), color=None
                )
                page.draw_rect(
                    (75 + 12 * i, 237, 119 + 12 * i, height - 80), fill=(0.8, 0.3, 0.1), color=None
                )
                if i in (1, 4):
                    page.add_highlight_annot(page.search_for(TITLES[i][-3:]))
                page.set_cropbox((9, 14, width - 13, height - 12))
                page.set_bleedbox((16, 22, width - 20, height - 18))
                page.set_trimbox((21, 27, width - 26, height - 24))
                page.set_artbox((25, 30, width - 30, height - 28))
                page.set_rotation((0, 180, 270, 90, 0)[i])
            doc.save(path)
    return packet, appendix


def generate_hidden(folder):
    path = folder / "Hidden.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=340, height=420)
        layer = doc.add_ocg("Default off", on=False)
        page.draw_rect((60, 60, 275, 180), fill=(1, 0, 0), oc=layer)
        page.insert_text((90, 125), "HIDDEN", oc=layer)
        doc.save(path)
    with closing(pdfium.PdfDocument(path)) as doc, closing(doc[0]) as sheet:
        with closing(sheet.render()) as image:
            require(
                image.to_pil().convert("RGB").getpixel((100, 100)) == (255, 255, 255),
                "Layer visible before append",
            )
    with path.open("rb") as stream:
        root = PdfReader(stream, strict=True).root_object
        layers = root["/OCProperties"]
        require(layers["/D"]["/OFF"] == layers["/OCGs"], "Expected a default-off layer")
    return path


def snapshot(path, titles):
    """Use independent readers on both inputs and every published PDF."""
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1,
        f"Expected a standalone file for {path.name}",
    )
    result = []
    with path.open("rb") as stream, closing(pdfium.PdfDocument(path)) as doc:
        strict = PdfReader(stream, strict=True)
        require(len(strict.pages) == len(doc) == len(titles), f"Wrong page count in {path.name}")
        for i, (page, title) in enumerate(zip(strict.pages, titles, strict=True)):
            require(page.extract_text().strip() == title, f"{path.name} pypdf page {i + 1}")
            boxes = [
                tuple(float(v) for v in getattr(page, key))
                for key in ("mediabox", "cropbox", "bleedbox", "trimbox", "artbox")
            ]
            marks = []
            for entry in page.get("/Annots", []):
                annot = entry.get_object()
                require(
                    annot.raw_get("/P") == page.indirect_reference, f"{path.name} annotation parent"
                )
                marks.append(
                    (str(annot["/Subtype"]), tuple(annot["/Rect"]), tuple(annot["/QuadPoints"]))
                )
            require(len(marks) == int(title in (TITLES[1], TITLES[4])), f"{path.name} markup count")
            with closing(doc[i]) as sheet, closing(sheet.get_textpage()) as text:
                require(text.get_text_range().strip() == title, f"{path.name} PDFium page {i + 1}")
                hashes = []
                for show in (False, True):
                    with closing(sheet.render(scale=2, draw_annots=show)) as raster:
                        hashes.append(hashlib.sha256(raster.buffer).hexdigest())
                require(
                    (hashes[0] != hashes[1]) == bool(marks), f"{path.name} annotation appearance"
                )
                result.append(
                    dict(
                        title=title,
                        boxes=boxes,
                        rotation=page.rotation,
                        marks=marks,
                        pixels=hashes,
                        size=sheet.get_size(),
                    )
                )
    return result


def verify_parts(folder, initial):
    parts = folder / "Packet - split"
    require(parts.is_dir() and not parts.is_junction() and not parts.is_symlink(), "Bad split path")
    require(sorted(item.name for item in parts.iterdir()) == list(PARTS), "Wrong split inventory")
    for name, (first, last) in PARTS.items():
        require(
            snapshot(parts / name, TITLES[first:last]) == initial[first:last],
            f"Incorrect page coverage or appearance in {name}",
        )
    require(
        snapshot(folder / "Middle.pdf", TITLES[1:4]) == initial[1:4], "Incorrect extraction 2-4"
    )
    return {name: (identity(parts / name), digest(parts / name)) for name in PARTS}


def verify_conversions(folder, webp):
    expected = TITLES[1:4]
    lines = (folder / "Range.txt").read_bytes().decode("utf-8").split("\f")
    require([v.rstrip("\n") for v in lines] == expected, "TXT values or page boundaries")
    rows = json.loads((folder / "Range.json").read_text(encoding="utf-8"))
    require(len(rows) == 3, "JSON record count")
    for index, (row, title) in enumerate(zip(rows, expected, strict=True), 2):
        require(
            set(row) == {"page", "text"}
            and row["page"] == index
            and row["text"].rstrip("\n") == title,
            "JSON original page number or text mismatch",
        )
    return verify_images(folder, webp)


def verify_images(folder, webp):
    with closing(pdfium.PdfDocument(folder / "Appendix.pdf")) as doc, closing(doc[0]) as sheet:
        with closing(sheet.render(scale=2)) as reference:
            rgb = reference.to_pil().convert("RGB")
    errors = {}
    lossless = None
    for fmt in ("png", "jpeg", "webp") if webp else ("png", "jpeg"):
        with Image.open(folder / ("Orchid." + fmt)) as img:
            require(
                img.format == fmt.upper()
                and img.size == rgb.size
                and img.mode == "RGB"
                and getattr(img, "n_frames", 1) == 1,
                f"Invalid {fmt} frame",
            )
            if fmt == "png":
                lossless = img.tobytes()
            elif fmt == "webp":
                require(img.tobytes() == lossless, "WebP colour samples differ from PNG")
            delta = ImageStat.Stat(ImageChops.difference(img, rgb))
            errors[fmt] = [max(delta.mean), max(delta.rms)]
            require(max(delta.mean) < 1.8 and max(delta.rms) < 13, f"{fmt} differs from PDFium")
            # Interior colour and asymmetry also distinguish every sheet.
            for x, y in ((0.7, 0.5), (0.36, 0.26), (0.1, 0.1)):
                pt = int(rgb.width * x), int(rgb.height * y)
                diff = max(
                    abs(a - b) for a, b in zip(img.getpixel(pt), rgb.getpixel(pt), strict=True)
                )
                require(diff <= (6 if fmt == "jpeg" else 2), f"Incorrect {fmt} marker")
    return errors


def automate(phase, app, gui, profile):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    cmd = [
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
        "-Phase",
        phase,
    ]
    log = profile.parent / f"{phase}.log"
    require(gui.is_running(), "The test process stopped")
    with log.open("xb") as output:
        subprocess.run(
            cmd,
            cwd=profile,
            env=isolated_environment(profile),
            check=True,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=240 if phase == "dense" else 110,
        )
    require(f"Confirmed {phase}".encode() in log.read_bytes(), "Incomplete automation log")


def run(bundle, folder, report, reject_layers=False):
    files = check_folder(bundle)
    app = bundle / "Editor.exe"
    report.update(editor_sha256=files["Editor.exe"], files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    first, second = generate(profile)
    inputs = [first, second]
    if reject_layers:
        inputs.append(generate_hidden(profile))

    def fingerprints():
        return {p.name: (identity(p), digest(p)) for p in inputs}

    with ExitStack() as stack:
        for path in inputs:
            stack.enter_context(lock_source(path))
        report["inputs"] = before = fingerprints()
        initial = snapshot(first, TITLES[:3]) + snapshot(second, TITLES[3:])
        if reject_layers:
            report["phase"] = "layers"
            with editor(app, first, report, "layers") as (proc, gui, worker):
                automate("layers", app, gui, profile)
                require(proc.wait(timeout=10) == 0, "Layer test Editor exit")
            require(before == fingerprints(), "Rejected merge changed inputs")
            require(not list(profile.rglob("*.dpapi")), "Refused append created a journal")
        report["phase"] = "launch"
        with editor(app, first, report, "editor") as (proc, gui, worker):
            report["phase"] = "manage"
            automate("manage", app, gui, profile)
            parts = report["parts"] = verify_parts(profile, initial)
            (journal,) = profile.rglob("*.dpapi")
            checkpoint = digest(journal)
            report["phase"] = "convert"
            automate("convert", app, gui, profile)
            require(parts == verify_parts(profile, initial), "Export replaced a part")
            require(
                digest(journal) == checkpoint and worker.is_running(), "Export altered edit history"
            )
            report["rgb_mean_rms"] = verify_conversions(
                profile, (bundle / "notices/WEBP.md").is_file()
            )
            report["phase"] = "save"
            automate("save", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Editor exit")
        report["phase"] = "collision"
        with editor(app, first, report, "collision") as (proc, gui, worker):
            automate("collision", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Collision Editor exit")
        require(before == fingerprints(), "Input identity or bytes changed")
    report["phase"] = "verify"
    require(snapshot(profile / "Combined.pdf", TITLES) == initial, "Combined PDF differs")
    require(verify_parts(profile, initial) == parts, "Parts changed")
    require(
        not list(profile.rglob("*.dpapi"))
        and not list(profile.rglob(".pdf-work-*"))
        and not list((profile / "PDFToRuleThemAll/Recovery").iterdir()),
        "Staging or journal residue",
    )
    report.update(
        phase="verified",
        outputs={p.name: digest(p) for p in profile.iterdir() if p.is_file() and p not in inputs},
        pages=initial,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument(
        "--reject-layers",
        action="store_true",
        help="Require refusal of an input with a hidden layer before the successful merge.",
    )
    args = parser.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = {"phase": "verify package"}
    try:
        run(args.bundle.resolve(strict=True), folder, report, args.reject_layers)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified append, extraction, split, collision refusal, TXT/JSON and PNG/JPEG.")
    if "webp" in report["rgb_mean_rms"]:
        print("Verified identical PNG and WebP samples.")


if __name__ == "__main__":
    main()
