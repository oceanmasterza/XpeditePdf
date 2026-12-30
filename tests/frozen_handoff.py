"""Opt-in Reader round trip on an isolated, generated three-page report."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import ImageChops
from pypdf import PdfReader

from core.recovery import _dpapi, _history_digest
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/handoff-ui"
WORDS = ("Aster", "Orchid", "Cedar")
SELECTION = (62.0, 474.5, 120.9, 501.98)
COVERED = "The selection may be covered by other page content."


def generate(folder):
    """Distinct text and asymmetric art. Orchid is below the initial viewport."""
    source = folder / "Report.pdf"
    require(not source.exists(), "Unexpected existing input")
    with pdf.open() as doc:
        for i, title in enumerate(WORDS, 1):
            page = doc.new_page(width=310, height=762)
            page.insert_text((35, 57), f"Field report {i}", fontsize=22, fontname="hebo")
            page.draw_rect((35, 141, 96 + i * 24, 280), fill=(i / 5, 0.4, 0.6))
            page.insert_text((62, 496), title, fontsize=20)
            page.insert_text((35, 690), f"Observation ID 840{i}", fontsize=14)
        doc.save(source)
    return source


def near(values, expected):
    return len(values) == len(expected) and all(
        abs(float(actual) - target) < 0.03 for actual, target in zip(values, expected, strict=True)
    )


def wait_for_checkpoint(source, last, gui, worker):
    """A UIA invoke can return while the previous success message is still shown."""
    folder = source.parent / "PDFToRuleThemAll/Recovery"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        require(gui.is_running() and worker.is_running(), "Application exited during edit")
        records = list(folder.glob("*.dpapi"))
        if len(records) == 1 and records[0].lstat().st_ino != last:
            return records[0].lstat().st_ino
        time.sleep(0.05)
    raise TimeoutError("The requested edit did not replace the protected checkpoint")


def checkpoint(source, rotated):
    """Validate the generated fixture's own live checkpoint. Never log plaintext."""
    folder = source.parent / "PDFToRuleThemAll/Recovery"
    for path in (folder.parent, folder):
        require(
            path.is_dir() and not path.is_symlink() and not path.is_junction(), "Bad journal path"
        )
    (record,) = folder.glob("*.dpapi")
    original, stamp = os.path.normcase(source), identity(source)
    code = hashlib.sha256(original.encode()).hexdigest()[:32]
    version = hashlib.sha256(json.dumps(stamp).encode()).hexdigest()[:32]
    token = re.fullmatch(f"{code}-{version}-" + r"([0-9a-f]{32})\.dpapi", record.name)
    require(
        token
        and record.is_file()
        and not record.is_symlink()
        and record.stat().st_nlink == 1
        and 0 < record.stat().st_size < 65536
        and set(folder.iterdir()) == {record, record.with_suffix(".lock")},
        "Unexpected recovery record",
    )
    protected = record.read_bytes()
    payload = json.loads(_dpapi(protected, decrypt=True))
    operations = payload["past"]
    require(
        payload["id"] == token[1]
        and payload["stamp"] == list(stamp)
        and payload["source"] == original
        and payload["history_sha256"] == _history_digest(operations),
        "Wrong checkpoint binding",
    )
    highlight, *rest = operations
    require(highlight["kind"] == "highlight" and highlight["page"] == 1, "Wrong highlighted page")
    (box,) = highlight["rects"]
    require(near(box, SELECTION), "Selection is not the expected Orchid word")
    expected = [{"kind": "rotate", "page": 1, "angle": 90}] if rotated else []
    require(rest == expected, "Unexpected rotation or pending history")
    return dict(
        protected_sha256=hashlib.sha256(protected).hexdigest(),
        history_sha256=payload["history_sha256"],
        actions=len(operations),
    )


def raster(sheet, rotation, show):
    with closing(sheet.render(scale=2, rotation=rotation, draw_annots=show)) as image:
        return image.to_pil().convert("RGB")


