"""Selected text markup and annotation comments. No implicit author or copied text."""


def check_comment(value):
    if not isinstance(value, str):
        raise ValueError("Enter a plain text comment.")
    if value and not value.strip():
        raise ValueError("Enter a comment or clear the field.")
    if any(c not in ("\n", "\u00a0") and not c.isprintable() for c in value):
        raise ValueError("Remove control characters and unsupported separators from the comment.")


_STYLES = {
    "highlight": ("Highlight", (1, 0.83, 0.09)),
    "underline": ("Underline", (0.08, 0.35, 0.77)),
    "strikeout": ("StrikeOut", (0.83, 0.18, 0.19)),
}


def subtype(op):
    if op["kind"] == "freehand":
        return "Ink"
    return "Text" if op["kind"] == "note" else _STYLES[op["mark"]][0]


def _check_input(op):
    import math

    mark = op.get("mark")
    if not isinstance(mark, str) or mark not in _STYLES:
        raise ValueError("Choose highlight, underline or strikethrough.")
    check_comment(op.get("comment", ""))
    rects = op.get("rects")
    if not isinstance(rects, (tuple, list)) or not rects:
        raise ValueError("Select one or more whole words.")
    for rect in rects:
        if (
            not isinstance(rect, (list, tuple))
            or len(rect) != 4
            or any(
                type(v) not in (float, int) or abs(v) > 1e12 or not math.isfinite(v) for v in rect
            )
            or rect[0] >= rect[2]
            or rect[1] >= rect[3]
        ):
            raise ValueError("A text selection has invalid bounds.")


def word_index(page, cancel):
    """Read only text, bounds and directions. Never retain native PDF objects."""
    import pymupdf as pdf

    from .engine import guard
    from .page_objects import page_textpage

    guard(cancel)
    content = page_textpage(page, flags=pdf.TEXTFLAGS_WORDS)
    words = sorted(content.extractWORDS())
    directions = {}
    for block in content.extractDICT()["blocks"]:
        guard(cancel)
        for i, line in enumerate(block.get("lines", ())):
            if not line["wmode"]:
                directions[block["number"], i] = line["dir"]
    return words, [word[0] for word in words], directions


def _words(page, rects, cancel, table):
    """Bind every selection box to one displayed word in the unrotated page."""
    from bisect import bisect_left, bisect_right

    import pymupdf as pdf

    from .engine import guard
    from .page_objects import view_rotation

    words, left, directions = table
    seen = set()
    selected = []
    bounds = (page.rect * ~view_rotation(page)) + (-0.005, -0.005, 0.005, 0.005)
    for region in rects:
        guard(cancel)
        start = bisect_left(left, region[0] - 0.005)
        stop = bisect_right(left, region[0] + 0.005)
        matches = [
            i
            for i in range(start, stop)
            if all(abs(x - y) <= 0.005 for x, y in zip(region, words[i][:4], strict=True))
        ]
        if len(matches) != 1 or matches[0] in seen:
            raise ValueError("Select each whole word once, away from overlapping text.")
        index = matches[0]
        word = words[index]
        if not bounds.contains(pdf.Rect(word[:4])) or not word[4].strip():
            raise ValueError("The selection is outside the visible page.")
        seen.add(index)
        direction = directions.get(word[5:7])
        if direction not in _CORNERS:
            raise ValueError("Only words parallel to a page edge support text marks.")
        selected.append((*word[:5], direction))
    return selected


def prepare(page, op, cancel):
    from uuid import uuid4

    import pymupdf as pdf

    from .page_objects import view_rotation

    _check_input(op)
    inverse = ~view_rotation(page)
    rects = [list(pdf.Rect(rect) * inverse) for rect in op["rects"]]
    words = _words(page, rects, cancel, word_index(page, cancel))
    op.update(
        rects=[list(word[:4]) for word in words],
        comment=op.get("comment", ""),
        identifier="mark-" + uuid4().hex,
        source_words=_digest(words),
    )


def _digest(words):
    from hashlib import sha256
    from json import dumps

    return sha256(dumps(words, separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest()


# PDF text markup follows the actual reading direction of each line,
# independently of the page rotation. Keep MuPDF's TL,TR,BL,BR order.
_CORNERS = {
    (1, 0): (0, 1, 2, 3),
    (0, -1): (2, 0, 3, 1),
    (-1, 0): (3, 2, 1, 0),
    (0, 1): (1, 3, 0, 2),
}


def apply(page, op, cancel, table):
    import re

    import pymupdf as pdf

    from .engine import guard

    _check_input(op)
    words = _words(page, op["rects"], cancel, table)
    if _digest(words) != op["source_words"]:
        raise ValueError("Text has changed since this mark was prepared.")
    identifier = op["identifier"]
    if not isinstance(identifier, str) or not re.fullmatch("mark-[a-f0-9]{32}", identifier):
        raise ValueError("Invalid mark identity.")
    if any(item[2] == identifier for item in page.annot_xrefs()):
        raise ValueError("A mark on this page already has the same identity.")
    quads = []
    for word in words:
        box = pdf.Rect(word[:4]).quad
        quads.append(pdf.Quad(*(box[i] for i in _CORNERS[word[5]])))
    mark = op["mark"]
    subtype, colour = _STYLES[mark]
    make = {
        "highlight": page.add_highlight_annot,
        "underline": page.add_underline_annot,
        "strikeout": page.add_strikeout_annot,
    }[mark]
    annot = make(quads)
    if op["comment"]:
        annot.set_info(content=op["comment"])
    annot.set_colors(stroke=colour)
    annot.update()
    page.parent.xref_set_key(annot.xref, "NM", pdf.get_pdf_str(identifier))
    if (
        annot.info["id"] != identifier
        or annot.info["content"] != op["comment"]
        or annot.type[1] != subtype
        or annot.info["title"]
        or annot.has_popup
        or len(annot.vertices) != 4 * len(words)
    ):
        raise ValueError("The new PDF mark could not be verified.")
    guard(cancel)
