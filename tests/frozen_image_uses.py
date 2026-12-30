"""Opt-in packaged Editor test for labelled images and EXIF-aware single placement."""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import closing
from io import BytesIO
from pathlib import Path

from PIL import Image
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from benchmarks.placements import scan
from benchmarks.service_review import reference, replacement
from core.storage import identity, lock_source
from tests.frozen_combined import REPLACEMENT, SOURCE, verify
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

LABELLED, COPY = "Labelled.pdf", "Upright.pdf"


def labelled():
    data = BytesIO()
    page = Canvas(data, pagesize=(340, 260), invariant=True)
    page.drawString(46, 219, "Thermal inspection")
    page.addLiteral("/Figure << /ActualText (SensorArray) >> BDC")
    page.drawImage(ImageReader(BytesIO(scan(False))), 46, 40, 248, 155)
    page.addLiteral("EMC")
    page.showPage()
    page.save()
    data.seek(0)
    raw = data.getvalue()
    with closing(PdfReader(data, strict=True)) as reader:
        ops = reader.pages[0].get_contents().operations
        (label,) = [args[1]["/ActualText"] for args, op in ops if op == b"BDC"]
        marks = [op for _, op in ops if op in (b"BDC", b"Do", b"EMC")]
        require(label == "SensorArray" and marks == [b"BDC", b"Do", b"EMC"], "Invalid label")
    return raw


def sideways():
    """The reference uses independently generated upright pixels and no EXIF decoder."""
    data = BytesIO()
    exif = Image.Exif()
    exif[274] = 6
    with Image.open(BytesIO(replacement())) as upright:
        upright.transpose(Image.Transpose.ROTATE_90).save(data, "PNG", exif=exif)
    with Image.open(BytesIO(data.getvalue())) as image:
        require(image.size == (155, 248) and image.getexif()[274] == 6, "Bad EXIF input")
    return data.getvalue()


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
            timeout=100,
        )
    require(f"Confirmed {phase}".encode() in log.read_bytes(), "Incomplete automation log")


def run(bundle, folder, report):
    files = check_folder(bundle)
    app = bundle / "Editor.exe"
    report.update(
        editor_sha256=files["Editor.exe"], manifest_sha256=digest(bundle / "files.sha256.json")
    )
    profile = folder / "profile"
    profile.mkdir()
    png = profile / REPLACEMENT
    for phase, name, generate in (
        ("blocked", LABELLED, labelled),
        ("exif", SOURCE, reference),
        ("crop", SOURCE, reference),
    ):
        report["phase"] = phase
        source = profile / name
        raw = generate()
        if phase == "crop":
            require(source.read_bytes() == raw, "Unexpected starting PDF for crop")
        else:
            with source.open("xb") as stream:
                stream.write(raw)
        if phase == "exif":
            report["before"] = verify(raw, edited=False, replaced=False)
            png.write_bytes(sideways())
            photo = identity(png), digest(png)
            report["replacement_sha256"] = photo[1]
        with lock_source(source):
            before = identity(source), digest(source)
            with editor(app, source, report, phase) as (proc, gui, _):
                automate(phase, app, gui, profile)
                require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")
            require((identity(source), digest(source)) == before, "Original changed")
            report[phase]["source_sha256"] = before[1]
        expected = {LABELLED} if phase == "blocked" else {LABELLED, SOURCE, COPY}
        if phase == "crop":
            expected.add("Cropped.pdf")
        require({p.name for p in profile.glob("*.pdf")} == expected, "Unexpected output")
        require(not list(profile.rglob("*.dpapi")), "Recovery file remained")
        require(not list(profile.rglob(".pdf-work-*")), "Staging path remained")
    report["phase"] = "reopen"
    require((identity(png), digest(png)) == photo, "Replacement changed")
    dest = profile / COPY
    require(dest.is_file() and not dest.is_symlink() and dest.stat().st_nlink == 1, "Bad copy")
    report["after"] = verify(dest.read_bytes(), edited=False, replaced=True)
    report["cropped"] = verify(
        (profile / "Cropped.pdf").read_bytes(), edited=False, replaced=False, cropped=True
    )
    report["phase"] = "verified"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, required=True)
    args = cli.parse_args()
    base = ROOT / "build/image-uses/frozen"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(folder, flush=True)
    report = {}
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified disabled controls, EXIF 6, crop, single placement, undo, redo and Save Copy.")


if __name__ == "__main__":
    main()
