"""Opt-in B06 large-file check. Rotate and crop only the last P05 sheet."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from contextlib import closing
from io import BytesIO
from pathlib import Path
from tempfile import mkdtemp
from threading import Event
from time import perf_counter

import pypdfium2 as pdfium
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject

from core.engine import Session
from core.storage import identity, lock_source

from .verify_dense_copy import BoundedReader, inspect, require, verify_dense_copy


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def isolate(path, count, *, expected=False):
    """Strictly read just the checked P05 tail sheet (one 8.85 MB raw image)."""
    buf = BytesIO()
    with (
        path.open("rb") as stream,
        closing(PdfReader(stream, strict=True)) as reader,
        PdfWriter() as writer,
    ):
        page = writer.add_page(reader.pages[count - 1])
        if expected:
            page.rotate(90)
            page.cropbox = RectangleObject([72, 72, 432, 576])
        writer.write(buf)
    return buf.getvalue()


def poppler(source, copy, count):
    """Compare a direct large-file render to an independently constructed control."""
    exe = shutil.which("pdftoppm")
    require(exe, "Install the external Poppler test tool for the full trial.")
    images = []
    warnings = []
    for path, page, data in (
        ("-", 1, isolate(source, count, expected=True)),
        (str(copy), count, None),
    ):
        proc = subprocess.run(
            [exe, "-f", str(page), "-l", str(page), "-singlefile", "-r", "72", "-cropbox", path],
            input=data,
            capture_output=True,
            check=True,
            timeout=60,
        )
        with Image.open(BytesIO(proc.stdout)) as image:
            require(image.size == (504, 360), "Unexpected Poppler crop size")
            images.append(image.convert("RGB").tobytes())
        warnings.append(proc.stderr.decode(errors="replace")[:1024])
    require(images[0] == images[1], "Poppler crop differs from independently composed sheet")
    return dict(sha256=hashlib.sha256(images[1]).hexdigest(), diagnostics=warnings)


def compare_pixels(source, copy, count):
    """PDFium cannot load P05 pages above 4 GiB. Use two independent isolated sheets."""
    with (
        closing(pdfium.PdfDocument(isolate(source, count))) as old,
        closing(old[0]) as before,
        closing(before.render(rotation=90)) as full,
        closing(pdfium.PdfDocument(isolate(copy, count))) as new,
        closing(new[0]) as after,
        closing(after.render()) as part,
    ):
        expected = full.to_pil().crop((72, 72, 576, 432)).convert("RGB")
        observed = part.to_pil().convert("RGB")
        require(expected.size == observed.size == (504, 360), "Unexpected rendered crop size")
        require(expected.tobytes() == observed.tobytes(), "Unexpected cropped pixels")
        return hashlib.sha256(observed.tobytes()).hexdigest()


def run(source, folder, count=1280):
    copy = folder / "Cropped.pdf"
    require(not os.path.lexists(copy), "Choose an empty trial folder")
    require(shutil.disk_usage(folder).free > source.stat().st_size + 2 * 1024**3, "Need copy space")
    with lock_source(source):
        stamp = identity(source)
        with BoundedReader(source.open("rb", buffering=0)) as stream:
            inspect(stream, count, False)
        original_hash = digest(source)
        cancel = Event()
        started = perf_counter()
        with closing(Session(source)) as session:
            session.edit("rotate", count - 1, cancel, None, angle=90)
            rotated = perf_counter()
            session.edit("crop_page", count - 1, cancel, None, margins=[100, 125, 200, 250])
            cropped = perf_counter()
            session.save(copy, cancel)
            saved = perf_counter()
            require(not session.state()["dirty"], "Still unsaved")
        with lock_source(copy):
            published = identity(copy)
            proof = verify_dense_copy(source, copy, count, all_images=True, crop=True)
            proof["rgb_sha256"] = compare_pixels(source, copy, count)
            if count == 1280:
                proof["poppler"] = poppler(source, copy, count)
            proof["copy_sha256"] = digest(copy)
            require(identity(copy) == published, "Changed output")
            proof["copy_stamp"] = published
            proof["source_stamp"] = stamp
            require(identity(source) == stamp and digest(source) == original_hash, "Changed input")
            proof["source_sha256"] = original_hash
            proof["seconds"] = dict(
                open_rotate=rotated - started,
                crop=cropped - rotated,
                save=saved - cropped,
                verify=perf_counter() - saved,
            )
    return proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("survey", type=Path)
    parser.add_argument("--run", action="store_true", required=True)
    args = parser.parse_args()
    base = Path(__file__).resolve().parents[1] / "build"
    source = args.survey.resolve(strict=True)
    folder = Path(mkdtemp(dir=base, prefix="dense-crop-"))
    print(folder, flush=True)
    profile = folder / "profile"
    profile.mkdir()
    os.environ.update(LOCALAPPDATA=str(profile), TEMP=str(profile), TMP=str(profile))
    proof = run(source, folder)
    with (folder / "verified.json").open("x", encoding="utf8") as out:
        json.dump(proof, out, indent=2)
    print("Independent comparison passed", proof["pages"], proof["seconds"], flush=True)


if __name__ == "__main__":
    main()