def snapshot(path, *, edited):
    """Check text, intrinsic geometry, markup and normalized appearance independently."""
    require(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1, "Invalid PDF")
    result = []
    with path.open("rb") as stream, closing(pdfium.PdfDocument(path)) as doc:
        reader = PdfReader(stream, strict=True)
        require(not reader.is_encrypted and len(reader.pages) == len(doc) == 3, "Page count")
        for index, (page, title) in enumerate(zip(reader.pages, WORDS, strict=True)):
            changed = edited and index == 1
            angle = 90 if changed else 0
            text = f"Field report {index + 1} {title} Observation ID 840{index + 1}"
            require(" ".join(page.extract_text().split()) == text, "Strict reader text")
            require(
                tuple(page.mediabox) == tuple(page.cropbox) == (0, 0, 310, 762)
                and page.rotation == angle,
                "Page geometry or rotation",
            )
            marks = page["/Annots"] if "/Annots" in page else []
            require(len(marks) == int(changed), "Unexpected annotation count")
            if changed:
                mark = marks[0].get_object()
                require(
                    mark["/Subtype"] == "/Highlight"
                    and mark.raw_get("/P") == page.indirect_reference
                    and near(mark["/C"], (1, 0.83, 0.09))
                    and near(
                        mark["/QuadPoints"], (62, 287.5, 120.9, 287.5, 62, 260.02, 120.9, 260.02)
                    )
                    and "/N" in mark["/AP"],
                    "Wrong word, parent or highlight appearance",
                )
            with closing(doc[index]) as sheet, closing(sheet.get_textpage()) as words:
                require(sheet.get_rotation() == angle, "PDFium rotation")
                require(
                    sheet.get_size() == ((762, 310) if changed else (310, 762)), "PDFium page size"
                )
                require(" ".join(words.get_text_range().split()) == text, "PDFium text")
                # Undo only the viewing rotation for direct comparison to the input.
                base = raster(sheet, (-angle) % 360, False)
                displayed = raster(sheet, (-angle) % 360, True)
                area = ImageChops.difference(displayed, base).getbbox()
                if changed:
                    require(
                        area
                        and near_pixels(area, (114, 949, 252, 1004))
                        and base.getpixel((144, 958)) == (255, 255, 255)
                        and near_pixels(displayed.getpixel((144, 958)), (255, 212, 23)),
                        "Highlight is invisible, misplaced or the wrong colour",
                    )
                else:
                    require(area is None, "Annotated pixels outside page two")
                result.append(
                    dict(
                        page=index + 1,
                        rotation=angle,
                        highlight_pixels=area,
                        plain=hashlib.sha256(base.tobytes()).hexdigest(),
                        shown=hashlib.sha256(displayed.tobytes()).hexdigest(),
                    )
                )
    return result


def near_pixels(values, expected):
    return all(abs(a - b) <= 3 for a, b in zip(values, expected, strict=True))


def verify_copy(path, reference):
    output = snapshot(path, edited=True)
    for before, after in zip(reference, output, strict=True):
        require(before["plain"] == after["plain"], "Underlying artwork or glyphs changed")
        require(
            (before["shown"] != after["shown"]) == (after["page"] == 2), "Unexpected visible edit"
        )
    return output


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
    require(gui.is_running(), "The owned Reader exited unexpectedly")
    with log.open("xb") as out:
        subprocess.run(
            cmd,
            cwd=profile,
            env=isolated_environment(profile),
            stdout=out,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=85,
        )
    require(f"Confirmed {phase}".encode() in log.read_bytes(), "Missing UI completion marker")


def run(bundle, folder, report):
    files = check_folder(bundle)
    app = bundle / "Reader.exe"
    report.update(files_verified=len(files), reader_sha256=files[app.name])
    profile = folder / "profile"
    profile.mkdir()
    source, copy = generate(profile), profile / "Marked.pdf"
    with lock_source(source):
        stamp = report["original"] = (identity(source), digest(source))
        reference = report["before"] = snapshot(source, edited=False)
        report["phase"] = "reader"
        with editor(app, source, report, "reader") as (proc, gui, worker):
            states = report["states"] = {}
            last = None
            for phase in ("highlight", "edit", "rotate", "undo", "redo"):
                report["phase"] = phase
                automate(phase, app, gui, profile)
                require(
                    worker.is_running() and gui.is_running(), "Handoff lost its document worker"
                )
                require(not copy.exists(), "Unexpected early copy")
                if phase != "edit":
                    last = wait_for_checkpoint(source, last, gui, worker)
                states[phase] = checkpoint(source, phase in ("rotate", "redo"))
                if phase == "edit":
                    require(states["highlight"] == states["edit"], "Edit rewrote the highlight")
                if phase in ("undo", "redo"):
                    expected = "highlight" if phase == "undo" else "rotate"
                    require(
                        states[phase]["history_sha256"] == states[expected]["history_sha256"],
                        "History changed unexpectedly",
                    )
            report["phase"] = "save"
            automate("save", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Reader exit after save")
        report["phase"] = "independent check"
        report["after"] = verify_copy(copy, reference)
        with lock_source(copy):
            output = report["copy"] = (identity(copy), digest(copy))
            report["phase"] = "reopen"
            with editor(app, copy, report, "reopened") as (proc, gui, _):
                automate("reopen", app, gui, profile)
                require(proc.wait(timeout=10) == 0, "Reader exit after reopening")
            require((identity(copy), digest(copy)) == output, "Reopening modified the saved copy")
        require((identity(source), digest(source)) == stamp, "Original identity or bytes changed")
    require(
        not list(profile.rglob("*.dpapi"))
        and not list(profile.rglob(".pdf-work-*"))
        and not list((profile / "PDFToRuleThemAll/Recovery").iterdir()),
        "Recovery or staging residue",
    )
    report["phase"] = "verified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    args = parser.parse_args()
    BASE.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = {"phase": "verify package"}
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified packaged Reader, Editor mode, saved copy and Reader reopen.")


if __name__ == "__main__":
    main()
