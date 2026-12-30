"""Use only generated scans in a fresh profile with the actual packaged Editor."""

import argparse
import hashlib
import json
import tempfile
from contextlib import closing
from pathlib import Path

import pymupdf as pdf
import pypdfium2 as pdfium
from pypdf import PdfReader

from benchmarks.ocr_range import generate
from core.storage import identity, lock_source
from tests.frozen_management import automate
from tests.frozen_recovery import ROOT, digest, editor, require
from tools.verify_bundle import check_folder


def inspect(path, expected_rotation):
    with path.open("rb") as file:
        pages = PdfReader(file, strict=True).pages
        require(len(pages) == 9, "Page count changed")
        require(pages[0].rotation == expected_rotation, "Wrong first page turn")
        require(not pages[0].extract_text(), "Unexpected searchable text")
        rotations = [page.rotation for page in pages]
    hashes = []
    with closing(pdfium.PdfDocument(path)) as doc:
        for index in range(len(doc)):
            with closing(doc[index]) as page, closing(page.render(scale=2)) as bitmap:
                hashes.append(
                    (bitmap.width, bitmap.height, hashlib.sha256(bitmap.buffer).hexdigest())
                )
    return rotations, hashes


def run(bundle, folder, report):
    files = check_folder(bundle)
    app = bundle / "Editor.exe"
    report.update(editor_sha256=files["Editor.exe"], files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    upright = folder / "Original.pdf"
    scan = profile / "Packet.pdf"
    saved = profile / "Upright.pdf"
    generate(upright)
    expected = inspect(upright, 0)
    with pdf.open(upright) as doc:
        doc[0].set_rotation(90)
        doc.save(scan)
    with lock_source(scan):
        before = identity(scan), digest(scan)
        require(inspect(scan, 90)[1][0] != expected[1][0], "Bad orientation fixture")
        report["source"] = before
        with editor(app, scan, report, "review") as (proc, gui, _):
            automate("orientation", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Editor exit")
        require((identity(scan), digest(scan)) == before, "Source changed")
    require(inspect(saved, 0) == expected, "Changed page appearance or rotation")
    require(not list(profile.rglob("*.dpapi")), "Recovery record remained")
    require(not list(profile.rglob(".pdf-work-*")), "Staging files remained")
    report.update(verified=True, pages=expected, saved=digest(saved))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, required=True)
    args = cli.parse_args()
    base = ROOT / "build/orientation-ui"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="run-", dir=base))
    print(folder, flush=True)
    report = {}
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified Keep original, rotation, undo, redo, independent saved pixels and source.")


if __name__ == "__main__":
    main()
