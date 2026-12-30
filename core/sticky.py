"""An upright PDF Text annotation anchored by its top left, without a linked Popup."""

from math import isfinite
from re import fullmatch
from uuid import uuid4

import pymupdf as pdf

from .engine import allows_copy, guard
from .markup import check_comment
from .page_crop import _geometry
from .page_objects import check_rotation, view_rotation

m = pdf.mupdf
_SIDE = 16
_INVALID = "Choose a visible position with room for the note at every rotation."
_STALE = "The page changed. Choose the note position again."


def _visible_parts(page, cancel):
    # Compare which part of each upright icon is on the sheet, in its
    # own coordinates. Imported notes may already be partially clipped.
    from .mark_review import _SKIP_FLAGS

    area = page.rect
    parts = {}
    scale = None

    def clipped(r):
        return tuple((r & area) - (r.x0, r.y0, r.x0, r.y0)) if r.intersects(area) else ()

    for note in page.annots(types=(pdf.PDF_ANNOT_TEXT,)):
        guard(cancel)
        if note.flags & _SKIP_FLAGS:
            continue
        r = pdf.Rect(m.pdf_bound_annot(note.this))
        parts[note.xref, "icon"] = clipped(r)
        # PDFium honours the size of the raw appearance and only keeps
        # it upright if requested. MuPDF forces NoRotate and a 16-unit
        # square for Text, including in the binding's computed flags.
        obj = m.pdf_annot_obj(note.this)
        if m.pdf_to_int(m.pdf_dict_gets(obj, "F")) & pdf.PDF_ANNOT_IS_NO_ROTATE:
            if scale is None:
                matrix = m.FzMatrix()
                node = page.this.pdf_page_from_fz_page().obj()
                m.pdf_page_obj_transform(node, m.FzRect(), matrix)
                scale = max(abs(matrix.a), abs(matrix.b))
            raw = pdf.Rect(m.pdf_dict_get_rect(obj, m.pdf_new_name("Rect")))
            appearance = pdf.Rect(r.x0, r.y0, r.x0 + raw.width * scale, r.y0 + raw.height * scale)
            parts[note.xref, "appearance"] = clipped(appearance)
    return parts


def rotate(page, angle, cancel):
    before = _visible_parts(page, cancel)
    page.set_rotation((page.rotation + angle) % 360)
    if not before:
        return
    after = _visible_parts(page, cancel)
    if before.keys() != after.keys() or any(
        len(part) != len(after[key]) or any(abs(x - y) > 0.005 for x, y in zip(part, after[key]))
        for key, part in before.items()
    ):
        raise ValueError("This turn would change how much of a note is visible.")


def _sheet(page):
    check_rotation(page)
    node = page.this.pdf_page_from_fz_page().obj()
    crop, _, _, unit, _ = _geometry(node)
    area = m.FzRect()
    m.pdf_page_obj_transform(node, area, m.FzMatrix())
    box = page.rect
    edge = _SIDE * unit
    if (
        pdf.Rect(area) != crop
        or not all(map(isfinite, box))
        or box.is_empty
        or box.is_infinite
        or box.x0
        or box.y0
        or max(box.width, box.height) > 2_000_000
        or min(box.width, box.height) < 2 * edge
    ):
        raise ValueError("This page cannot hold a sticky note at every rotation.")
    return box, edge


def info(session, cancel, *, index, revision):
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
        raise ValueError("Only an unrestricted PDF can receive a note.")
    box, edge = _sheet(session.doc[index])
    guard(cancel)
    return dict(index=index, revision=revision, size=[box.width, box.height], edge=edge)


def _point(value):
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or not all(type(n) in (int, float) and 0 <= n <= 2_000_000 for n in value)
    ):
        raise ValueError(_INVALID)
    return pdf.Point(*value)


def _check_position(box, edge, point, tolerance=0):
    # /NoRotate keeps the icon upright while the anchor turns with the sheet.
    # Leaving room in every direction prevents losing the icon on a later turn.
    margin = edge - tolerance
    if not (margin <= point.x <= box.width - margin and margin <= point.y <= box.height - margin):
        raise ValueError(_INVALID)


def validate(op):
    if (
        set(op) != {"kind", "page", "comment", "point", "mark", "identifier"}
        or op["kind"] != "note"
        or op["mark"] != "note"
        or type(op["page"]) is not int
        or op["page"] < 0
        or not isinstance(op["identifier"], str)
        or not fullmatch("mark-[a-f0-9]{32}", op["identifier"])
    ):
        raise ValueError("Invalid note identity.")
    check_comment(op["comment"])
    if not op["comment"]:
        raise ValueError("Enter a note.")
    _point(op["point"])


def prepare(session, op, cancel):
    index = op["page"]
    if type(index) is not int or not 0 <= index < len(session.doc) or not allows_copy(session):
        raise ValueError(_STALE)
    guard(cancel)
    page = session.doc[index]
    anchor = _point(op.get("point"))
    box, edge = _sheet(page)
    _check_position(box, edge, anchor)
    op.update(
        point=list(anchor * ~view_rotation(page)), mark="note", identifier="mark-" + uuid4().hex
    )
    validate(op)


def apply(page, op, cancel):
    """Mutate only a disposable revision. Compare the native placement before accepting."""
    guard(cancel)
    validate(op)
    box, edge = _sheet(page)
    point = _point(op["point"])
    anchor = point * view_rotation(page)
    # Only the replayed binary32 transform may round at an exact edge.
    _check_position(box, edge, anchor, 0.0005)
    before = page.annot_xrefs()
    identifier = op["identifier"]
    if any(item[2] == identifier for item in before):
        raise ValueError("A mark on this page already has the same identity.")
    note = page.add_text_annot(point, op["comment"], icon="Note")
    # PyMuPDF creates an empty Popup by default. Remove only the new
    # annotation's responses. Any collateral change rejects this revision.
    note.delete_responses()
    page.parent.xref_set_key(note.xref, "NM", pdf.get_pdf_str(identifier))

    # The pinned binding can assign a different /Rect size from its own
    # appearance on scaled pages. Keep the raw upper left and match the
    # 16-unit appearance so the same icon is visible to PDFium and MuPDF.
    key = m.pdf_new_name("Rect")
    obj = m.pdf_annot_obj(note.this)
    raw = m.pdf_dict_get_rect(obj, key)
    m.pdf_dict_put_rect(obj, key, m.fz_make_rect(raw.x0, raw.y1 - _SIDE, raw.x0 + _SIDE, raw.y1))
    x, y = anchor
    expected = (x, y, x + edge, y + edge)
    actual = pdf.Rect(m.pdf_bound_annot(note.this))
    data = note.info
    if (
        data["content"] != op["comment"]
        or data["id"] != identifier
        or data["name"] != "Note"
        or data["title"]
        or note.has_popup
        or note.flags != 28
        or page.annot_xrefs() != before + [(note.xref, pdf.PDF_ANNOT_TEXT, identifier)]
        or not (box + (-0.0005, -0.0005, 0.0005, 0.0005)).contains(actual)
        or not all(abs(a - b) <= 0.005 for a, b in zip(actual, expected, strict=True))
    ):
        raise ValueError("The new note could not be verified on the page.")
    guard(cancel)
