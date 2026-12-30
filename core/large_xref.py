"""Emit 64-bit cross-references for exceptionally large *staged* MuPDF copies.

Only accepts the pinned writer's single classic full-save section. Never run
on an input file or on an incremental, encrypted or linearized output. A
failure leaves an unpublished staging file for the caller to roll back.
"""

import os
import re
import struct
from tempfile import SpooledTemporaryFile

LIMIT = 10_000_000_000
_ROW = struct.Struct(">BQH")
_RECORD = re.compile(rb"([0-9]{10,19}) ([0-9]{5}) ([nf]) \n")
_STRING = rb"(?:<[A-Fa-f0-9]*>|\((?:[^()\\]|\\.)*+\))"
_TRAILER = re.compile(
    rb"\ntrailer\n<</Size ([0-9]+)"
    rb"((?:/Info ([0-9]+) ([0-9]+) R)?/Root ([0-9]+) ([0-9]+) R"
    rb"(?:/ID\[" + _STRING + _STRING + rb"\])?)>>"
    rb"\nstartxref\n([0-9]+)\n%%EOF\n",
    re.DOTALL,
)


def _check(ok):
    if not ok:
        raise ValueError("Cannot verify the large PDF cross-reference table. No copy was saved.")


def _guard(cancel):
    if cancel.is_set():
        raise InterruptedError("Save cancelled.")


def _write(file, block):
    if file.write(block) != len(block):
        raise OSError("Incomplete large PDF write.")


def _rows(file, table, start, count, cancel):
    """Accept only full, ascending, ordinary objects and free records."""
    previous = 0
    next_free = 0
    for index in range(count):
        if index % 1024 == 0:
            _guard(cancel)
        match = _RECORD.fullmatch(file.readline(32))
        _check(match)
        field, generation, kind = match.groups()
        number, generation = int(field), int(generation)
        _check(generation <= 65535 and field == b"%010d" % number)
        if kind == b"n":
            _check(index and previous < number < start)
            previous = number
        else:
            _check(index == next_free and number < count and (index or generation == 65535))
            next_free = number
        _write(table, _ROW.pack(kind == b"n", number, generation))
    _check(next_free == 0)
    _write(table, _ROW.pack(1, start, 0))


def _headers(file, table, count, cancel):
    """Confirm every ordinary reference before replacing the staging tail."""
    table.seek(0)
    for index in range(count):
        if index % 256 == 0:
            _guard(cancel)
        kind, offset, generation = _ROW.unpack(table.read(_ROW.size))
        if kind == 1:
            file.seek(offset)
            expected = b"%d %d obj\n" % (index, generation)
            _check(file.read(len(expected)) == expected)


def _references(table, start, count, tail):
    """Keep generated Root, Info and ID values byte for byte, without /Prev."""
    match = _TRAILER.fullmatch(tail)
    _check(match)
    size, values, info, info_gen, root, root_gen, location = match.groups()
    _check(int(size) == count and int(location) == start)
    for ref, gen in ((info, info_gen), (root, root_gen)):
        if ref is not None:
            _check(0 < int(ref) < count)
            table.seek(int(ref) * _ROW.size)
            kind, _, generation = _ROW.unpack(table.read(_ROW.size))
            _check(kind == 1 and generation == int(gen))
    return values


def finalize(file, cancel, *, threshold=LIMIT):
    """Check generated output size. At large offsets replace only its index."""
    _guard(cancel)
    length = file.seek(0, os.SEEK_END)
    if length < threshold:
        return
    file.seek(max(0, length - 80))
    mark = re.search(rb"\nstartxref\n([0-9]{1,19})\n%%EOF\n\Z", file.read(80))
    _check(mark)
    start = int(mark[1])
    _check(0 < start < length)
    # Every ordinary object precedes the table. No offset can overflow yet.
    if start < threshold:
        return
    file.seek(0)
    if not re.fullmatch(rb"%PDF-(?:1\.[5-7]|2\.0)", file.read(8)):
        raise ValueError("Saving this large document requires PDF 1.5 or newer.")
    file.seek(start)
    _check(file.readline(8) == b"xref\n")
    header = re.fullmatch(rb"0 ([1-9][0-9]{0,8})\n", file.readline(32))
    _check(header)
    count = int(header[1])
    _check(1 < count <= (length - file.tell()) // 20)
    with SpooledTemporaryFile(max_size=4 * 1024**2) as table:
        _rows(file, table, start, count, cancel)
        _check(0 < length - file.tell() <= 65_536)
        values = _references(table, start, count, file.read(65_536))
        _headers(file, table, count, cancel)
        _guard(cancel)
        # Index itself is a new generation-zero object at the old table offset.
        file.seek(start)
        _write(
            file,
            b"%d 0 obj\n<</Type/XRef/Size %d/W[1 8 2]/Length %d"
            % (count, count + 1, (count + 1) * _ROW.size)
            + values
            + b">>\nstream\n",
        )
        table.seek(0)
        while block := table.read(128 * 1024):
            _guard(cancel)
            _write(file, block)
        _write(file, b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % start)
        file.truncate()
        file.flush()
        _guard(cancel)


def finalize_path(path, cancel):
    """Use the same check before publishing a generated PDF from a path writer."""
    if path.stat().st_size >= LIMIT:
        with path.open("r+b") as file:
            finalize(file, cancel)
