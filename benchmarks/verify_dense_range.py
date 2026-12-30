"""Independent, bounded checks for a range copied from the generated P05 survey.

Only accept this fixture and uncompressed RGB pages. Validate exact operators
without rendering, and never ask pypdf to materialise an image stream.
"""

import re
from contextlib import closing

from pypdf import PdfReader
from pypdf.generic import IndirectObject

from benchmarks.dense import PAGE_COUNT
from benchmarks.verify_dense_copy import (
    IMAGE_BYTES,
    BoundedReader,
    digest,
    image_start,
    inspect,
    require,
    stamp,
)


def _classic(stream, reader):
    """Compare the ordinary MuPDF table with pypdf and each object header."""
    stream.seek(-128, 2)
    end = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*\Z", stream.read(128))
    require(end, "Missing final startxref")
    at = int(end[1])
    stream.seek(at)
    require(stream.readline(16).strip() == b"xref", "Expected a classic table")
    size = reader.trailer["/Size"]
    require(1 < size < 10_000, "Unexpected object count")
    require(stream.readline(32).split() == [b"0", str(size).encode()], "Unexpected subsection")
    require(not {"/Prev", "/XRefStm", "/Encrypt"}.intersection(reader.trailer), "Extra trailer")
    offsets = {}
    free = 0
    for ref in range(size):
        row = re.fullmatch(rb"([0-9]{10}) ([0-9]{5}) ([nf]) (?:\n|\r)", stream.read(20))
        require(row, f"Bad table entry {ref}")
        if row[3] == b"f":
            require(ref == free, "Unexpected free object")
            require(row[2] == (b"00001" if ref else b"65535"), "Bad free generation")
            free = int(row[1])
            require(not free or ref < free < size, "Invalid free object chain")
            require(reader.xref_free_entry[int(row[2])][ref], "Free row disagrees with pypdf")
            continue
        position = int(row[1])
        require(ref and 0 < position < at and row[2] == b"00000", f"Invalid object {ref}")
        offsets[ref] = position
    require(not free, "Unterminated free object chain")
    require(stream.read(16).lstrip().startswith(b"trailer"), "No trailer after table")
    require(reader.xref[0] == offsets, "xref disagrees with pypdf")
    for ref, offset in offsets.items():
        stream.seek(offset)
        require(re.match(rb"%d\s+0\s+obj\b" % ref, stream.read(32)), f"Bad header {ref}")
    return at, offsets


def _output(stream, first, last):
    length = stream.seek(0, 2)
    require(length >= (last - first) * IMAGE_BYTES, "Output too short")
    stream.seek(0)
    starts = {}
    refs = set()
    with closing(PdfReader(stream, strict=True)) as reader:
        require(reader.pdf_header == "%PDF-1.7", "Unexpected output version")
        at, offsets = _classic(stream, reader)
        ordered = sorted(offsets.values())
        following = dict(zip(ordered, ordered[1:] + [at], strict=True))
        require(len(reader.pages) == last - first, "Unexpected page count")
        catalog = reader.trailer.raw_get("/Root")
        refs.add(catalog.idnum)
        for n, page in enumerate(reader.pages, first + 1):
            refs.add(page.indirect_reference.idnum)
            parent = page.raw_get("/Parent")
            while parent.idnum not in refs:
                refs.add(parent.idnum)
                branch = parent.get_object()
                require(branch["/Type"] == "/Pages", f"Invalid page tree {n}")
                if "/Parent" not in branch:
                    break
                parent = branch.raw_get("/Parent")
            resources = page["/Resources"]
            objects = resources["/XObject"]
            fonts = resources["/Font"]
            require(
                set(objects) == {"/Im0"}
                and set(fonts) == {"/F1"}
                and fonts["/F1"]["/BaseFont"] == "/Helvetica-Bold"
                and list(page.mediabox) == list(page.cropbox) == [0, 0, 576, 720]
                and not page.get("/Rotate", 0)
                and page.get("/UserUnit", 1) == 1
                and "/Annots" not in page,
                f"Changed geometry or resources on source page {n}",
            )
            for container, key in (
                (page, "/Resources"),
                (resources, "/XObject"),
                (resources, "/Font"),
                (fonts, "/F1"),
            ):
                item = container.raw_get(key)
                if isinstance(item, IndirectObject):
                    refs.add(item.idnum)
            command = page.raw_get("/Contents")
            expected = (
                f"q 576 0 0 720 0 0 cm /Im0 Do Q\n"
                f"BT /F1 22 Tf 36 660 Td (Field report ID{n:06d}) Tj ET"
            ).encode("ascii")
            require(command.get_object().get_data() == expected, f"Wrong commands on {n}")
            image = objects.raw_get("/Im0").idnum
            require(image not in refs, f"Repeated image on {n}")
            refs.update((image, command.idnum))
            header = offsets[image]
            starts[n] = image_start(stream, header, following[header], n)
        require(refs == set(offsets), "Unaccounted or missing indirect objects")
    info = {
        "bytes": length,
        "xref": at,
        "in_use": len(offsets),
        "highest_object_offset": ordered[-1],
        "objects_at_or_above_2gib": sum(off >= 2**31 for off in ordered),
    }
    return starts, info


def verify_dense_range(source, output, first, last, *, count=PAGE_COUNT):
    """Read [first, last) through independent descriptors while caller holds read locks."""
    require(0 <= first < last <= count <= PAGE_COUNT, "Invalid range")
    with (
        BoundedReader(source.open("rb", buffering=0)) as original,
        BoundedReader(output.open("rb", buffering=0)) as copy,
    ):
        initial = stamp(original), stamp(copy)
        require(initial[0][:2] != initial[1][:2], "Expected independent files")
        before, source_info = inspect(original, count, edited=False)
        after, output_info = _output(copy, first, last)
        hashes = {}
        for n in range(first + 1, last + 1):
            value = digest(original, before[n])
            require(value == digest(copy, after[n]), f"Changed image payload on {n}")
            hashes[n] = {"source": before[n], "output": after[n], "sha256": value}
        require(initial == (stamp(original), stamp(copy)), "Changed file during inspection")
    return {"source": source_info, "output": output_info, "raw_images": hashes}
