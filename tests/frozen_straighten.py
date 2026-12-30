"""Opt-in Editor scan correction. --fixtures-only never launches the desktop."""

import argparse
import hashlib
import json
import math
import os
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pypdfium2 as pdfium
from PIL import ImageChops
from pypdf import PdfReader

from benchmarks.tilted import EDGES, PAPER, TILT, fixture
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/straighten-ui"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def placement(page):
    """Read the actual enclosing PDF transform independently of the editor."""
    ops = page.get_contents().operations
    require([op for _, op in ops[:2]] == [b"q", b"cm"] and ops[-1][1] == b"Q", "Bad wrapper")
    a, b, c, d, tx, ty = map(float, ops[1][0])
    angle = -math.degrees(math.atan2(b, a))
    require(
        abs(angle - TILT) <= 0.12 and abs(a - d) < 1e-6 and abs(c + b) < 1e-6,
        "Wrong correction, shear or stretching",
    )
    w, h = PAPER
    corners = [(a * x + c * y + tx, b * x + d * y + ty) for x in (0, w) for y in (0, h)]
    for axis, bound in enumerate(PAPER):
        values = [pt[axis] for pt in corners]
        require(
            min(values) > 0
            and max(values) < bound
            and abs(min(values) + max(values) - bound) < 0.001,
            "Clipped or off-centre scan",
        )
    scale = math.hypot(a, b)
    require(0.93 < scale < 1, "Excessive reduction")
    return angle, scale


def landmarks(rgb, angle, scale):
    """Read the printed baseline and all four corner targets from PDFium pixels."""
    w, h = rgb.size
    require((w, h) == (1080, 1440), "Wrong raster dimensions")
    red, green, _ = rgb.split()
    mask = ImageChops.subtract(red, green).point(lambda n: 255 if n > 160 else 0)
    centres = []
    for x in (0, w // 2):
        bounds = mask.crop((x, 0, x + w // 2, h)).getbbox()
        require(bounds, "Missing baseline target")
        left, top, right, bottom = bounds
        centres.append((x + (left + right) / 2, (top + bottom) / 2))
    (x1, y1), (x2, y2) = centres
    observed = math.degrees(math.atan2(y2 - y1, x2 - x1))
    require(abs(observed - (angle - TILT)) < 0.12, "Incorrect visible baseline")
    theta = math.radians(angle)
    for x, y in EDGES:
        u, v = x - w / 2, y - h / 2
        px = round(w / 2 + scale * (u * math.cos(theta) - v * math.sin(theta)))
        py = round(h / 2 + scale * (u * math.sin(theta) + v * math.cos(theta)))
        # PDFium's transformed bitmap sampler rounds solid 255 to 253.
        r, g, b = rgb.getpixel((px, py))
        require(max(r, g) <= 3 and b >= 252, "Missing or misplaced corner target")
    return observed


def inspect(path, samples, corrected):
    with closing(PdfReader(path, strict=True)) as reader, closing(pdfium.PdfDocument(path)) as doc:
        require(len(reader.pages) == len(doc) == 2 and not reader.is_encrypted, "Wrong document")
        proof = dict(programs=[], frames=[])
        refs = set()
        for index, page in enumerate(reader.pages):
            require(
                tuple(page.mediabox) == tuple(page.cropbox) == (0, 0, *PAPER)
                and page.rotation == index * 90
                and not page.extract_text()
                and "/Annots" not in page,
                "Paper, orientation or image-only status changed",
            )
            (ref,) = page["/Resources"]["/XObject"].values()
            refs.add(ref.idnum)
            image = ref.get_object()
            require(
                image["/Subtype"] == "/Image"
                and (image["/Width"], image["/Height"]) == (1080, 1440)
                and sha(image.get_data()) == samples,
                "Original RGB samples changed",
            )
            contents = page["/Contents"]
            if corrected and index == 0:
                require(len(contents) == 3, "Expected one wrapper around the original stream")
                angle, scale = placement(page)
                proof.update(clockwise=angle, scale=scale)
                body = contents[1].get_object()
            else:
                angle, scale = 0.0, 1.0
                (body_ref,) = contents
                body = body_ref.get_object()
            proof["programs"].append(sha(body.get_data()))
            with closing(doc[index]) as sheet, closing(sheet.render(scale=2.5)) as frame:
                rgb = frame.to_pil().convert("RGB")
                proof["frames"].append(sha(rgb.tobytes()))
                if index == 0:
                    proof["baseline_degrees"] = landmarks(rgb, angle, scale)
        require(len(refs) == 1, "The scan is no longer shared")
        return proof


def headless(source, copy):
    from core.engine import Session
    from core.ocr.straighten import inspect as suggest

    cancel = Event()
    with patch.dict(os.environ, LOCALAPPDATA=str(source.parent)), closing(Session(source)) as doc:
        for _ in range(2):
            data, _preview = suggest(doc, 0, doc.revision, cancel, lambda *_: None)
            turn = data["clockwise"]
            require(type(turn) is int and abs(turn - TILT * 100) <= 12, "Wrong suggestion")
            require(not doc.past and not doc.state()["dirty"], "Preview changed the document")
        doc.edit("deskew", 0, cancel, None, clockwise=turn)
        require(not doc.edit("undo", 0, cancel, None)["dirty"], "Undo failed")
        require(doc.edit("redo", 0, cancel, None)["dirty"], "Redo failed")
        doc.save(copy, cancel)
    return turn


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
                timeout=120,
                check=True,
            )
        require(b"Confirmed straighten" in log.read_bytes(), "Incomplete UI evidence")
        require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")


def run(bundle, folder, report):
    profile = folder / "profile"
    profile.mkdir()
    source, copy = profile / "Survey.pdf", profile / "Level.pdf"
    samples = fixture(source)
    with lock_source(source):
        original, stamp = source.read_bytes(), identity(source)
        report.update(source_sha256=digest(source), source_identity=stamp, image_sha256=samples)
        before = report["before"] = inspect(source, samples, False)
        if bundle is None:
            report["suggestion"] = headless(source, copy)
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
        "Expected one independent Save copy",
    )
    require(
        not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*"))
        and not any((profile / "PDFToRuleThemAll/Recovery").iterdir()),
        "Recovery or staging residue",
    )
    with lock_source(copy):
        after = report["after"] = inspect(copy, samples, True)
        report.update(copy_sha256=digest(copy))
    require(
        before["programs"] == after["programs"]
        and before["frames"][0] != after["frames"][0]
        and before["frames"][1] == after["frames"][1],
        "Wrong page or original image draw changed",
    )
    for path in (source, copy):
        with path.open("r+b"):
            pass
    require(identity(source) == stamp and source.read_bytes() == original, "Original changed")
    report.update(original_after=digest(source))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    cli.add_argument(
        "--fixtures-only", action="store_true", help="Run headless engine and oracle only"
    )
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
        "Verified straighten fixture."
        if args.fixtures_only
        else "Verified packaged Editor scan correction."
    )


if __name__ == "__main__":
    main()
