"""Opt-in packaged Reader sticky note or freehand drawing. --fixtures-only runs no desktop automation."""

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
from threading import Event
from unittest.mock import patch

import pypdfium2 as pdfium
from PIL import ImageChops
from pypdf import PdfReader

from core.storage import identity, lock_source
from tests.frozen_handoff import WORDS, generate, near, raster, snapshot
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/sticky-ui"
COMMENT = "Orchid (8402) — check the café entrance at 09:15."
# Fit page 2 (310 x 762 points), then move the top-left anchor five points up.
POINT = (155, 376)
RECT = (155, 370, 171, 386)  # bottom-left PDF coordinates
PIXELS = (310, 752, 342, 784)  # twice the visible point dimensions


# Start at the centre and move six points up. Lift the pen, move ten
# points right and return down six points. No stroke between the two.
INK = [[[155 + x, y] for y in range(381, 374, -1)] for x in (0, 10)]
INK[1].reverse()


def check_ink(page, item):
    raw = [[n for x, y in stroke for n in (x, 762 - y)] for stroke in INK]
    require(
        item["/Subtype"] == "/Ink"
        and item["/Contents"] == COMMENT
        and item["/InkList"] == raw
        and item["/F"] == 4
        and item["/BS"]["/W"] == 2
        and near(item["/C"], (24 / 255, 89 / 255, 196 / 255))
        and item.raw_get("/P") == page.indirect_reference
        and re.fullmatch(r"mark-[a-f0-9]{32}", item["/NM"])
        and not {"/T", "/IRT", "/Popup", "/RC", "/QuadPoints"}.intersection(item)
        and item["/AP"]["/N"].get_data(),
        "Wrong freehand paths, style or metadata",
    )


def native_note(sheet):
    api = pdfium.raw
    annot = api.FPDFPage_GetAnnot(sheet, 0)
    require(annot, "Missing PDFium annotation")
    try:
        box = api.FS_RECTF()
        require(
            api.FPDFAnnot_GetSubtype(annot) == api.FPDF_ANNOT_TEXT
            and api.FPDFAnnot_GetRect(annot, byref(box))
            and near((box.left, box.bottom, box.right, box.top), RECT),
            "Wrong PDFium note type or placement",
        )
        expected = (COMMENT + "\0").encode("utf-16-le")
        value = (c_ushort * (len(expected) // 2))()
        require(
            api.FPDFAnnot_GetStringValue(annot, b"Contents", value, len(expected)) == len(expected)
            and bytes(value) == expected,
            "Wrong PDFium comment",
        )
    finally:
        api.FPDFPage_CloseAnnot(annot)


def verify_copy(path, reference, drawing):
    result = []
    with closing(PdfReader(path, strict=True)) as reader, closing(pdfium.PdfDocument(path)) as doc:
        require(not reader.is_encrypted and len(reader.pages) == len(doc) == 3, "Page count")
        for i, (page, word, old) in enumerate(zip(reader.pages, WORDS, reference, strict=True)):
            expected = f"Field report {i + 1} {word} Observation ID 840{i + 1}"
            require(
                " ".join(page.extract_text().split()) == expected
                and tuple(page.mediabox) == tuple(page.cropbox) == (0, 0, 310, 762)
                and page.rotation == 0,
                "Changed sheet or text",
            )
            marked = i == 1
            items = page["/Annots"] if "/Annots" in page else []
            require(len(items) == int(marked), "Unexpected annotation or popup")
            if marked and drawing:
                check_ink(page, items[0].get_object())
            elif marked:
                note = items[0].get_object()
                require(
                    note["/Subtype"] == "/Text"
                    and note["/Name"] == "/Note"
                    and note["/F"] == 28
                    and note["/Contents"] == COMMENT
                    and re.fullmatch(r"mark-[a-f0-9]{32}", note["/NM"])
                    and note.raw_get("/P") == page.indirect_reference
                    and not {"/T", "/IRT", "/Popup", "/RC", "/QuadPoints"}.intersection(note)
                    and near(note["/Rect"], RECT)
                    and note["/AP"]["/N"].get_data(),
                    "Unexpected note contents, author, appearance or position",
                )
            with closing(doc[i]) as sheet, closing(sheet.get_textpage()) as text:
                require(" ".join(text.get_text_range().split()) == expected, "PDFium text changed")
                require(pdfium.raw.FPDFPage_GetAnnotCount(sheet) == int(marked), "Native count")
                base, shown = raster(sheet, 0, False), raster(sheet, 0, True)
                require(hashlib.sha256(base.tobytes()).hexdigest() == old["plain"], "Page changed")
                bounds = ImageChops.difference(base, shown).getbbox()
                if marked and drawing:
                    require(
                        bounds == (308, 748, 332, 764)
                        and all(shown.getpixel((x, 756)) == (24, 89, 196) for x in (310, 330))
                        and base.crop((314, 747, 326, 766)).tobytes()
                        == shown.crop((314, 747, 326, 766)).tobytes(),
                        "Unexpected freehand pixels or connected separate strokes",
                    )
                elif marked:
                    native_note(sheet)
                    require(
                        bounds == PIXELS
                        and shown.getpixel((326, 757)) == (255, 255, 0)
                        and shown.getpixel((326, 761)) == (0, 0, 0),
                        "Missing or misplaced yellow note and black lines",
                    )
                else:
                    require(bounds is None, "Note leaked onto another page")
                result.append(dict(page=i + 1, note_pixels=bounds))
    return result


def automate(app, source, report):
    profile = source.parent
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with editor(app, source, report, "reader") as (proc, gui, _worker):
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
                    *(["-Drawing"] if report["drawing"] else []),
                ],
                cwd=profile,
                env=dict(isolated_environment(profile), STICKY_COMMENT=COMMENT),
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=110,
                check=True,
            )
        evidence = b"Confirmed drawing" if report["drawing"] else b"Confirmed sticky note"
        require(evidence in log.read_bytes(), "Incomplete UI evidence")
        require(proc.wait(timeout=10) == 0, "Unexpected Reader exit")


