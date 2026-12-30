"""Bounded JSON field batches. Validate large lists on the receiving thread."""

from typing import NamedTuple

from core.worker import FIELD_BATCH, MAX_FORM_CHARS, MAX_FORM_ROWS

KINDS = (
    "Text box",
    "Password",
    "Checkbox",
    "Radio button",
    "Push button",
    "List box",
    "Dropdown",
    "Signature",
    "Unknown",
)
KEYS = {"index", "name", "label", "kind", "read_only", "required", "rect"}


class Field(NamedTuple):
    page: int
    name: str
    label: str
    kind: str
    read_only: bool
    required: bool
    rect: tuple


class Prepared(NamedTuple):
    fields: list
    warnings: list
    last_page: int


def plain(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError
    if not value.isprintable():
        value = "".join(c if c.isprintable() else "�" for c in value)
    return value.strip()


def verified(reply, count):
    if isinstance(reply, Prepared):
        if reply.last_page >= count:
            raise ValueError("Invalid page in field list.")
        return reply.fields, reply.warnings
    fields, messages, _ = _check(reply, count, MAX_FORM_CHARS)
    return fields, messages


def _check(reply, count, budget):
    """Reject malformed lists before passing any labels or coordinates to Qt."""
    if not isinstance(reply, dict) or set(reply) != {"fields", "warnings"}:
        raise ValueError
    items, warnings = reply.get("fields"), reply.get("warnings")
    if not isinstance(items, list) or len(items) > MAX_FORM_ROWS:
        raise ValueError
    if not isinstance(warnings, list) or len(warnings) > 4:
        raise ValueError
    messages = [plain(w, 128) for w in warnings]
    fields = []
    for item in items:
        if not isinstance(item, dict) or item.keys() != KEYS:
            raise ValueError
        index, rect, kind = item["index"], item["rect"], item["kind"]
        if (
            type(index) is not int
            or not 0 <= index < count
            or kind not in KINDS
            or type(item["read_only"]) is not bool
            or type(item["required"]) is not bool
            or not isinstance(rect, list)
            or len(rect) != 4
            or not all(type(n) in (int, float) for n in rect)
            or not 0 <= rect[0] < rect[2] <= 2_000_000
            or not 0 <= rect[1] < rect[3] <= 2_000_000
        ):
            raise ValueError
        name = plain(item["name"], 512)
        alt = plain(item["label"], 128)
        budget -= len(item["name"]) + len(item["label"])
        if budget < 0:
            raise ValueError
        if kind in ("Password", "Signature", "Unknown"):
            alt = ""
        fields.append(
            Field(index, name, alt, kind, item["read_only"], item["required"], tuple(rect))
        )
    return fields, messages, budget


class FieldBatches:
    def __init__(self):
        self.rows = []
        self.remaining = MAX_FORM_CHARS
        self.last_page = -1

    def extend(self, rows):
        if (
            not isinstance(rows, list)
            or not 0 < len(rows) <= FIELD_BATCH
            or len(self.rows) % FIELD_BATCH
            or len(self.rows) + len(rows) > MAX_FORM_ROWS
        ):
            raise ValueError("Unexpected form row batch.")
        fields, _, self.remaining = _check(dict(fields=rows, warnings=[]), 2**31, self.remaining)
        for field in fields:
            if field.page < self.last_page:
                raise ValueError("Fields arrived out of order.")
            self.last_page = field.page
        self.rows.extend(fields)

    def finish(self, reply):
        if (
            not isinstance(reply, dict)
            or set(reply) != {"field_count", "warnings"}
            or type(reply["field_count"]) is not int
            or len(self.rows) <= FIELD_BATCH
            or len(self.rows) != reply["field_count"]
        ):
            raise ValueError("Incomplete form inventory.")
        _, messages, _ = _check(dict(fields=[], warnings=reply["warnings"]), 0, self.remaining)
        return Prepared(self.rows, messages, self.last_page)
