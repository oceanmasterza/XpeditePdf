"""Plain text for a single read-aloud request. No voice, XML, file writes or cache."""

from itertools import groupby
from math import isfinite

import pymupdf as pdf

from .engine import allows_copy, guard
from .page_objects import (
    check_rotation,
    line_art,
    page_text,
    page_textpage,
    paint_log,
    view_rotation,
)
from .search_images import has_labels
from .text_visibility import check_underlay
from .word_highlight import marker
from .word_layout import Paragraph, _contrast, _order, _overpaint

_CHUNK = 256  # UTF-16 code units in the native voice bridge
_LIMIT = 64_000
_FLAGS = pdf.TEXTFLAGS_DICT & ~(
    pdf.TEXT_PRESERVE_IMAGES | pdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE | pdf.TEXT_MEDIABOX_CLIP
)
_PAINT = pdf.mupdf.FZ_STEXT_FILLED | pdf.mupdf.FZ_STEXT_STROKED
_UNCERTAIN = "Text visibility or contrast cannot be confirmed. This page will not be read aloud."
_LARGE = "This page is too complex to read aloud."
_SELECTION = "Select consecutive visible words on the current page and try again."


def _plain(value):
    if "\ufffd" in value or any(not (c.isprintable() or c.isspace()) for c in value):
        raise ValueError("Some characters cannot be read reliably on this page.")
    return " ".join(value.split())


def _units(value):
    return len(value.encode("utf-16-le")) // 2


def _chunks(lines):
    """Prefer line breaks, then spaces. Never break long words into invented words."""
    chunks, current = [], ""
    for line in lines:
        if not line:
            continue
        if current and _units(current) + 1 + _units(line) <= _CHUNK:
            current += "\n" + line
            continue
        if current:
            chunks.append(current)
        current = ""
        for word in line.split():
            size = _units(word)
            if size > _CHUNK:
                raise ValueError("A single word exceeds the 256 UTF-16 unit limit for read aloud.")
            if current and _units(current) + 1 + size > _CHUNK:
                chunks.append(current)
                current = ""
            current = current + " " + word if current else word
    if current:
        chunks.append(current)
    return chunks


def _visibility(page, cancel):
    """Allow only a verified highlight over text, no form values or alternate labels."""
    commands = paint_log(page)
    if len(commands) > 8192:
        raise ValueError(_LARGE)
    kinds = {op for op, *_ in commands}
    if "ignore-text" in kinds:
        raise ValueError("This page contains invisible text or an OCR layer. It will not be read.")
    if not {"fill-text", "stroke-text"} & kinds:
        return None, None
    # Enforce the text budget before constructing per-glyph trace dictionaries.
    text = page_textpage(page, clip=pdf.INFINITE_RECT(), flags=_FLAGS)
    if len(text.extractText()) > _LIMIT:
        raise ValueError(_LARGE)
    if has_labels(page.parent.this.fz_load_page(page.number)):
        raise ValueError(_UNCERTAIN)
    refs = page.annot_xrefs()
    mark = marker(page, commands) if refs else None
    if mark is None and any(ref[1] != pdf.PDF_ANNOT_LINK for ref in refs):
        raise ValueError(_UNCERTAIN)
    guard(cancel)
    paths = line_art(page)
    if mark is not None:
        paths, commands = paths[:-3], commands[:-1]
    # Unbounded extraction ignores even a PDF graphics-state clip. Decline a
    # constrained clip rather than speaking a plausible but truncated word.
    bounds = page.rect * ~view_rotation(page)
    for path in paths:
        if path["type"] == "clip":
            ops = path.get("items", ())
            if len(ops) != 1 or ops[0][0] != "re" or bounds not in pdf.Rect(ops[0][1]):
                raise ValueError(_UNCERTAIN)
        if path["type"] == "group" and (
            path.get("opacity") != 1 or path.get("blendmode") != "Normal" or path.get("knockout")
        ):
            raise ValueError(_UNCERTAIN)
    try:
        check_underlay(page, commands, cancel, paths=paths)
        _overpaint(page, commands, cancel)
    except ValueError:
        raise ValueError(_UNCERTAIN) from None
    pictures = [pdf.Rect(box) for op, box in commands if op in ("fill-image", "fill-shade")]
    return pictures, text


def _inks(span):
    # The full span can include ink from the preceding word or a contrasting
    # neighbour. Probe the interior of each word under its own paint settings.
    for blank, group in groupby(span["chars"], key=lambda c: c["c"].isspace()):
        if blank:
            continue
        chars = list(group)
        box = pdf.Rect()
        for char in chars:
            box |= pdf.Rect(char["bbox"])
        if box.is_empty or not all(map(isfinite, box)):
            raise ValueError(_UNCERTAIN)
        if box.width > span["size"] * 1.5:
            trim = min(box.width / 10, span["size"] / 3)
            box.x0 += trim
            box.x1 -= trim
        yield dict(span, text="".join(c["c"] for c in chars), bbox=box)