def run(bundle, folder, report):
    profile = folder / "profile"
    profile.mkdir()
    source, copy = generate(profile), profile / "Noted.pdf"
    with lock_source(source):
        original, stamp = source.read_bytes(), identity(source)
        report.update(source_sha256=digest(source), source_identity=stamp)
        reference = report["before"] = snapshot(source, edited=False)
        if bundle is None:
            from core.engine import Session

            with patch.dict(os.environ, LOCALAPPDATA=str(profile)), closing(Session(source)) as doc:
                if report["drawing"]:
                    doc.edit(
                        "freehand",
                        1,
                        Event(),
                        None,
                        strokes=INK,
                        width=2,
                        colour="#1859C4",
                        comment=COMMENT,
                    )
                else:
                    doc.edit("note", 1, Event(), None, point=list(POINT), comment=COMMENT)
                require(doc.state()["dirty"], "No pending edit")
                (item,) = doc.marks(1, Event())["marks"]
                expected = "Ink" if report["drawing"] else "Text"
                require(item["kind"] == expected and item["comment"] == COMMENT, "Review mismatch")
                doc.save(copy, Event())
        else:
            files = check_folder(bundle)
            report.update(reader_sha256=files["Reader.exe"], files_verified=len(files))
            automate(bundle / "Reader.exe", source, report)
    require(
        set(profile.rglob("*.pdf")) == {source, copy}
        and copy.is_file()
        and not copy.is_symlink()
        and copy.stat().st_nlink == 1
        and not source.samefile(copy),
        "Expected one separate Save copy",
    )
    require(
        not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*"))
        and not any((profile / "PDFToRuleThemAll/Recovery").iterdir()),
        "Recovery or staging residue",
    )
    with lock_source(copy):
        report.update(
            copy_sha256=digest(copy), after=verify_copy(copy, reference, report["drawing"])
        )
    for path in (source, copy):
        with path.open("r+b"):  # Fail if a reader or worker retained its source lock.
            pass
    require(identity(source) == stamp and source.read_bytes() == original, "Original changed")
    report.update(original_after=digest(source))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    cli.add_argument(
        "--fixtures-only", action="store_true", help="Run headless engine and oracle only"
    )
    cli.add_argument(
        "--drawing", action="store_true", help="Draw a pair of separate ink strokes on page 2"
    )
    args = cli.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = dict(fixtures_only=args.fixtures_only, drawing=args.drawing)
    try:
        run(None if args.fixtures_only else args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    name = "fixtures.json" if args.fixtures_only else "verified.json"
    (folder / name).write_text(json.dumps(report, indent=2), encoding="utf-8")
    mark = "drawing" if args.drawing else "sticky note"
    print(
        f"Verified {mark} fixture." if args.fixtures_only else f"Verified packaged Reader {mark}."
    )


if __name__ == "__main__":
    main()
