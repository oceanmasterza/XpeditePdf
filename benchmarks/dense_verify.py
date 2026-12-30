"""Structural checks for the generated P05 fixture, independent of its writer and MuPDF."""

import argparse
import json
import re
from io import BufferedReader, BytesIO
from pathlib import Path

from pypdf import PdfReader
from pypdf.generic import read_object

WIDTH, HEIGHT = 1536, 1920
RGB_BYTES = WIDTH * HEIGHT * 3


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


class MetadataReader(BufferedReader):
    """Refuse whole-file recovery scans or accidental materialisation of image objects."""

    def read(self, size=-1):
        require(0 <= size <= 1 << 20, f"Unexpected read size {size}")
        return super().read(size)

    def readline(self, size=-1):
        return super().readline(min(size, 65536) if size >= 0 else 65536)


def check_image(stream, index, start, stop):
    stream.seek(start)
    head, sep, _ = stream.read(512).partition(b"stream\n")
    require(sep, f"Image stream missing on page {index + 1}")
    data = start + len(head) + len(sep)
    attr = read_object(BytesIO(head[head.index(b"<<") :]), None)
    require(
        attr["/Type"] == "/XObject"
        and attr["/Subtype"] == "/Image"
        and attr["/BitsPerComponent"] == 8
        and attr["/ColorSpace"] == "/DeviceRGB"
        and attr["/Width"] == WIDTH
        and attr["/Height"] == HEIGHT
        and "/Filter" not in attr
        and attr["/Length"] == RGB_BYTES,
        f"Unexpected image on page {index + 1}",
    )
    stream.seek(data + RGB_BYTES)
    require(
        stream.read(stop - stream.tell()).split() == [b"endstream", b"endobj"],
        f"Image boundary mismatch on page {index + 1}",
    )
    code = (719 * index) % 1280
    expected = bytes(
        (24 + 14 * (code % 16), 24 + 14 * ((code // 16) % 16), 30 + 48 * (code // 256))
    )
    stream.seek(data + 3 * ((HEIGHT // 2) * WIDTH + WIDTH // 2))
    require(stream.read(3) == expected, f"Wrong centre pixel on page {index + 1}")
    return expected.hex()


def check_page(page, index):
    obj = 4 + 3 * index
    resources = page["/Resources"]
    require(
        page.indirect_reference.idnum == obj
        and page.raw_get("/Contents").idnum == obj + 1
        and resources["/XObject"].raw_get("/Im0").idnum == obj + 2
        and resources["/Font"]["/F1"]["/BaseFont"] == "/Helvetica-Bold"
        and list(page.mediabox) == [0, 0, 576, 720],
        f"Page references or dimensions differ on page {index + 1}",
    )
    label = f"Field report ID{index + 1:06d}"
    expected = [
        ([], b"q"),
        ([576, 0, 0, 720, 0, 0], b"cm"),
        (["/Im0"], b"Do"),
        ([], b"Q"),
        ([], b"BT"),
        (["/F1", 22], b"Tf"),
        ([36, 660], b"Td"),
        ([label], b"Tj"),
        ([], b"ET"),
    ]
    require(
        page.get_contents().operations == expected,
        f"Page content mismatch on page {index + 1}",
    )


def verify_pdf(path, count=1280):
    """Check this fixture only. Memory scales with object count, never raster size."""
    require(type(count) is int and 1 <= count <= 1280, "Invalid P05 page count")
    final = 4 + 3 * count
    samples = {}
    markers = set()
    first_after = {}
    with MetadataReader(Path(path).open("rb", buffering=0)) as stream:
        size = stream.seek(0, 2)
        require(size >= count * RGB_BYTES, "Truncated P05 file")
        stream.seek(-128, 2)
        tail = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*\Z", stream.read(128))
        require(tail, "Missing final startxref")
        xref_at = int(tail[1])
        reader = PdfReader(stream, strict=True)
        offsets = reader.xref[0]
        require(
            len(reader.pages) == count
            and set(offsets) == set(range(1, final + 1))
            and offsets[final] == xref_at
            and reader.get_object(final)["/W"] == [1, 8, 2],
            "Unexpected P05 page count or cross-reference stream",
        )
        for obj in range(1, final + 1):
            stream.seek(offsets[obj])
            require(
                offsets[obj] > offsets.get(obj - 1, 0)
                and stream.read(32).startswith(f"{obj} 0 obj".encode()),
                f"Bad xref offset for object {obj}",
            )
        for i, page in enumerate(reader.pages):
            check_page(page, i)
            obj = 6 + i * 3
            offset = offsets[obj]
            marker = check_image(stream, i, offset, offsets[obj + 1])
            markers.add(marker)
            for gib in (2, 4, 8, 10):
                if offset >= gib << 30:
                    first_after.setdefault(gib, i + 1)
            if i in (0, count // 2, count - 1) or i + 1 in first_after.values():
                samples[i + 1] = dict(offset=offset, rgb=marker)
        require(len(markers) == count, "Duplicate image markers")
        require(stream.seek(0, 2) == size, "File changed during verification")
    return dict(
        pages=count,
        bytes=size,
        objects=final,
        xref_offset=xref_at,
        unique_markers=len(markers),
        first_image_at_gib=first_after,
        samples=samples,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--count", type=int, default=1280)
    args = parser.parse_args()
    print(json.dumps(verify_pdf(args.pdf, args.count), indent=2))
