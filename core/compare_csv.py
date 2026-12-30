"""Export one reviewed status per page number, without PDF text or filenames."""

import csv
from io import StringIO
from pathlib import Path

from .compare import _STALE, _codes, _pair, _valid_stamp
from .compare_pin import digest, pins
from .engine import guard
from .storage import publish_export

_HEADER = ["Working page", "File on disk page", "Screen comparison (maximum edge 1536 px)"]
_FINDING = {
    "=": "No visible difference at checked resolution",
    "R": "Looks alike but pairing is uncertain",
    "D": "Appearance differs",
    "G": "Page size or rotation differs",
    "W": "Working page only",
    "S": "File on disk page only",
    "X": "Not checked",
}


def _rows(codes, cancel, align, pin=None):
    title = "Suggested alignment" if align else ""
    manual = pins(pin)
    if manual and not align:
        raise ValueError(_STALE)
    label_pairs = len(manual) > 1
    if label_pairs:
        # Keep the header bounded even with 32 pairs near the page limit.
        title += f" ({len(manual)} manual pairs marked below)"
    elif manual:
        i, j = manual[0]
        title += f" (manual pair: working page {i + 1} with disk page {j + 1})"
    yield [*_HEADER[:2], title + " - " + _HEADER[2]] if align else _HEADER
    findings = (
        dict(_FINDING, W="Unpaired working page", S="Unpaired disk page") if align else _FINDING
    )
    working = selected = 0
    matched = 0
    for index, code in enumerate(codes):
        if not index % 512:
            guard(cancel)
        working += not align or code != "S"
        selected += not align or code != "W"
        finding = findings[code]
        if (
            matched < len(manual)
            and code not in "SW"
            and (working - 1, selected - 1) == manual[matched]
        ):
            matched += 1
            if label_pairs:
                finding = "Manual pair - " + finding
        yield [
            str(working) if code != "S" else "",
            str(selected) if code != "W" else "",
            finding,
        ]
    if matched != len(manual):
        raise ValueError(_STALE)


def _write(stream, codes, cancel, align=False, pin=None):
    with StringIO(newline="") as buf:
        writer = csv.writer(buf)
        for row in _rows(codes, cancel, align, pin):
            writer.writerow(row)
            if buf.tell() >= 65536:
                stream.write(buf.getvalue().encode("ascii"))
                buf.seek(0)
                buf.truncate()
        stream.write(buf.getvalue().encode("ascii"))


def _check(stream, codes, cancel, align=False, pin=None):
    stream.flush()
    stream.seek(0)
    lines = (line.decode("ascii") for line in iter(lambda: stream.readline(512), b""))
    reader = csv.reader(lines, strict=True)
    for row in _rows(codes, cancel, align, pin):
        if next(reader, None) != row:
            raise ValueError("The comparison CSV did not match the report.")
    if next(reader, None) is not None:
        raise ValueError("The comparison CSV contains unexpected data.")


def save(
    session, cancel, progress, *, revision, path, stamp, expected, target, align=False, pin=None
):
    """Rescan the same pair while locked and verify every staged status before publication."""
    if not isinstance(target, (str, Path)) or Path(target).suffix.lower() != ".csv":
        raise ValueError("Choose a new filename ending in .csv.")
    if not _valid_stamp(stamp) or type(expected) is not str or len(expected) != 64:
        raise ValueError(_STALE)
    with _pair(session, revision, path, cancel, stamp) as (left, right, _, verify):
        with publish_export(target, verify) as stream:
            codes = _codes(session, left, right, revision, cancel, progress, align, pin)
            verify()
            if digest(codes, pin) != expected:
                raise ValueError(_STALE)
            options = {} if pin is None else dict(pin=pin)
            _write(stream, codes, cancel, align, **options)
            _check(stream, codes, cancel, align, **options)
    return dict(rows=len(codes))
