"""Stream checked 144 dpi RGB frames into a privately staged classic TIFF."""

from hashlib import sha256
from io import BytesIO
from math import isfinite

import pymupdf as pdf
from PIL import Image
from PIL import TiffImagePlugin as tiff

from .engine import guard
from .ink import require_raster
from .storage import identity

DPI = 144
MAX_FRAMES = 1_000
MAX_EDGE = 12_000
MAX_PIXELS = 20_000_000
MAX_TOTAL_PIXELS = 600_000_000
MAX_BYTES = 2**31 - 1


def _plan(doc, first, last, cancel):
    if (
        type(first) is not int
        or type(last) is not int
        or not 0 <= first < last <= len(doc)
        or last - first > MAX_FRAMES
    ):
        raise ValueError("Choose a range of 1 to 1,000 TIFF pages.")
    sizes = []
    total = 0
    matrix = pdf.Matrix(DPI / 72, DPI / 72)
    for index in range(first, last):
        guard(cancel)
        page = doc[index]
        require_raster(page)
        box = page.rect
        if not all(map(isfinite, box)) or not box.is_valid or box.is_empty:
            raise ValueError(f"Page {index + 1} has invalid dimensions.")
        bounds = (box * matrix).irect
        w, h = bounds.width, bounds.height
        if not (0 < w <= MAX_EDGE and 0 < h <= MAX_EDGE and w * h <= MAX_PIXELS):
            raise ValueError(
                f"Page {index + 1} exceeds the 12,000 px side or 20 MP TIFF limit at 144 dpi."
            )
        total += w * h
        if total > MAX_TOTAL_PIXELS:
            raise ValueError("The TIFF range exceeds 600 MP at 144 dpi. Export fewer pages.")
        sizes.append((w, h))
    return sizes


def _append(page, writer, size, cancel):
    pix = page.get_pixmap(dpi=DPI, colorspace=pdf.csRGB, alpha=False, annots=True)
    guard(cancel)
    if (pix.width, pix.height) != size or pix.stride != size[0] * 3:
        raise ValueError("Unexpected raster dimensions in TIFF export.")
    proof = sha256(pix.samples_mv).digest()
    with Image.frombytes("RGB", size, pix.samples_mv) as image:
        del pix
        guard(cancel)
        image.save(writer, format="TIFF", compression="tiff_adobe_deflate", dpi=(DPI, DPI))
    guard(cancel)
    writer.newFrame()
    return proof


def _digest(frame, cancel):
    # Hash in roughly 1 MiB bands to avoid a second full-size RGB allocation.
    digest = sha256()
    rows = max(1, 2**20 // (frame.width * 3))
    for top in range(0, frame.height, rows):
        guard(cancel)
        band = frame.crop((0, top, frame.width, min(top + rows, frame.height)))
        digest.update(band.tobytes())
    return digest.digest()


def _verify(temp, sizes, proofs, cancel, progress):
    count = len(sizes)
    with Image.open(temp, formats=["TIFF"]) as frame:
        for i, (size, proof) in enumerate(zip(sizes, proofs, strict=True)):
            guard(cancel)
            frame.seek(i)
            tags = frame.tag_v2
            if (
                frame.mode != "RGB"
                or frame.size != size
                or tags.get(tiff.BITSPERSAMPLE) != (8, 8, 8)
                or tags.get(tiff.SAMPLESPERPIXEL) != 3
                or tags.get(tiff.PHOTOMETRIC_INTERPRETATION) != 2
                or tags.get(274, 1) != 1  # Page rotation is already baked into the pixels.
                or tags.get(tiff.COMPRESSION) != 8
                or tags.get(tiff.RESOLUTION_UNIT) != 2
                or tags.get(tiff.X_RESOLUTION) != DPI
                or tags.get(tiff.Y_RESOLUTION) != DPI
                or bool(tags.next) != (i + 1 < count)
            ):
                raise ValueError(f"TIFF frame {i + 1} failed its format or page count check.")
            if _digest(frame, cancel) != proof:
                raise ValueError(f"TIFF frame {i + 1} failed its pixel check.")
            progress(count + i + 1, count * 2)


def write_tiff(doc, output, first, last, cancel, progress):
    """Encode [first, last), then rewind and verify on the same held stream."""
    sizes = _plan(doc, first, last, cancel)
    count = len(sizes)
    proofs = []
    progress(0, count * 2)
    # Pillow 13's save_all eagerly collects append_images. Its append
    # writer can instead link one complete frame at a time on disk.
    writer = tiff.AppendingTiffWriter(output)
    try:
        for i, size in enumerate(sizes):
            guard(cancel)
            proofs.append(_append(doc[first + i], writer, size, cancel))
            length = output.tell()
            if length > MAX_BYTES:
                raise ValueError("TIFF output exceeds 2 GiB. Export fewer pages.")
            progress(i + 1, count * 2)
    finally:
        # newFrame already finalised each successful frame. Mark the
        # BytesIO base closed so Pillow's destructor cannot finalise a
        # partial frame or seek on the caller's stream after it closes.
        BytesIO.close(writer)
    guard(cancel)
    output.flush()
    output.seek(0)
    stamp = identity(output.name)
    if stamp[2] != length:
        raise ValueError("The TIFF file length changed during export.")
    _verify(output, sizes, proofs, cancel, progress)
    guard(cancel)
    if stamp != identity(output.name):
        raise ValueError("The TIFF file changed during verification.")
