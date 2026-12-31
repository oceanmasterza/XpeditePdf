"""Copy-on-write editing for local page links. Never evaluate PDF actions."""

import re
from hashlib import sha256
from math import isfinite

import pymupdf as pdf

from .engine import guard
from .page_links import MAX_ANNOTS, MAX_ITEMS, _item, _placement, _rect
from .page_resize import _put_rect
from .vectors import _raster

m = pdf.mupdf
get = m.pdf_dict_gets
KEYS = {
    "Type",
    "Subtype",
    "Rect",
    "P",
    "Dest",
    "A",
    "Border",
    "BS",
    "C",
    "F",
    "H",
    "NM",
    "M",
    "Contents",
}


def validate(op):
    if (
        set(op) != {"kind", "page", "slot", "token", "rect", "target", "remove"}
        or op["kind"] != "edit_link"
        or any(type(op[k]) is not int for k in ("page", "slot", "target"))
        or min(op["page"], op["target"]) < 0
        or not -1 <= op["slot"] < MAX_ANNOTS
        or type(op["token"]) is not str
        or not re.fullmatch("[0-9a-f]{64}", op["token"])
        or type(op["remove"]) is not bool
        or (op["remove"] and op["slot"] < 0)
        or type(op["rect"]) is not list
        or len(op["rect"]) != 4
        or any(
            type(x) not in (int, float) or not 0 <= x <= 2_000_000 or not isfinite(x)
            for x in op["rect"]
        )
        or pdf.Rect(op["rect"]).is_empty
    ):
        raise ValueError("Select a valid link rectangle and destination.")


def inspect(doc, index, cancel):
    guard(cancel)
    if not 0 <= index < len(doc):
        raise ValueError("Choose a page in this document.")
    native = pdf._as_pdf_document(doc)
    node = m.pdf_lookup_page_obj(native, index)
    if (m.pdf_to_num(node), m.pdf_to_gen(node)) in getattr(doc, "_import_links", {}):
        raise ValueError("Save and reopen the imported pages before editing links.")
    if (
        doc.xref_get_key(doc.pdf_catalog(), "StructTreeRoot")[0] != "null"
        or get(node, "StructParents").m_internal
    ):
        raise ValueError("Tagged pages require accessible link editing.")
    placement = _placement(node)
    crop, matrix, screen = placement
    entries = get(node, "Annots")
    if entries.m_internal and not m.pdf_is_array(entries) or m.pdf_array_len(entries) > MAX_ANNOTS:
        raise ValueError("Cannot verify this page's annotations.")
    rows = []
    blocked = []
    cache = {}
    for slot in range(m.pdf_array_len(entries)):
        guard(cancel)
        link = m.pdf_array_get(entries, slot)
        area = _rect(get(link, "Rect"))
        if (
            m.pdf_to_name(get(link, "Subtype")) == "Link"
            and area in crop
            and not m.pdf_to_int64(get(link, "F")) & ~m.PDF_ANNOT_IS_PRINT
            and m.pdf_dict_len(link) <= len(KEYS)
            and all(
                m.pdf_to_name(m.pdf_dict_get_key(link, i)) in KEYS
                for i in range(m.pdf_dict_len(link))
            )
        ):
            item = _item(doc, native, node, link, placement, cache)
            if item:
                rows.append(dict(slot=slot, rect=item[:4], target=item[4]))
                continue
        blocked.append(list(area * matrix))
    if len(rows) > MAX_ITEMS:
        raise ValueError("Too many links for editing.")
    token = sha256(
        repr((index, len(doc), tuple(matrix), tuple(screen), rows, blocked)).encode()
    ).hexdigest()
    return node, entries, matrix, screen, rows, blocked, token


def review(session, index, cancel):
    if session.reason:
        raise ValueError(session.reason)
    session._check_source_pages(cancel)
    _, _, _, screen, rows, blocked, token = inspect(session.doc, index, cancel)
    raster = _raster(session.doc[index])
    guard(cancel)
    return dict(
        token=token,
        rows=rows,
        size=list(screen.br),
        blocked=len(blocked),
        obstacles=blocked,
        width=raster.width,
        height=raster.height,
    ), raster


