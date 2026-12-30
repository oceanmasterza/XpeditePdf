"""Write the reviewed, filtered PDF marks without source paths or author metadata."""

import json
from hashlib import sha256
from pathlib import Path

_STALE = "The comments changed. Open All comments again."


def _record(row):
    page, subtype, comment = row
    return json.dumps(
        {"page": page + 1, "type": subtype, "comment": comment}, ensure_ascii=False
    ).encode("utf-8")


def fingerprint(rows, indices, check=None, *, authors=None):
    """Bind selected rows to their positions and, when reviewed, their author labels."""
    if authors is not None and len(authors) != len(rows):
        raise ValueError(_STALE)
    digest = sha256()
    for start in range(0, len(indices), 512):
        if check:
            check()
        block = [
            (i, rows[i]) if authors is None else (i, rows[i], authors[i])
            for i in indices[start : start + 512]
        ]
        digest.update(json.dumps(block, ensure_ascii=False).encode("utf-8"))
    return digest.hexdigest()


def _parts(rows, indices, cancel):
    from .engine import guard

    yield b'{"marks":[\n'
    for pos, index in enumerate(indices):
        if pos % 128 == 0:
            guard(cancel)
        if pos:
            yield b",\n"
        yield _record(rows[index])
    yield b"\n]}\n"


def save(session, cancel, progress, *, revision, indices, expected, target, include_authors=False):
    from .engine import guard
    from .mark_review import document_marks
    from .storage import publish_export
    from .worker import MAX_MARK_ROWS

    def verify():
        guard(cancel)
        session.unchanged()
        if type(revision) is not int or revision != session.revision:
            raise ValueError(_STALE)

    verify()
    if not isinstance(target, (str, Path)) or Path(target).suffix.lower() != ".json":
        raise ValueError("Choose a new filename ending in .json.")
    if (
        type(include_authors) is not bool
        or type(indices) is not list
        or not 0 < len(indices) <= MAX_MARK_ROWS
    ):
        raise ValueError(_STALE)
    previous = -1
    for index in indices:
        if type(index) is not int or index <= previous or index >= MAX_MARK_ROWS:
            raise ValueError(_STALE)
        previous = index
    with publish_export(target, verify) as stream:
        review = document_marks(session, cancel, progress, include_authors=include_authors)
        rows = review["rows"]
        authors = review["authors"] if include_authors else None
        if (
            previous >= len(rows)
            or fingerprint(rows, indices, lambda: guard(cancel), authors=authors) != expected
        ):
            raise ValueError(_STALE)
        verify()
        for part in _parts(rows, indices, cancel):
            stream.write(part)
        stream.flush()
        stream.seek(0)
        for part in _parts(rows, indices, cancel):
            if stream.read(len(part)) != part:
                raise ValueError("Could not verify the exported comments.")
        if stream.read(1):
            raise ValueError("Unexpected data after exported comments.")
    return {"rows": len(indices)}
