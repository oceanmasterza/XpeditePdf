"""Move or copy a sorted page selection as a single undoable block."""

from bisect import bisect_left
from time import monotonic

from .engine import guard


def validate(op):
    if (
        op.keys() != {"kind", "page", "selected", "at", "base_count", "copy"}
        or op["kind"] != "reorder"
        or type(op["copy"]) is not bool
        or any(type(op[key]) is not int for key in ("page", "at", "base_count"))
        or not 0 <= op["page"] < op["base_count"] < 2**31
        or type(op["selected"]) is not list
        or not op["selected"]
    ):
        raise ValueError("Invalid page selection.")
    indices = op["selected"]
    previous = -1
    for n in indices:
        if type(n) is not int or not previous < n < op["base_count"]:
            raise ValueError("Select each page once in document order.")
        previous = n
    available = op["base_count"] - (0 if op["copy"] else len(indices))
    if not 0 <= op["at"] <= available or available + len(indices) >= 2**31:
        raise ValueError("Choose a valid destination for these pages.")
    if not op["copy"] and op["at"] == indices[0] and indices[-1] - indices[0] + 1 == len(indices):
        raise ValueError("Those pages are already in that position.")


def reindex(pages, op):
    validate(op)
    indices, at = op["selected"], op["at"]
    result = {}
    for n, value in pages.items():
        rank = bisect_left(indices, n)
        selected = rank < len(indices) and indices[rank] == n
        if selected:
            result[at + rank] = value
        if op["copy"] or not selected:
            position = n if op["copy"] else n - rank
            result[position + len(indices) if position >= at else position] = value
    return result


def apply(doc, op, cancel, progress=None):
    from .page_copy import duplicate_page
    from .reverse import check_document, permute

    validate(op)
    guard(cancel)
    count = len(doc)
    if count != op["base_count"]:
        raise ValueError("The document changed. Select the pages again.")
    check_document(doc)
    at, indices = op["at"], op["selected"]
    copies = len(indices) if op["copy"] else 0
    start = at if copies else min(at, indices[0])
    stop = count + copies if copies else max(at + len(indices), indices[-1] + 1)
    total = copies + (0 if copies and at == count else 3 * (stop - start))
    last_report = 0.0

    def report(done):
        nonlocal last_report
        if progress is not None:
            now = monotonic()
            if done == total or done == 0 or now - last_report >= 0.1:
                progress(done, total)
                last_report = now
                guard(cancel)

    report(0)
    if op["copy"]:
        # Append first so every source index remains valid. Only the final
        # permutation touches the order of the original pages.
        for done, index in enumerate(indices, 1):
            guard(cancel)
            duplicate_page(doc, index, cancel, append=True)
            report(done)
        if len(doc) != count + len(indices):
            raise ValueError("Could not account for the copied pages.")
        guard(cancel)
        if at == count:
            return
        indices = range(count, len(doc))
    chosen = set(indices)
    order = []
    for n in range(start, stop):
        if not n % 128:
            guard(cancel)
        if n not in chosen:
            order.append(n - start)
    order[at - start : at - start] = (n - start for n in indices)
    permute(doc, start, order, cancel, tick=lambda done: report(copies + done))
    report(total)
