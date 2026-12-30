"""Sparse per-page edit state shared by OCR correction and annotation review."""


def _moved(number, index, target):
    if number == index:
        return target
    number -= number > index
    return number + (number >= target)


def reindex(pages, op):
    """Follow page positions. Treat values as immutable across duplicates."""
    if not pages:
        return pages
    kind, index = op["kind"], op["page"]
    if kind == "reorder":
        from .reorder import reindex as remap

        return remap(pages, op)
    if kind == "reverse":
        first, last = op["first"], op["last"]
        return {first + last - n if first <= n <= last else n: value for n, value in pages.items()}
    if kind == "insert_pdf":
        added = op["last"] - op["first"]
        return {n + added if n >= op["at"] else n: value for n, value in pages.items()}
    if kind == "move":
        return {_moved(n, index, op["target"]): value for n, value in pages.items()}
    if kind == "delete":
        return {n - (n > index): value for n, value in pages.items() if n != index}
    if kind == "duplicate":
        result = {n + (n > index): value for n, value in pages.items()}
        if index in pages:
            result[index + 1] = pages[index]
        return result
    return pages
