"""Bind an insertion to the inspected PDF and the reviewed page positions."""

from pathlib import Path

from .engine import guard, open_pdf
from .storage import identity, lock_source


def inspect(session, cancel, *, path, revision):
    from .page_copy import check_import

    if session.reason or type(revision) is not int or session.revision != revision:
        raise ValueError("The working document changed. Choose the pages again.")
    guard(cancel)
    session.unchanged()
    with lock_source(path), open_pdf(path) as source:
        check_import(source)
        count = len(source)
        stamp = identity(path)
    guard(cancel)
    session.unchanged()
    return dict(source_count=count, stamp=stamp)


def validate(op):
    if (
        op.keys()
        != {"page", "kind", "path", "source_count", "stamp", "first", "last", "at", "base_count"}
        or op["kind"] != "insert_pdf"
        or type(op["path"]) is not str
        or not Path(op["path"]).is_absolute()
        or type(op["stamp"]) not in (tuple, list)
        or len(op["stamp"]) != 4
        or any(type(v) is not int for v in op["stamp"])
        or any(
            type(op[k]) is not int
            for k in ("page", "first", "last", "at", "source_count", "base_count")
        )
        or not 0 <= op["page"] < op["base_count"]
        or not 0 <= op["at"] <= op["base_count"]
        or not 0 <= op["first"] < op["last"] <= op["source_count"]
    ):
        raise ValueError("Invalid page insertion. Choose the source and destination again.")


def apply(doc, op, cancel):
    from .page_copy import insert_pages

    validate(op)
    if len(doc) != op["base_count"]:
        raise ValueError("The destination page count changed.")
    guard(cancel)
    with lock_source(op["path"]), open_pdf(op["path"]) as other:
        if identity(op["path"]) != tuple(op["stamp"]) or len(other) != op["source_count"]:
            raise ValueError("The PDF to insert has changed. Choose it again.")
        insert_pages(doc, other, op["first"], op["last"], op["at"], cancel)
