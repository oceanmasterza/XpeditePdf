"""Read-only P05 verification of a full save with a last-page quarter turn and optional crop.

Both inputs must use 64-bit-offset xref streams. Check every page's drawing
commands and image layout, then hash selected full raw RGB streams in chunks.
This is a fixture verifier, not a validator for arbitrary customer documents.
"""

import argparse
import hashlib
import json
import os
import re
import struct
from io import BufferedReader, BytesIO
from pathlib import Path

from pypdf import PdfReader
from pypdf.generic import read_object

WIDTH, HEIGHT = 1536, 1920
IMAGE_BYTES = WIDTH * HEIGHT * 3
ROW = struct.Struct(">BQH")
BLOCK = 256 * 1024
THRESHOLDS = (1 << 32, 10_000_000_000)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class BoundedReader(BufferedReader):
    """Block whole-file repair reads and accidental pypdf image materialisation."""

    def read(self, size=-1):
        require(0 <= size <= BLOCK, f"Unexpected read size {size}")
        return super().read(size)

    def readline(self, size=-1):
        return super().readline(BLOCK if size < 0 else min(size, BLOCK))


def xref_offsets(stream, reader, count):
    stream.seek(-128, 2)
    tail = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*\Z", stream.read(128))
    require(tail, "Missing final startxref")
    at = int(tail[1])
    stream.seek(at)
    head = re.match(rb"(\d+)\s+0\s+obj\b", stream.read(32))
    require(head, "startxref must address an indirect xref stream")
    number = int(head[1])
    # A full rewrite can retain the former xref object as a free entry.
    first_unused = 4 + 3 * count
    require(number in (first_unused, first_unused + 1), "Unexpected xref object number")
    xref = reader.get_object(number)
    size = number + 1
    require(
        xref["/Type"] == "/XRef"
        and xref["/Size"] == size
        and xref.get("/Index", [0, size]) == [0, size]
        and xref["/W"] == [1, 8, 2]
        and xref.raw_get("/Root").idnum == 1
        and not {"/Prev", "/XRefStm", "/Encrypt"}.intersection(xref),
        "Expected one standalone 64-bit xref stream",
    )
    rows = xref.get_data()
    require(len(rows) == size * ROW.size, "Invalid xref payload length")
    offsets = {}
    free = {}
    previous = 0
    for obj, (kind, offset, gen) in enumerate(ROW.iter_unpack(rows)):
        if obj == 0 or first_unused <= obj < number:
            require(kind == 0 and (obj or gen == 65535), f"Bad free row {obj}")
            free[obj] = offset
            continue
        require(kind == 1 and gen == 0 and previous < offset <= at, f"Bad xref row {obj}")
        stream.seek(offset)
        require(
            re.match(rb"%d\s+0\s+obj\b" % obj, stream.read(32)),
            f"Object {obj} does not start at {offset}",
        )
        offsets[obj] = previous = offset
    require(
        free == ({0: 0} if number == first_unused else {0: first_unused, first_unused: 0}),
        "Unexpected xref free list",
    )
    require(offsets[number] == at and reader.xref == {0: offsets}, "xref interpretation mismatch")
    return offsets


