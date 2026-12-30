"""One bounded, fully quoted UTF-8 table. Import every column as text.

CSV carries no cell types. Refuse ambiguous leading characters rather than
changing the source values or relying on a spreadsheet's default conversions.
"""

import csv
from codecs import BOM_UTF8
from io import StringIO
from unicodedata import category, normalize

from . import xlsx
from .engine import guard

# Worst case: every UTF-8 byte is a doubled quote, plus quotes and separators.
_MAX_BYTES = len(BOM_UTF8) + 2 * 128 * 1024 + 3 * 900 + 256
_FAILED = "The CSV file did not pass verification."


def _risky(value):
    for char in value:
        if char in "\t\n\r":
            return True
        if char.isspace() or not char.isprintable() or category(char).startswith("M"):
            continue
        # Examine compatibility punctuation one character at a time. Skip
        # quote and array markers, blank braille and Hangul fillers. The
        # stored cell itself is never normalized, prefixed or trimmed.
        first = normalize("NFKC", char)[0]
        if first in " '\"{\u2800\u115f\u1160":
            continue
        return first in "=+-@−±"
    return False


def issue(rows):
    """Return the first ambiguous cell in a valid rectangular table, or ''."""
    xlsx.validate(rows)
    for i, row in enumerate(rows, 1):
        for j, value in enumerate(row, 1):
            if _risky(value):
                return xlsx._address(i, j)
    return ""


def _check(rows, cancel):
    guard(cancel)
    if cell := issue(rows):
        raise ValueError(f"Cell {cell} could be read as a formula. Choose XLSX to keep the text.")
    guard(cancel)


def write(stream, rows, cancel):
    """Write once to a borrowed binary stream after checking the encoded bytes."""
    _check(rows, cancel)
    buffer = StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    for row in rows:
        guard(cancel)
        writer.writerow(row)
    data = BOM_UTF8 + buffer.getvalue().encode("utf-8")
    verify(data, rows, cancel)
    guard(cancel)
    if stream.write(data) != len(data):
        raise OSError("Could not write the complete CSV file.")
    guard(cancel)


def verify(data, rows, cancel):
    """Check both parsed values and the precise framing of each staged record."""
    _check(rows, cancel)
    if type(data) is not bytes or len(data) > _MAX_BYTES or not data.startswith(BOM_UTF8):
        raise ValueError(_FAILED)
    try:
        text = data[len(BOM_UTF8) :].decode("utf-8")
        reader = csv.reader(StringIO(text, newline=""), strict=True)
        offset = 0
        for row in rows:
            guard(cancel)
            # Even strict CSV readers accept unquoted fields and lone LF.
            record = '"' + '","'.join(cell.replace('"', '""') for cell in row) + '"\r\n'
            if not text.startswith(record, offset) or next(reader, None) != list(row):
                raise ValueError(_FAILED)
            offset += len(record)
        if offset != len(text) or next(reader, None) is not None:
            raise ValueError(_FAILED)
    except (UnicodeDecodeError, csv.Error):
        raise ValueError(_FAILED) from None
    guard(cancel)
