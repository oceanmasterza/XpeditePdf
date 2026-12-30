"""Independent reference checks for the classic-table to PDF xref-stream conversion."""

import os
import re
import struct
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from pypdf.generic import read_object

from core.large_xref import finalize

PRINTABLE = b"0123456789abcdef"
ESCAPED = b"ID(1)\\]>>/Size 4"
BINARY = bytes.fromhex("000a28ff29255c019cfffe007f7f3c3e")
OFFSET = 10_000_000_000


def classic(version=b"1.7", ids=None, metadata=True):
    """A full writer output with free objects, distinct drawings and one rotated page."""
    with pdf.open() as doc:
        doc.new_page().insert_text((52, 68), "Discarded")
        for index in range(2):
            page = doc.new_page(width=315 + index * 30, height=180)
            page.insert_text((35, 45), f"Harbour map {index + 1}", fontsize=18)
            page.draw_rect((23, 68, 94 + 90 * index, 136), fill=(0.3, 0.8, 0.7))
        page.set_rotation(90)
        doc.delete_page(0)
        if metadata:
            doc.set_metadata({"title": "Atlas (North)", "author": "A. Rivera"})
        if ids is not None:
            doc.xref_set_key(-1, "ID", "[<%s><%s>]" % (ids[0].hex(), ids[1].hex()))
        data = doc.tobytes(garbage=1, no_new_id=True)
    return b"%PDF-" + version + data[8:]


def startxref(raw):
    match = re.search(rb"\nstartxref\n(\d+)\n%%EOF\n\Z", raw)
    assert match
    return int(match[1])


def rows(raw):
    start = startxref(raw)
    section = raw[start : raw.index(b"\ntrailer\n", start)]
    marker, header, *records = section.splitlines()
    assert marker == b"xref" and header == b"0 %d" % len(records)
    fields = [row.split() for row in records]
    assert any(row[2] == b"f" for row in fields[1:])
    return [(int(kind == b"n"), int(field), int(gen)) for field, gen, kind in fields]


def inspect_table(source, result, shift=0, split=0):
    """Decode all records independently, including object 0 and the new object itself."""
    start = startxref(source)
    assert result[:start] == source[:start]
    assert startxref(result) == start + shift
    original = rows(source)
    trailer = BytesIO(result[start:])
    assert trailer.readline().split() == [str(len(original)).encode(), b"0", b"obj"]
    # The xref object has a direct Length, so no large-file seeks are needed.
    document = PdfReader(BytesIO(source), strict=True)
    stream = read_object(trailer, document)
    assert stream["/Type"] == "/XRef"
    assert list(stream["/W"]) == [1, 8, 2]
    assert stream["/Size"] == len(original) + 1
    assert stream.get("/Index", [0, len(original) + 1]) == [0, len(original) + 1]
    assert "/Prev" not in stream and "/XRefStm" not in stream
    for name in ("/Root", "/Info"):
        if name not in document.trailer:
            assert name not in stream
            continue
        old, new = document.trailer.raw_get(name), stream.raw_get(name)
        assert (new.idnum, new.generation) == (old.idnum, old.generation)
    expected = [(kind, n + shift if kind and n >= split else n, gen) for kind, n, gen in original]
    expected.append((1, start + shift, 0))
    assert list(struct.iter_unpack(">BQH", stream.get_data())) == expected


def pages(raw, version, ids, metadata):
    reader = PdfReader(BytesIO(raw), strict=True)
    assert reader.pdf_header == "%PDF-" + version.decode()
    assert not reader.is_encrypted
    assert tuple(v.original_bytes for v in reader.trailer.get("/ID", ())) == (ids or ())
    if metadata:
        assert reader.metadata.title == "Atlas (North)" and reader.metadata.author == "A. Rivera"
    else:
        assert "/Info" not in reader.trailer
    rendered = []
    with pdfium.PdfDocument(raw) as doc:
        assert doc.get_version() == int(version.replace(b".", b""))
        assert len(reader.pages) == len(doc) == 2
        for i, page in enumerate(reader.pages):
            assert page.extract_text().strip() == f"Harbour map {i + 1}"
            assert page.rotation == 90 * i
            bitmap = doc[i].render(scale=2).to_pil().convert("RGB")
            assert bitmap.getextrema()[0][0] < 128
            rendered.append((bitmap.size, bitmap.tobytes()))
    return rendered


@pytest.mark.parametrize(
    "version,ids,metadata,position",
    [
        (b"1.5", None, False, 0),
        (b"1.7", (PRINTABLE, PRINTABLE[::-1]), True, 31),
        (b"1.7", (ESCAPED, BINARY), False, -1),
        (b"1.7", (BINARY, BINARY[::-1]), True, 10),
    ],
)
def test_rewrite_keeps_identity_objects_offsets_and_pixels(version, ids, metadata, position):
    original = classic(version, ids, metadata)
    expected = pages(original, version, ids, metadata)
    stream = BytesIO(original)
    stream.seek(len(original) if position < 0 else position)
    finalize(stream, Event(), threshold=1)
    result = stream.getvalue()
    inspect_table(original, result)
    assert pages(result, version, ids, metadata) == expected


def test_default_and_small_offsets_leave_every_byte_intact():
    original = classic(b"1.4")
    stream = BytesIO(original)
    stream.seek(40)
    finalize(stream, Event())
    assert stream.getvalue() == original
    # The tail crosses the threshold but all object offsets still fit.
    finalize(stream, Event(), threshold=startxref(original) + 1)
    assert stream.getvalue() == original
    with pytest.raises(ValueError):
        finalize(stream, Event(), threshold=1)
    assert stream.getvalue() == original


