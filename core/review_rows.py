"""Page-review transport shared with the desktop. Keep PDF imports worker-only.

Each little-endian pair holds a zero-based page and either the earlier page it
resembles or one of the negative blank-page codes. Offsets count rows, not bytes.
Only a successful terminal response commits the batch sequence.
"""

import base64
import struct

MAX_ROWS = 1_000_000
BATCH = 4096
PAIR = struct.Struct("<Ii")
EMPTY = -1
WHITE = -2


class _Packed:
    """One fixed allocation of at most eight bytes per page, capped at 8 MB."""

    def __init__(self, total):
        self.data = bytearray(min(total, MAX_ROWS) * PAIR.size)
        self.count = 0

    def __len__(self):
        return self.count

    def append(self, row):
        page, kind, first = row
        if kind == "empty":
            first = EMPTY
        elif kind == "white":
            first = WHITE
        elif kind != "repeat" or not 0 <= first < page:
            raise ValueError("Invalid page review result.")
        PAIR.pack_into(self.data, self.count * PAIR.size, page, first)
        self.count += 1


def collect(send, session, cancel, progress, *, revision):
    """Scan once, then send bounded batches without retaining the comparison map."""
    from .engine import guard
    from .page_review import _check, _scan

    guard(cancel)
    doc = session.doc
    rows = _Packed(len(doc))
    summary = _scan(session, cancel, progress, revision=revision, rows=rows, limit=MAX_ROWS)
    data = memoryview(rows.data)[: len(rows) * PAIR.size]
    for offset in range(0, len(rows), BATCH):
        guard(cancel)
        chunk = data[offset * PAIR.size : (offset + BATCH) * PAIR.size]
        send(dict(review_rows=base64.b64encode(chunk).decode("ascii"), offset=offset))
    _check(session, doc, revision, cancel)
    guard(cancel)
    return dict(summary, review_count=len(rows))
