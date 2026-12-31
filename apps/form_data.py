"""Strict local JSON exchange for fields already admitted by form review."""

import json
from contextlib import ExitStack
from hashlib import sha256

from core.storage import _protected_staging, publish_export
from core.workspace_store import _absolute, _parents, read_local

FORMAT = "XpeditePdf.form.v1"
LIMIT = 2 * 1024 * 1024


def _layout(rows, pages):
    # A radio group's current location depends on its selected value. Bind to
    # all of its widgets instead so a different selection can round-trip.
    fields = {}
    for row in rows:
        name = row.field.name
        if name in fields:
            raise ValueError("Duplicate field name.")
        fields[name] = (row.limit, list(row.options.items()) if row.options else row.field)
    raw = json.dumps([pages, fields], sort_keys=True, separators=(",", ":")).encode()
    return sha256(raw).hexdigest()


def _validate(rows, values):
    from .checkboxes import draft_problem

    if type(values) is not dict or len(values) != len(rows):
        raise ValueError
    result = []
    for row in rows:
        value = values.get(row.field.name)
        if row.limit:
            if not isinstance(value, str) or draft_problem(row, value):
                raise ValueError
        elif row.options:
            if not isinstance(value, str) or value not in row.options:
                raise ValueError
        elif type(value) is not bool:
            raise ValueError
        result.append(value)
    return result


def encode(rows, pages, values):
    layout = _layout(rows, pages)
    fields = {item.field.name: value for item, value in zip(rows, values, strict=True)}
    _validate(rows, fields)
    data = dict(format=FORMAT, layout=layout, fields=fields)
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if len(raw) > LIMIT:
        raise ValueError
    return raw


def _unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError
    return result


def decode(raw, rows, pages):
    if len(raw) > LIMIT:
        raise ValueError
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError from None
    if (
        type(data) is not dict
        or set(data) != {"format", "layout", "fields"}
        or data["format"] != FORMAT
        or data["layout"] != _layout(rows, pages)
    ):
        raise ValueError
    return _validate(rows, data["fields"])


def _check_path(path):
    if path.suffix.lower() != ".json" or not _absolute(str(path)):
        raise ValueError


def load(path, rows, pages):
    _check_path(path)
    with read_local(path) as stream:
        data = stream.read(LIMIT + 1)
    return decode(data, rows, pages)


def save(path, rows, pages, values, verify):
    _check_path(path)
    raw = encode(rows, pages, values)
    with ExitStack() as stack:
        _parents(stack, path)
        if not _protected_staging(path.parent):
            raise ValueError
        with publish_export(path, verify) as stream:
            stream.write(raw)
