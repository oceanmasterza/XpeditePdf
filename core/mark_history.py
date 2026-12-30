"""Track session marks by page lineage. A PDF /NM string alone conveys no ownership."""

from .history import reindex
from .markup import check_comment

CHANGES = ("comment", "remove_mark")


def creation(op):
    # Retain the one-click highlight journal command. Earlier records have
    # neither word binding nor identity and remain read-only in this view.
    return op["kind"] in ("markup", "note", "freehand") or (
        op["kind"] == "highlight" and "mark" in op
    )


def project(history):
    pages = {}
    seen = set()
    revisions = {}
    for op in history:
        kind, index = op["kind"], op["page"]
        if creation(op):
            identifier = op.get("identifier")
            if not isinstance(identifier, str) or not identifier or identifier in seen:
                raise ValueError("Missing or repeated mark identity.")
            seen.add(identifier)
            pages[index] = {**pages.get(index, {}), identifier: op}
        elif kind in CHANGES:
            identifier = op.get("identifier")
            if (
                type(index) is not int
                or not isinstance(identifier, str)
                or pages.get(index, {}).get(identifier) is None
            ):
                raise ValueError("Choose a mark added on this page in this session.")
            if any(n != index and identifier in entries for n, entries in pages.items()):
                raise ValueError("Change this mark before duplicating the page.")
            current = pages[index].copy()
            prior = current.pop(identifier)
            revised = None
            if kind == "comment":
                comment = op.get("comment")
                check_comment(comment)
                if prior["kind"] == "note" and not comment:
                    raise ValueError("A note needs text. Use Remove mark to delete it.")
                if prior["comment"] == comment:
                    raise ValueError("The comment is unchanged.")
                revised = dict(prior, comment=comment)
            revisions[identifier] = revised
            # Retain a tombstone on this page lineage so the saved output
            # must also prove absence. A different imported page can legitimately
            # contain the same ID, even after moving into this former position.
            current[identifier] = revised
            pages[index] = current
        else:
            pages = reindex(pages, op)
    return pages, revisions


def edits(history):
    """Fold revisions into the creation so the old comment isn't copied to output."""
    _, revisions = project(history)
    for op in history:
        if op["kind"] in CHANGES:
            continue
        if creation(op):
            op = revisions.get(op["identifier"], op)
            if op is None:
                continue
        yield op
