"""Settings shared by the page-number dialog, journal and document worker.

Positions refer to displayed edges. Page and first are zero based, last is
exclusive. Width is a minimum, never a truncation or a rollover boundary.
"""

import re

POSITIONS = tuple(
    f"{edge}-{align}" for edge in ("bottom", "top") for align in ("left", "center", "right")
)
_FIELDS = {"kind", "page", "first", "last", "start", "digits", "prefix", "suffix", "position"}

_TEMPLATE = {"kind", "page", "first", "last", "position", "template"}


_COMMON = {"kind", "page", "first", "last"}
_WATERMARK = _COMMON | {"watermark", "angle", "opacity"}
_REMOVE = _COMMON | {"remove"}


def validate(op, count=None):
    if (
        not isinstance(op, dict)
        or op.keys() not in (_FIELDS, _TEMPLATE, _WATERMARK, _REMOVE)
        or op["kind"] != "number_pages"
        or any(type(op[key]) is not int for key in ("page", "first", "last"))
    ):
        raise ValueError("Check the page numbering settings.")
    limit = 2**31 - 1 if count is None else count
    if not (0 <= op["page"] < limit and 0 <= op["first"] < op["last"] <= limit):
        raise ValueError("Choose a range in this document, from first to last page.")
    if "remove" in op:
        if op["remove"] not in ("header", "footer", "watermark"):
            raise ValueError("Choose a header, footer or watermark.")
        return
    if "watermark" in op:
        text = op["watermark"]
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > 40
            or not text.isascii()
            or not text.isprintable()
        ):
            raise ValueError("Use 1 to 40 printable ASCII characters for the watermark.")
        if type(op["opacity"]) is not int or not 5 <= op["opacity"] <= 60:
            raise ValueError("Choose opacity from 5 to 60 percent.")
        if type(op["angle"]) is not int or op["angle"] not in (0, 30, 45):
            raise ValueError("Choose a 0, 30 or 45 degree angle.")
        return
    if op["position"] not in POSITIONS:
        raise ValueError("Choose a page number position.")
    if "template" in op:
        text = op["template"]
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > 56
            or not text.isascii()
            or not text.isprintable()
        ):
            raise ValueError("Use 1 to 56 printable ASCII characters for the header or footer.")
        literal = re.sub(r"\{pages?\}", "", text)
        if "{" in literal or "}" in literal:
            raise ValueError("Use braces only for {page} and {pages}.")
        return
    if type(op["start"]) is not int or type(op["digits"]) is not int:
        raise ValueError("Check the page numbering settings.")
    if op["start"] < 0 or op["start"] + op["last"] - op["first"] - 1 > 999_999_999:
        raise ValueError("The first and last numbers must be between 0 and 999999999.")
    if not 1 <= op["digits"] <= 9:
        raise ValueError("Choose between 1 and 9 digits.")
    for key in ("prefix", "suffix"):
        text = op[key]
        if (
            not isinstance(text, str)
            or len(text) > 24
            or not text.isascii()
            or not text.isprintable()
        ):
            raise ValueError(f"Use up to 24 printable ASCII characters for the {key}.")


def label(op, index, count=None):
    """Return the exact fixed text for a page in a validated range."""
    if not op["first"] <= index < op["last"]:
        raise ValueError("The page lies outside the numbered range.")
    if "template" in op:
        if type(count) is not int or count < op["last"]:
            raise ValueError("Check the document page count.")
        return op["template"].replace("{page}", str(index + 1)).replace("{pages}", str(count))
    number = op["start"] + index - op["first"]
    return op["prefix"] + str(number).zfill(op["digits"]) + op["suffix"]


def check_history(history):
    """Keep static page numbers bound to the positions reviewed by the user."""
    # Reserve each displayed edge separately. Legacy numbering still permits
    # only one number per page even if its alignment or edge changes.
    ranges = {"header": [], "footer": [], "watermark": [], "number": []}
    total = 0
    has_template = False
    for op in history:
        if op["kind"] == "number_pages":
            validate(op)
            interval = op["first"], op["last"]
            total += op["last"] - op["first"]
            if "remove" in op:
                # Subtract only the chosen interval. Ordinary numbering still
                # reserves its edge and cannot be removed by this command.
                intervals = ranges[op["remove"]]
                start, end = interval
                keep = []
                for lo, hi, fixed in intervals:
                    if fixed or hi <= start or lo >= end:
                        keep.append((lo, hi, fixed))
                    else:
                        if lo < start:
                            keep.append((lo, start, False))
                        if hi > end:
                            keep.append((end, hi, False))
                intervals[:] = keep
                continue
            if "watermark" in op:
                ranges["watermark"].append((*interval, False))
                continue
            category = "header" if op["position"].startswith("top-") else "footer"
            fixed = "template" not in op
            ranges[category].append((*interval, fixed))
            if not fixed:
                has_template = True
            else:
                ranges["number"].append((*interval, True))
        elif total and op["kind"] not in (
            "highlight",
            "markup",
            "note",
            "freehand",
            "comment",
            "remove_mark",
        ):
            raise ValueError(
                "Undo page numbering before changing page content or order. "
                "You can also save a copy and reopen it with fixed numbers."
            )
    for category, intervals in ranges.items():
        intervals.sort()
        for (_, end, _), (start, _, _) in zip(intervals, intervals[1:]):
            if start < end:
                if category == "watermark":
                    raise ValueError("Remove the existing watermark first.")
                if has_template:
                    raise ValueError(
                        "Use one header and one footer per page, with at most one page-number operation. Undo overlapping entries first."
                    )
                raise ValueError(
                    "Choose pages you have not already numbered, or undo numbering first."
                )
    return total