def _lines(page, cancel):
    pictures, text = _visibility(page, cancel)
    if text is None:
        return [], None
    guard(cancel)
    rot = view_rotation(page)
    area = page.rect * ~rot
    blocks = text.extractRAWDICT()["blocks"]
    display = page.get_displaylist()
    lines = []
    probes = 0
    for block in blocks:
        for line in block.get("lines", ()):
            guard(cancel)
            box = pdf.Rect(line["bbox"])
            if box.is_empty or not all(map(isfinite, box)):
                raise ValueError(_UNCERTAIN)
            if not box.intersects(area):
                continue
            # /Rotate changes the page view, not this intrinsic text direction.
            if line["wmode"] != 0 or line["dir"] != (1, 0):
                raise ValueError("Read aloud cannot order rotated or vertical text reliably.")
            if box not in area:
                raise ValueError(_UNCERTAIN)
            if any(box.intersects(pic) for pic in pictures):
                raise ValueError(_UNCERTAIN)
            for span in line["spans"]:
                if (
                    span["alpha"] < 32
                    or not span["char_flags"] & _PAINT
                    or span["char_flags"] & pdf.mupdf.FZ_STEXT_CLIPPED
                    or not 0 < span["size"] <= 1638
                ):
                    raise ValueError(_UNCERTAIN)
                for run in _inks(span):
                    guard(cancel)
                    probes += 1
                    if probes > 4096:
                        raise ValueError(_LARGE)
                    _contrast(display, rot, line, run)
                span["text"] = "".join(c["c"] for c in span.pop("chars"))
                _plain(span["text"])
            lines.append(Paragraph(box, line["spans"]))
    # Two sets of glyphs drawn over each other can have plausible contrast.
    active = []
    for line in sorted(lines, key=lambda item: item.box.y0):
        guard(cancel)
        box = line.box
        active = [other for other in active if other.y1 > box.y0]
        for other in active:
            overlap = box & other
            if (
                not overlap.is_empty
                and overlap.width > 0.5
                and overlap.height > 0.4 * min(box.height, other.height)
            ):
                raise ValueError(_UNCERTAIN)
        active.append(box)
    return _order(lines, area.width), text


def _selected(page, text, selection, cancel):
    if not isinstance(selection, list) or not 0 < len(selection) <= 16_384:
        raise ValueError(_SELECTION)
    for word in selection:
        if (
            not isinstance(word, list)
            or len(word) != 5
            or not isinstance(word[4], str)
            or not all(type(n) in (int, float) and isfinite(n) for n in word[:4])
        ):
            raise ValueError(_SELECTION)
    rotation = view_rotation(page)
    area = page.rect * ~rotation
    words = [
        w for w in page_text(page, "words", textpage=text, sort=True) if pdf.Rect(w[:4]) in area
    ]
    start = None
    for i, word in enumerate(words):
        if i % 512 == 0:
            guard(cancel)
        if [*pdf.Rect(word[:4]) * rotation, word[4]] == selection[0]:
            if start is not None:
                raise ValueError(_SELECTION)
            start = i
    if start is None or start + len(selection) > len(words):
        raise ValueError(_SELECTION)
    lines, key = [], None
    for i, choice in enumerate(selection, start):
        word = words[i]
        if [*pdf.Rect(word[:4]) * rotation, word[4]] != choice:
            raise ValueError(_SELECTION)
        if key != word[5:7]:
            lines.append([])
            key = word[5:7]
        lines[-1].append(word[4])
    return [_plain(" ".join(line)) for line in lines]


def read(session, cancel, *, index, revision, selection=None):
    guard(cancel)
    session.unchanged()
    if not allows_copy(session):
        raise ValueError("Copying is restricted in this document.")
    if type(index) is not int or not 0 <= index < len(session.doc):
        raise ValueError("Invalid page for read aloud.")
    if type(revision) is not int or revision != session.revision:
        raise ValueError("The document changed. Start read aloud again.")
    page = session.doc[index]
    check_rotation(page)
    from .text_layers import check_numbers

    check_numbers(page, cancel)
    layout, text = _lines(page, cancel)
    guard(cancel)
    if selection is None:
        lines = [_plain("".join(s["text"] for s in item.spans)) for item in layout]
    elif layout:
        lines = _selected(page, text, selection, cancel)
    else:
        raise ValueError(_SELECTION)
    if sum(len(line) + 1 for line in lines) > _LIMIT:
        raise ValueError(_LARGE)
    chunks = _chunks(lines)
    guard(cancel)
    session.unchanged()
    return dict(index=index, revision=revision, chunks=chunks)
