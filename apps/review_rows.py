"""Validate review frames off the GUI thread and expose immutable, indexed rows."""

from base64 import b64decode
from dataclasses import dataclass

from core.review_rows import BATCH, EMPTY, MAX_ROWS, PAIR, WHITE

_ENCODED = ((BATCH * PAIR.size + 2) // 3) * 4
_FIELDS = {"total", "revision", "skipped", "extra", "review_count"}


@dataclass(frozen=True, slots=True)
class ReviewRows:
    content: bytes

    def __len__(self):
        return len(self.content) // PAIR.size

    def __getitem__(self, index):
        if not 0 <= index < len(self):
            raise IndexError(index)
        page, first = PAIR.unpack_from(self.content, index * PAIR.size)
        if first == EMPTY:
            return page, "empty", -1
        if first == WHITE:
            return page, "white", -1
        return page, "repeat", first


@dataclass(frozen=True, slots=True)
class PreparedReview:
    total: int
    revision: int
    skipped: int
    extra: int
    rows: ReviewRows


class ReviewBatches:
    def __init__(self):
        self.content = bytearray()
        self.last = -1

    def extend(self, offset, text):
        if (
            type(offset) is not int
            or offset * PAIR.size != len(self.content)
            or offset % BATCH
            or not isinstance(text, str)
            or not 0 < len(text) <= _ENCODED
        ):
            raise ValueError("Invalid page review frame.")
        block = b64decode(text, validate=True)
        if (
            not 0 < len(block) <= BATCH * PAIR.size
            or len(block) % PAIR.size
            or len(block) + len(self.content) > MAX_ROWS * PAIR.size
        ):
            raise ValueError("Invalid page review length.")
        for page, first in PAIR.iter_unpack(block):
            if not self.last < page < 2**31 - 1 or not WHITE <= first < page:
                raise ValueError("Invalid page review order.")
            self.last = page
        self.content.extend(block)

    def finish(self, reply):
        if (
            type(reply) is not dict
            or reply.keys() != _FIELDS
            or not all(type(n) is int and n >= 0 for n in reply.values())
            or not 0 < reply["total"] < 2**31
            or self.last >= reply["total"]
            or reply["review_count"] * PAIR.size != len(self.content)
            or (reply["extra"] and reply["review_count"] != MAX_ROWS)
            or reply["review_count"] + reply["skipped"] + reply["extra"] > reply["total"]
        ):
            raise ValueError("Incomplete page review.")
        return PreparedReview(
            reply["total"],
            reply["revision"],
            reply["skipped"],
            reply["extra"],
            ReviewRows(bytes(self.content)),
        )
