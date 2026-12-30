"""Recognise one standard yellow PDF highlight with a matching painted appearance."""

from itertools import groupby

import pymupdf as pdf

from .page_objects import line_art


def _same(a, b):
    return len(a) == len(b) and all(abs(v - w) < 0.015 for v, w in zip(a, b, strict=True))


def marker(page, commands):
    """Return the unrotated text rectangle only for a verified final yellow Multiply fill."""
    if not commands or commands[-1][0] != "fill-path":
        return None
    # Traversing Annot.next in 1.28.2 can keep a closed source locked
    # on Windows until cyclic GC. Count references before wrapping anything.
    refs = page.annot_xrefs()
    if len(refs) != 1 or refs[0][1] != pdf.PDF_ANNOT_HIGHLIGHT:
        return None
    annot = page.first_annot
    if annot is None or annot.xref != refs[0][0] or annot.type[0] != pdf.PDF_ANNOT_HIGHLIGHT:
        return None
    if annot.blendmode != "Multiply" or len(annot.vertices or ()) != 4:
        return None
    paths = line_art(page)
    if len(paths) < 3:
        return None
    clip, group, paint = paths[-3:]
    if [(p.get("type"), p.get("level")) for p in (clip, group, paint)] != [
        ("clip", 0),
        ("group", 1),
        ("f", 2),
    ]:
        return None
    if (
        group.get("blendmode") != "Multiply"
        or group.get("isolated")
        or group.get("knockout")
        or group.get("opacity") != 1
        or paint.get("seqno") != len(commands) - 1
        or paint.get("fill_opacity") != 1
    ):
        return None
    color = paint.get("fill") or ()
    if not (_same(color, (1, 1, 0)) or _same(color, (1, 0.83, 0.09))):
        return None
    if not _same(color, annot.colors.get("stroke") or ()):
        return None
    quad = pdf.Quad(annot.vertices)
    box = quad.rect
    ops = paint.get("items", ())
    # Match the two caps and top edge used by the native highlighter.
    if (
        not quad.is_rectangular
        or quad.ul != box.tl
        or quad.lr != box.br
        or [op[0] for op in ops] != ["c", "l", "c"]
        or not _same(ops[1][1], box.tl)
        or not _same(ops[1][2], box.tr)
        or not _same(ops[0][1], box.bl)
        or not _same(ops[-1][-1], box.br)
        or not _same(clip["scissor"], annot.rect)
        or not _same(paint["rect"], commands[-1][1])
    ):
        return None
    return box


def split_marks(spans, mark):
    """Keep a precise run boundary at either end of the highlighted glyphs."""

    def hit(char):
        x, y, right, bottom = char["bbox"]
        return pdf.Point((x + right) / 2, (y + bottom) / 2) in mark

    for span in spans:
        for selected, items in groupby(span["chars"], key=hit):
            chars = list(items)
            value = "".join(c["c"] for c in chars)
            if not value:
                continue
            bounds = pdf.Rect()
            for char in chars:
                bounds |= pdf.Rect(char["bbox"])
            if selected and (span["color"] != 0 or span["alpha"] != 255):
                raise ValueError("Only black text under a yellow highlight can be converted.")
            yield dict(
                span, text=value, bbox=tuple(bounds), origin=chars[0]["origin"], marked=selected
            )
