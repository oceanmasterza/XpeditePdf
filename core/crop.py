"""Clip one directly painted image on a disposable replay of the PDF."""

from math import isfinite

import pymupdf as pdf

from . import placements
from .engine import guard
from .page_objects import view_rotation

m = pdf.mupdf
UNIT = pdf.Rect(0, 0, 1, 1)


def validate(op):
    """Validate before any native mutation, including during recovery."""
    sides = op.get("trim")
    if (
        type(op.get("xref")) is not int
        or op["xref"] < 1
        or type(op.get("occurrence")) is not int
        or op["occurrence"] < 0
        or not isinstance(sides, list)
        or len(sides) != 4
        or not all(type(n) is int and 0 <= n < 1000 for n in sides)
        or not any(sides)
        or sides[0] + sides[2] >= 1000
        or sides[1] + sides[3] >= 1000
    ):
        raise ValueError("Choose four edges in tenths of a percent. Keep part of the image.")


def _box(page, draw, sides):
    # The native image matrix uses a top-left sample origin. A PDF Do paints
    # in a bottom-left unit square. The page rotation is applied last.
    transform = pdf.Matrix(1, 0, 0, -1, 0, 1) * pdf.Matrix(draw.transform) * view_rotation(page)
    a, b, c, d, _, _ = transform
    if not all(isfinite(v) for v in transform) or not (
        (a and d and b == c == 0) or (b and c and a == d == 0)
    ):
        raise ValueError("Only axis-aligned image placements can be cropped.")
    rect = pdf.Rect(draw.rect)
    if (
        rect not in page.rect
        or max(abs(x - y) for x, y in zip(UNIT * transform, rect, strict=True)) > 0.02
    ):
        raise ValueError("The full image placement must be on the displayed page.")
    left, top, right, bottom = sides

    def axis(x, y):
        if x:
            return (left if x > 0 else right), 1000 - left - right
        return (top if y > 0 else bottom), 1000 - top - bottom

    x, w = axis(a, b)
    y, h = axis(c, d)
    return x, y, w, h


def _operator_end(page, chosen, cancel, *, allow_clip=False):
    """Find Do using native token boundaries, including split path state.

    q and Q isolate the clip but do not isolate a pending PDF current path.
    An active outer clip would make the displayed full box ambiguous.
    """
    stack = []
    path = False
    clipped = False
    text = False
    for slot, ref in enumerate(page.get_contents()):
        guard(cancel)
        raw = page.parent.xref_stream(ref)
        buffer = pdf.JM_BufferFromBytes(raw)
        stream = m.fz_open_buffer(buffer)
        lex = m.PdfLexbuf(m.PDF_LEXBUF_SMALL)
        previous_int = None
        count = 0
        while True:
            if count % 512 == 0:
                guard(cancel)
            count += 1
            kind = m.pdf_lex(stream, lex)
            if kind == m.PDF_TOK_EOF:
                break
            if kind == m.PDF_TOK_ERROR:
                raise ValueError("Invalid image content stream.")
            if kind != m.PDF_TOK_KEYWORD:
                previous_int = lex.m_internal.i if kind == m.PDF_TOK_INT else None
                continue
            op = lex.m_internal.scratch
            if op == "Do" and slot == chosen.slot:
                end = m.fz_tell(stream)
                if end > chosen.end:
                    if raw[end - 2 : end] != b"Do":
                        raise ValueError("Could not verify image operator boundary.")
                    if path or text:
                        raise ValueError(
                            "An unfinished path or text object prevents isolating this image."
                        )
                    if clipped and not allow_clip:
                        raise ValueError("This image is already clipped. Undo the crop first.")
                    return raw, end
            if op == "q":
                if len(stack) >= 128:
                    raise ValueError("Too many nested drawing states.")
                stack.append(clipped)
            elif op == "Q":
                if not stack:
                    raise ValueError("Unbalanced drawing state.")
                clipped = stack.pop()
            elif op in ("m", "l", "c", "v", "y", "h", "re"):
                path = True
            elif op in ("W", "W*"):
                clipped = True
                path = True
            elif op in ("n", "S", "s", "f", "F", "f*", "B", "B*", "b", "b*"):
                path = False
            elif op == "BT":
                text = True
            elif op == "ET":
                text = False
            elif op == "Tr" and previous_int not in (0, 1, 2, 3):
                clipped = True
            previous_int = None
    raise ValueError("Could not locate the image draw.")


def apply(doc, page, op, cancel):
    """Use inside a disposable candidate only. Parent owns undo and checkpointing."""
    from .editing import _check_image_change

    guard(cancel)
    validate(op)
    drawings = placements.target(page, op, cancel)
    index = op["occurrence"]
    chosen = drawings[index]
    _check_image_change(doc, chosen.xref, cancel, global_change=False)
    box = _box(page, chosen, op["trim"])
    raw, end = _operator_end(page, chosen, cancel)
    before = placements._appearance(page, chosen)
    guard(cancel)
    numbers = " ".join(f"{n / 1000:.3f}" for n in box).encode("ascii")
    changed = (
        raw[: chosen.start]
        + b"\nq "
        + numbers
        + b" re W n\n"
        + raw[chosen.start : end]
        + b"\nQ\n"
        + raw[end:]
    )
    native = pdf._as_pdf_document(doc)
    owner = m.pdf_lookup_page_obj(native, page.number)
    copied = placements.content_copy(native, owner, chosen, changed)
    guard(cancel)
    m.pdf_dict_puts(owner, "Contents", copied)
    probe = doc.reload_page(page)
    after = placements.inspect(probe, cancel)
    if len(after) != len(drawings) or any(
        (old.xref, old.rect, old.slot) != (new.xref, new.rect, new.slot)
        for old, new in zip(drawings, after, strict=True)
    ):
        raise ValueError("Cropping changed the page's image placements.")
    guard(cancel)
    if placements._appearance(probe, chosen) == before:
        raise ValueError("No visible crop at preview resolution.")