def move_group(doc, index, token, rectangles, cancel):
    """Validate final positions together so two links can exchange places."""
    node, entries, matrix, screen, rows, blocked, current = inspect(doc, index, cancel)
    if token != current or not rectangles.keys() <= {row["slot"] for row in rows}:
        raise ValueError("The page or link changed. Review the links again.")
    expected = [dict(row, rect=rectangles.get(row["slot"], row["rect"])) for row in rows]
    for row in expected:
        guard(cancel)
        if row["slot"] not in rectangles:
            continue
        validate(dict(kind="edit_link", page=index, token=token, remove=False, **row))
        area = pdf.Rect(row["rect"])
        if (
            area not in screen
            or any(area.intersects(r) for r in blocked)
            or any(area.intersects(other["rect"]) for other in expected if other is not row)
        ):
            raise ValueError("Moved links must stay on the page and clear of other annotations.")
    updated = m.pdf_copy_array(entries)
    native = pdf._as_pdf_document(doc)
    for slot, rect in rectangles.items():
        guard(cancel)
        mark = m.pdf_copy_dict(m.pdf_array_get(entries, slot))
        _put_rect(mark, "Rect", pdf.Rect(rect) * ~matrix)
        m.pdf_dict_puts(mark, "P", node)
        m.pdf_array_put(updated, slot, m.pdf_add_object(native, mark))
    m.pdf_dict_puts(node, "Annots", updated)
    _verify_rows(expected, inspect(doc, index, cancel)[4], cancel)


def apply(doc, op, cancel):
    validate(op)
    index = op["page"]
    node, entries, matrix, screen, rows, blocked, token = inspect(doc, index, cancel)
    slot = op["slot"]
    old = next((r for r in rows if r["slot"] == slot), None)
    if op["token"] != token or (slot >= 0 and not old) or op["target"] >= len(doc):
        raise ValueError("The page or link changed. Review the links again.")
    native = pdf._as_pdf_document(doc)
    updated = m.pdf_copy_array(entries) if entries.m_internal else m.pdf_new_array(native, 1)
    area = pdf.Rect(op["rect"])
    if op["remove"]:
        m.pdf_array_delete(updated, slot)
    else:
        if area not in screen:
            raise ValueError("Keep the entire link on the page.")
        if not old or old["rect"] != op["rect"]:
            if any(
                area.intersects(pdf.Rect(r))
                for r in blocked + [r["rect"] for r in rows if r["slot"] != slot]
            ):
                raise ValueError("This rectangle overlaps another annotation or link.")
        if old:
            if old["target"] == op["target"] and old["rect"] == op["rect"]:
                raise ValueError("Move the link or change its destination.")
            mark = m.pdf_copy_dict(m.pdf_array_get(entries, slot))
        else:
            if len(rows) >= MAX_ITEMS or m.pdf_array_len(updated) >= MAX_ANNOTS:
                raise ValueError("No room for another link.")
            mark = m.pdf_new_dict(native, 6)
            for key, name in (("Type", "Annot"), ("Subtype", "Link")):
                m.pdf_dict_puts(mark, key, m.pdf_new_name(name))
            border = m.pdf_new_array(native, 3)
            for _ in range(3):
                m.pdf_array_push(border, m.pdf_new_int(0))
            m.pdf_dict_puts(mark, "Border", border)
        if not old or old["rect"] != op["rect"]:
            _put_rect(mark, "Rect", area * ~matrix)
        if not old or old["target"] != op["target"]:
            dest = m.pdf_new_array(native, 2)
            m.pdf_array_push(dest, m.pdf_lookup_page_obj(native, op["target"]))
            m.pdf_array_push(dest, m.pdf_new_name("Fit"))
            m.pdf_dict_dels(mark, "A")
            m.pdf_dict_puts(mark, "Dest", dest)
        m.pdf_dict_puts(mark, "P", node)
        ref = m.pdf_add_object(native, mark)
        if old:
            m.pdf_array_put(updated, slot, ref)
        else:
            slot = m.pdf_array_len(updated)
            m.pdf_array_push(updated, ref)
    m.pdf_dict_puts(node, "Annots", updated)
    after = inspect(doc, index, cancel)[4]
    expected = [r.copy() for r in rows if r["slot"] != slot]
    if op["remove"]:
        for row in expected:
            if row["slot"] > slot:
                row["slot"] -= 1
    else:
        expected.append(dict(slot=slot, rect=op["rect"], target=op["target"]))
        expected.sort(key=lambda r: r["slot"])
    _verify_rows(expected, after, cancel)


def _verify_rows(expected, after, cancel):
    if len(expected) != len(after) or any(
        a["slot"] != b["slot"]
        or a["target"] != b["target"]
        or any(abs(x - y) > 0.02 for x, y in zip(a["rect"], b["rect"], strict=True))
        for a, b in zip(expected, after, strict=True)
    ):
        raise ValueError("Cannot verify the updated links.")
    guard(cancel)


def verify(doc, staged, past, cancel):
    from .history import reindex
    from .stream_check import stream_document

    pages = {}
    for op in past:
        if op["kind"] == "edit_link" or (
            op.get("format_version") == 3 and op["appearance"].get("word_link")
        ):
            pages[op["page"]] = True
        else:
            pages = reindex(pages, op)
    if pages:
        with stream_document(staged, next(iter(pages))) as probe:
            for index in pages:
                if inspect(doc, index, cancel)[4:6] != inspect(probe, index, cancel)[4:6]:
                    raise ValueError("Link rectangles or destinations changed while saving.")
