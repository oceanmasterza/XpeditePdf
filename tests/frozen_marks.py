"""Opt-in packaged Reader check on the generated Orchid handoff fixture."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from contextlib import closing
from ctypes import byref, c_ushort
from pathlib import Path

import pypdfium2 as pdfium
from PIL import ImageChops
from pypdf import PdfReader

from core.storage import identity, lock_source
from tests.frozen_handoff import (
    WORDS,
    generate,
    near,
    near_pixels,
    raster,
    snapshot,
    wait_for_checkpoint,
)
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

INITIAL = "Check the tide gauge before 09:15."
UPDATED = "Inspection complete at 14:35. Record 7204."
QUAD = (62, 287.5, 120.9, 287.5, 62, 260.02, 120.9, 260.02)


def native_mark(sheet):
    """Read the actual PDF annotation object, independent of its rendered pixels."""
    api = pdfium.raw
    annot = api.FPDFPage_GetAnnot(sheet, 0)
    require(annot, "Missing native underline")
    try:
        require(api.FPDFAnnot_GetSubtype(annot) == api.FPDF_ANNOT_UNDERLINE, "Wrong mark")
        quad = api.FS_QUADPOINTSF()
        require(
            api.FPDFAnnot_CountAttachmentPoints(annot) == 1
            and api.FPDFAnnot_GetAttachmentPoints(annot, 0, byref(quad))
            and near([getattr(quad, key) for key, _ in quad._fields_], QUAD),
            "Wrong native word geometry",
        )
        expected = (UPDATED + "\0").encode("utf-16-le")
        value = (c_ushort * (len(expected) // 2))()
        require(
            api.FPDFAnnot_GetStringValue(annot, b"Contents", value, len(expected)) == len(expected)
            and bytes(value) == expected,
            "PDFium did not read the revised comment",
        )
    finally:
        api.FPDFPage_CloseAnnot(annot)


def verify_copy(path, reference):
    require(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1, "Bad copy")
    result = []
    with closing(PdfReader(path, strict=True)) as reader, closing(pdfium.PdfDocument(path)) as doc:
        require(not reader.is_encrypted and len(reader.pages) == len(doc) == 3, "Page count")
        for i, (page, word, old) in enumerate(zip(reader.pages, WORDS, reference, strict=True)):
            expected = f"Field report {i + 1} {word} Observation ID 840{i + 1}"
            require(" ".join(page.extract_text().split()) == expected, "pypdf text changed")
            require(
                tuple(page.mediabox) == tuple(page.cropbox) == (0, 0, 310, 762)
                and page.rotation == 0,
                "Unexpected page box or rotation",
            )
            marked = i == 1
            items = page["/Annots"] if "/Annots" in page else []
            require(len(items) == int(marked), "Unexpected annotation or popup")
            if marked:
                note = items[0].get_object()
                require(
                    note["/Subtype"] == "/Underline"
                    and note["/Contents"] == UPDATED
                    and re.fullmatch(r"mark-[a-f0-9]{32}", note["/NM"])
                    and note.raw_get("/P") == page.indirect_reference
                    and not any(key in note for key in ("/T", "/IRT", "/Popup", "/RC"))
                    and near(note["/QuadPoints"], QUAD)
                    and near(note["/C"], (0.08, 0.35, 0.77))
                    and note["/AP"]["/N"].get_data(),
                    "Unexpected contents, author, appearance or position",
                )
            with closing(doc[i]) as sheet, closing(sheet.get_textpage()) as text:
                require(" ".join(text.get_text_range().split()) == expected, "PDFium text changed")
                require(
                    pdfium.raw.FPDFPage_GetAnnotCount(sheet) == int(marked), "Native mark count"
                )
                base = raster(sheet, 0, False)
                shown = raster(sheet, 0, True)
                require(hashlib.sha256(base.tobytes()).hexdigest() == old["plain"], "Page changed")
                bounds = ImageChops.difference(base, shown).getbbox()
                if marked:
                    native_mark(sheet)
                    require(
                        bounds and near_pixels(bounds, (124, 994, 242, 998)),
                        "Missing or misplaced underline pixels",
                    )
                else:
                    require(bounds is None, "Mark leaked onto another page")
                result.append(dict(page=i + 1, underline_pixels=bounds))
    return result


def automate(phase, app, gui, profile):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = isolated_environment(profile)
    env.update(MARK_INITIAL=INITIAL, MARK_UPDATED=UPDATED)
    log = profile.parent / f"{phase}.log"
    require(gui.is_running(), "The owned Reader exited unexpectedly")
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
                "-Phase",
                phase,
            ],
            cwd=profile,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=95,
            check=True,
        )
    require(f"Confirmed {phase}".encode() in log.read_bytes(), "Missing completion marker")


def run(bundle, folder, report):
    files = check_folder(bundle)
    app = bundle / "Reader.exe"
    report.update(reader_sha256=files[app.name], files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    source, copy = generate(profile), profile / "Marked.pdf"
    with lock_source(source):
        original = report["original"] = identity(source), digest(source)
        reference = report["before"] = snapshot(source, edited=False)
        report["phase"] = "reader"
        with editor(app, source, report, "reader") as (process, gui, worker):
            checkpoint = None
            for phase in ("add", "update"):
                report["phase"] = phase
                automate(phase, app, gui, profile)
                checkpoint = wait_for_checkpoint(source, checkpoint, gui, worker)
                require(not copy.exists(), "Unexpected early copy")
            report["phase"] = "save"
            automate("save", app, gui, profile)
            require(process.wait(timeout=10) == 0, "Unexpected Reader exit after saving")
        report["phase"] = "independent check"
        with lock_source(copy):
            saved = report["copy"] = identity(copy), digest(copy)
            report["after"] = verify_copy(copy, reference)
            report["phase"] = "reopen"
            with editor(app, copy, report, "reopened") as (process, gui, _):
                automate("reopen", app, gui, profile)
                require(process.wait(timeout=10) == 0, "Unexpected Reader exit after reopen")
            require((identity(copy), digest(copy)) == saved, "Reopening changed the copy")
        require(
            (identity(source), digest(source)) == original, "Original identity or bytes changed"
        )
    require(
        set(profile.glob("*.pdf")) == {source, copy}
        and not list(profile.rglob("*.dpapi"))
        and not list(profile.rglob(".pdf-work-*"))
        and not list((profile / "PDFToRuleThemAll/Recovery").iterdir()),
        "Unexpected output, recovery or staging residue",
    )
    report["phase"] = "verified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    args = parser.parse_args()
    base = ROOT / "build/marks-ui"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(folder, flush=True)
    report = {"phase": "verify package"}
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified Reader underline, revised comment, saved copy and reopening.")


if __name__ == "__main__":
    main()
