"""One ordinary, opaque PDF Ink annotation per reviewed group of strokes.

Keep constants importable by the UI without loading a document engine. Limit
each job to 32,768 coordinate numbers and 128 paths so the transport, journal,
native appearance builder and replay checks have a bounded working set per
mark. Further groups can be added as separate, independently undoable marks.
"""

from math import isfinite
from re import fullmatch
from uuid import uuid4

from .markup import check_comment

COLOURS = ("#1859C4", "#CB3138", "#16775B", "#222B37")
WIDTHS = (1, 2, 4)
MAX_STROKES = 128
MAX_POINTS = 16_384
_FIELDS = {"kind", "page", "strokes", "colour", "width", "comment"}
_POSITION = "Keep the entire pen stroke inside the visible page."
_STALE = "The page changed. Draw the mark again."
_FAILED = "The new pen strokes could not be verified."
_TOLERANCE = 0.005


def margin(width):
    """Round caps extend half the width. Leave room for binary32 placement."""
    return width / 2 + 0.05


def _input(op):
    if (
        op["kind"] != "freehand"
        or type(op["page"]) is not int
        or not 0 <= op["page"] < 2**31
        or type(op["width"]) is not int
        or op["width"] not in WIDTHS
        or op["colour"] not in COLOURS
    ):
        raise ValueError("Invalid pen, colour or page.")
    check_comment(op["comment"])
    strokes = op["strokes"]
    if type(strokes) is not list or not 1 <= len(strokes) <= MAX_STROKES:
        raise ValueError(f"Use 1 to {MAX_STROKES} strokes per drawing.")
    total = 0
    for stroke in strokes:
        if type(stroke) is not list or len(stroke) < 2:
            raise ValueError("Each stroke needs at least two points.")
        total += len(stroke)
        if total > MAX_POINTS:
            raise ValueError(f"Use at most {MAX_POINTS:,} points per drawing.")
        previous = None
        for point in stroke:
            if (
                type(point) is not list
                or len(point) != 2
                or not all(type(n) in (int, float) and 0 <= n <= 2_000_000 for n in point)
                or point == previous
            ):
                raise ValueError("Use distinct consecutive points on the page.")
            previous = point


def validate(op):
    """Validate the exact replay vocabulary, including comment revisions."""
    if (
        type(op) is not dict
        or op.keys() != _FIELDS | {"mark", "identifier"}
        or op["mark"] != "ink"
        or not isinstance(op["identifier"], str)
        or not fullmatch("mark-[a-f0-9]{32}", op["identifier"])
    ):
        raise ValueError("Invalid drawing identity.")
    _input(op)


def _sheet(page):
    import pymupdf as pdf

    from .page_crop import _geometry
    from .page_objects import check_rotation

    check_rotation(page)
    node = page.this.pdf_page_from_fz_page().obj()
    crop, _, _, unit, _ = _geometry(node)
    area = pdf.mupdf.FzRect()
    pdf.mupdf.pdf_page_obj_transform(node, area, pdf.mupdf.FzMatrix())
    box = page.rect
    if (
        pdf.Rect(area) != crop
        or not all(map(isfinite, box))
        or box.is_empty
        or box.is_infinite
        or box.x0
        or box.y0
        or max(box.width, box.height) > 2_000_000
        or min(box.width, box.height) <= 2 * margin(WIDTHS[0])
    ):
        raise ValueError("This page cannot hold a pen drawing reliably.")
    return box, crop, unit


def info(session, cancel, *, index, revision):
    from .engine import allows_copy, guard

    guard(cancel)
    session.unchanged()
    if (
        type(index) is not int
        or not 0 <= index < len(session.doc)
        or type(revision) is not int
        or revision != session.revision
    ):
        raise ValueError(_STALE)
    if session.reason or not allows_copy(session):
        raise ValueError("Only an unrestricted PDF can receive a pen drawing.")
    box, _, unit = _sheet(session.doc[index])
    guard(cancel)
    return dict(index=index, revision=revision, size=[box.width, box.height], unit=unit)


def _inside(strokes, width, w, h, *, replay=False):
    # Subtracting the far coordinate during a quarter turn can lose a
    # fraction of the last decimal place, even before conversion to binary32.
    edge = margin(width) - (1e-8 if replay else 0)
    for stroke in strokes:
        for x, y in stroke:
            if not (edge <= x <= w - edge and edge <= y <= h - edge):
                raise ValueError(_POSITION)