def image_start(stream, start, stop, page_no):
    stream.seek(start)
    header = stream.read(512)
    sep = re.search(rb"\bstream\r?\n", header)
    require(sep, f"Missing image stream on page {page_no}")
    fields = read_object(BytesIO(header[header.index(b"<<") : sep.start()]), None)
    require(
        fields
        == {
            "/Type": "/XObject",
            "/Subtype": "/Image",
            "/Width": WIDTH,
            "/Height": HEIGHT,
            "/ColorSpace": "/DeviceRGB",
            "/BitsPerComponent": 8,
            "/Length": IMAGE_BYTES,
        },
        f"Changed image attributes on page {page_no}",
    )
    data = start + sep.end()
    stream.seek(data + IMAGE_BYTES)
    require(
        stream.read(stop - stream.tell()).split() == [b"endstream", b"endobj"],
        f"Invalid image extent on page {page_no}",
    )
    code = (page_no - 1) * 719 % 1280
    expected = bytes((24 + 14 * (code % 16), 24 + 14 * (code // 16 % 16), 30 + 48 * (code // 256)))
    stream.seek(data + 3 * ((HEIGHT // 2) * WIDTH + WIDTH // 2))
    require(stream.read(3) == expected, f"Changed centre marker on page {page_no}")
    return data


def inspect(stream, count, edited, *, crop=False):
    size = stream.seek(0, 2)
    require(size >= count * IMAGE_BYTES, "File too short for P05 image data")
    stream.seek(0)
    reader = PdfReader(stream, strict=True)
    require(reader.pdf_header == "%PDF-1.7", "Unexpected P05 version")
    offsets = xref_offsets(stream, reader, count)
    require(len(reader.pages) == count, "Unexpected page count")
    starts = {}
    for n, page in enumerate(reader.pages, 1):
        image = 3 + n * 3
        rotation = 90 if edited and n == count else 0
        resources = page["/Resources"]
        box = [72, 72, 432, 576] if edited and crop and n == count else [0, 0, 576, 720]
        require(
            page.indirect_reference.idnum == image - 2
            and page.raw_get("/Contents").idnum == image - 1
            and resources["/XObject"].raw_get("/Im0").idnum == image
            and resources["/Font"]["/F1"]["/BaseFont"] == "/Helvetica-Bold"
            and list(page.mediabox) == [0, 0, 576, 720]
            and list(page.cropbox) == box
            and page.get("/Rotate", 0) == rotation
            and page.get("/UserUnit", 1) == 1
            and "/Annots" not in page,
            f"Unexpected geometry, rotation or references on page {n}",
        )
        # extract_text() may resolve /Im0. Compare every operator and label directly.
        expected = (
            f"q 576 0 0 720 0 0 cm /Im0 Do Q\nBT /F1 22 Tf 36 660 Td (Field report ID{n:06d}) Tj ET"
        ).encode("ascii")
        require(page["/Contents"].get_data() == expected, f"Changed content on page {n}")
        stop = offsets[image + 1] if n < count else offsets[max(offsets)]
        starts[n] = image_start(stream, offsets[image], stop, n)
    at = offsets[max(offsets)]
    summary = {
        "bytes": size,
        "xref": at,
        "in_use": len(offsets),
        "objects_at_or_above_10b": sum(value >= THRESHOLDS[-1] for value in offsets.values()),
    }
    return starts, summary


def digest(stream, start):
    stream.seek(start)
    result = hashlib.sha256()
    remaining = IMAGE_BYTES
    while remaining:
        data = stream.read(min(remaining, BLOCK))
        require(data, f"Truncated image at byte {start}")
        result.update(data)
        remaining -= len(data)
    return result.hexdigest()


def stamp(stream):
    stat = os.fstat(stream.fileno())
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def verify_dense_copy(source, output, count=1280, *, all_images=False, crop=False):
    """Return a JSON-serializable comparison. Page numbers are one-based."""
    require(type(count) is int and 1 <= count <= 1280, "Invalid fixture page count")
    samples = set(range(1, count + 1)) if all_images else {1, count // 2 + 1, count}
    hashes = {}
    with (
        BoundedReader(Path(source).open("rb", buffering=0)) as original,
        BoundedReader(Path(output).open("rb", buffering=0)) as copy,
    ):
        initial = stamp(original), stamp(copy)
        require(initial[0][:2] != initial[1][:2], "Expected distinct files")
        before, source_info = inspect(original, count, False)
        after, output_info = inspect(copy, count, True, crop=crop)
        for starts in (before, after):
            for threshold in THRESHOLDS:
                above = next((n for n, data in starts.items() if data >= threshold), None)
                if above is not None:
                    samples.update((above - 1, above))
        for n in sorted(samples):
            checksum = digest(original, before[n])
            require(checksum == digest(copy, after[n]), f"Changed image bytes on page {n}")
            hashes[n] = {"original": before[n], "saved": after[n], "sha256": checksum}
        require(initial == (stamp(original), stamp(copy)), "File changed during verification")
    return {
        "pages": count,
        "rotated_clockwise_90": count,
        **({"last_crop_box": [72, 72, 432, 576]} if crop else {}),
        "source": source_info,
        "output": output_info,
        "image_samples": hashes,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=1280)
    parser.add_argument("--all-images", action="store_true", help="Hash every full RGB plane twice")
    args = parser.parse_args()
    print(
        json.dumps(
            verify_dense_copy(args.source, args.output, args.count, all_images=args.all_images),
            indent=2,
        )
    )