class HighOffsets(BytesIO):
    """Omit a 10 GB gap between objects. Store only the bytes used.

    Allow access to the header and the high body. Reject any absolute seek
    into the omitted gap before passing it to BytesIO, including for writes.
    """

    def __init__(self, source):
        ordinary = [field for kind, field, _ in rows(source) if kind]
        self.first = ordinary[len(ordinary) // 2]
        self.start = startxref(source)
        prefix = source[: self.start]
        trailer = source[source.index(b"\ntrailer\n", self.start) :]
        trailer = trailer.replace(
            b"startxref\n%d" % self.start, b"startxref\n%d" % (self.start + OFFSET)
        )
        records = [
            b"%010d %05d %s \n"
            % (
                field + OFFSET if kind and field >= self.first else field,
                gen,
                b"n" if kind else b"f",
            )
            for kind, field, gen in rows(source)
        ]
        super().__init__(prefix + b"xref\n0 %d\n" % len(records) + b"".join(records) + trailer)

    def tell(self):
        position = super().tell()
        return position if position < self.first else position + OFFSET

    def seek(self, offset, whence=os.SEEK_SET):
        if whence == os.SEEK_SET and offset >= self.first:
            assert offset >= self.first + OFFSET, "Seek into omitted gap"
            offset -= OFFSET
        assert abs(offset) < 65_536
        super().seek(offset, whence)
        return self.tell()

    def write(self, data):
        assert self.tell() >= self.start + OFFSET
        return super().write(data)

    def truncate(self, size=None):
        if size is not None:
            assert self.start + OFFSET <= size < OFFSET + 65_536
            size -= OFFSET
        return super().truncate(size) + OFFSET


def test_default_threshold_keeps_mixed_offsets_beyond_ten_gb_without_a_large_file():
    source = classic(ids=(ESCAPED, BINARY))
    stream = HighOffsets(source)
    assert stream.seek(0, os.SEEK_END) > OFFSET
    assert len(stream.getvalue()) < 4096
    finalize(stream, Event())
    inspect_table(source, stream.getvalue(), OFFSET, stream.first)


@pytest.mark.parametrize(
    "fault", ["unsorted", "beyond", "padded", "free", "free-root", "shift", "chain"]
)
def test_invalid_offsets_and_references_are_rejected_before_writing(fault):
    original = classic()
    records = rows(original)
    start = startxref(original)
    live = [n for kind, n, gen in records if kind]
    free = next(i for i, (kind, _, _) in enumerate(records) if i and not kind)
    old, new = {
        "shift": (b"%010d 00000 n" % live[0], b"%010d 00000 n" % (live[0] + 1)),
        "chain": (b"%010d 65535 f" % records[0][1], b"0000000000 65535 f"),
        "unsorted": (b"%010d 00000 n" % live[1], b"%010d 00000 n" % live[0]),
        "beyond": (b"%010d 00000 n" % live[-1], b"%010d 00000 n" % start),
        "padded": (b"%010d 00000 n" % live[0], b"%011d 00000 n" % live[0]),
        "free": (b"%010d 65535 f" % records[0][1], b"%010d 65535 f" % len(records)),
        "free-root": (b"/Root 1 0 R", b"/Root %d %d R" % (free, records[free][2])),
    }[fault]
    assert old in original[start:]
    data = original[:start] + original[start:].replace(old, new, 1)
    stream = BytesIO(data)
    with pytest.raises(ValueError):
        finalize(stream, Event(), threshold=1)
    assert stream.getvalue() == data


@pytest.mark.parametrize(
    "replace,with_bytes",
    [
        (b"xref\n0 ", b"xref\n1 "),
        (b"65535 f \n", b"00000 f \n"),
        (b"00000 n \n", b"00000 ? \n"),
        (b"00000 n \n", b"99999 n \n"),
        (b"/Size ", b"/Size 9"),
        (b"/Root 1 0 R", b"/Root 0 0 R"),
        (b"/Root 1 0 R", b"/Root 1 1 R"),
        (b"/Root 1 0 R", b"/Root 1 0 R/Prev 12"),
        (b"/Root 1 0 R", b"/Root 1 0 R/XRefStm 42"),
        (b"/Root 1 0 R", b"/Root 1 0 R/Encrypt 2 0 R"),
        (b"/Root 1 0 R", b"/Root 1 0 R/Foreign 42"),
        (b"/Root 1 0 R", b"/Root 1 0 R/ID[(incomplete)]"),
        (b"startxref\n", b"startxref\n9"),
        (b"%%EOF\n", b""),
    ],
)
def test_unknown_or_inconsistent_writer_structure_is_rejected(replace, with_bytes):
    source = classic()
    start = startxref(source)
    assert replace in source[start:]
    malformed = source[:start] + source[start:].replace(replace, with_bytes, 1)
    stream = BytesIO(malformed)
    with pytest.raises(ValueError):
        finalize(stream, Event(), threshold=1)
    assert stream.getvalue() == malformed


def test_cancel_before_publication_and_short_writes_fail():
    original = classic()
    flag = Event()
    flag.set()
    stream = BytesIO(original)
    with pytest.raises(InterruptedError):
        finalize(stream, flag, threshold=1)
    assert stream.getvalue() == original

    class Partial(BytesIO):
        def write(self, data):
            return super().write(data[:-1])

    with pytest.raises(OSError):
        finalize(Partial(original), Event(), threshold=1)


def test_cancel_during_rewrite_aborts_only_the_staging_tail():
    original = classic()
    flag = Event()

    class CancelAfterHeader(BytesIO):
        def write(self, data):
            result = super().write(data)
            flag.set()
            return result

    stream = CancelAfterHeader(original)
    with pytest.raises(InterruptedError):
        finalize(stream, flag, threshold=1)
    assert flag.is_set()
    start = startxref(original)
    assert stream.getvalue()[:start] == original[:start]