def prepare(session, op, cancel):
    """Bind a fresh ID and freeze display coordinates in unrotated physical points."""
    from .engine import guard
    from .page_objects import view_rotation

    guard(cancel)
    if type(op) is not dict or op.keys() != _FIELDS:
        raise ValueError("Invalid drawing command.")
    _input(op)
    index = op["page"]
    data = info(session, cancel, index=index, revision=session.revision)
    _inside(op["strokes"], op["width"], *data["size"])
    a, b, c, d, e, f = ~view_rotation(session.doc[index])
    # A second conversion to binary32 here can lose a point at the edge.
    points = [
        [[a * x + c * y + e, b * x + d * y + f] for x, y in stroke] for stroke in op["strokes"]
    ]
    prepared = dict(op, strokes=points, mark="ink", identifier="mark-" + uuid4().hex)
    validate(prepared)
    guard(cancel)
    op.update(prepared)


def _verify(annot, op, crop, unit, cancel):
    """Read raw InkList. Annot.vertices uses an unscaled rotation on 1.28.2."""
    import pymupdf as pdf

    from .engine import guard

    m = pdf.mupdf
    obj = m.pdf_annot_obj(annot.this)
    paths = m.pdf_dict_gets(obj, "InkList")
    border = m.pdf_dict_gets(obj, "BS")
    width = m.pdf_to_real(m.pdf_dict_gets(border, "W")) * unit
    data = annot.info
    if (
        data["content"] != op["comment"]
        or data["id"] != op["identifier"]
        or data["title"]
        or annot.has_popup
        or annot.flags != pdf.PDF_ANNOT_IS_PRINT
        or m.pdf_array_len(paths) != len(op["strokes"])
        or not abs(width - op["width"]) <= _TOLERANCE
        or m.pdf_to_name(m.pdf_dict_gets(border, "S")) != "S"
    ):
        raise ValueError(_FAILED)
    for i, stroke in enumerate(op["strokes"]):
        points = m.pdf_array_get(paths, i)
        if m.pdf_array_len(points) != 2 * len(stroke):
            raise ValueError(_FAILED)
        previous = None
        for j, (x, y) in enumerate(stroke):
            if j % 256 == 0:
                guard(cancel)
            actual = (
                (m.pdf_array_get_real(points, 2 * j) - crop.x0) * unit,
                (crop.y1 - m.pdf_array_get_real(points, 2 * j + 1)) * unit,
            )
            if actual == previous or not (
                abs(actual[0] - x) <= _TOLERANCE and abs(actual[1] - y) <= _TOLERANCE
            ):
                raise ValueError(_FAILED)
            previous = actual


def apply(page, op, cancel):
    """Mutate a disposable revision. Preserve shared arrays and inherited rotation."""
    import pymupdf as pdf

    from .engine import guard
    from .page_objects import _read_appearance

    guard(cancel)
    validate(op)
    if op["page"] != page.number:
        raise ValueError(_STALE)
    box, crop, unit = _sheet(page)
    w, h = box.width, box.height
    if page.rotation % 180:
        w, h = h, w
    _inside(op["strokes"], op["width"], w, h, replay=True)
    m = pdf.mupdf
    owner = page.this.pdf_page_from_fz_page().obj()
    entries = m.pdf_dict_gets(owner, "Annots")
    if entries.m_internal and not m.pdf_is_array(entries):
        raise ValueError("Cannot preserve the annotation list on this page.")
    before = page.annot_xrefs()
    identifier = op["identifier"]
    if any(item[2] == identifier for item in before):
        raise ValueError("A mark on this page already has the same identity.")
    guard(cancel)
    if m.pdf_is_indirect(entries):
        m.pdf_dict_puts(owner, "Annots", m.pdf_copy_array(entries))
    # The pinned binding temporarily sets /Rotate to zero before creating
    # an annotation. Keep the original local reference or lack of one.
    ink = _read_appearance(page, page.add_ink_annot, op["strokes"])
    guard(cancel)
    if op["comment"]:
        ink.set_info(content=op["comment"])
    ink.set_colors(stroke=tuple(v / 255 for v in bytes.fromhex(op["colour"][1:])))
    ink.set_border(width=op["width"] / unit)
    ink.update()
    page.parent.xref_set_key(ink.xref, "NM", pdf.get_pdf_str(identifier))
    # The native /RD rectangle includes six additional unpainted PDF units
    # around the round caps. Only the visible ink must fit on the page.
    if page.annot_xrefs() != before + [(ink.xref, pdf.PDF_ANNOT_INK, identifier)]:
        raise ValueError(_FAILED)
    _verify(ink, op, crop, unit, cancel)
    guard(cancel)
