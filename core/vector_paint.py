"""Read and locally override simple path alpha and PDF blend modes."""

import re
from hashlib import sha256
from math import isfinite

import pymupdf as pdf

from .blend_modes import MODES
from .number_pages import _copy
from .page_objects import page_resources
from .placements import content_copy
from .transparency import ensure_transparency

m = pdf.mupdf
DEFAULT = (1.0, 1.0, "Normal")
ERROR = "Complex graphics states prevent safe path editing."


def read(resources, args, state):
    if len(args) != 1 or not re.fullmatch(rb"/[a-zA-Z0-9_.-]{1,127}", args[0][0]):
        raise ValueError(ERROR)
    table = m.pdf_dict_gets(resources, "ExtGState")
    item = m.pdf_dict_gets(table, args[0][0][1:].decode())
    if not m.pdf_is_dict(item) or m.pdf_is_stream(item) or m.pdf_dict_len(item) > 4:
        raise ValueError(ERROR)
    values = dict(zip(("ca", "CA", "BM"), state, strict=True))
    for i in range(m.pdf_dict_len(item)):
        key = m.pdf_to_name(m.pdf_dict_get_key(item, i))
        val = m.pdf_dict_get_val(item, i)
        if key in ("ca", "CA") and m.pdf_is_number(val):
            alpha = m.pdf_to_real(val)
            if not isfinite(alpha) or not 0 <= alpha <= 1:
                raise ValueError(ERROR)
            values[key] = alpha
        elif key == "BM" and m.pdf_to_name(val) in MODES:
            values[key] = m.pdf_to_name(val)
        elif key != "Type" or m.pdf_to_name(val) != "ExtGState":
            raise ValueError(ERROR)
    return tuple(values.values())


def validate(op):
    if (
        "opacity" in op
        and (type(op["opacity"]) is not int or not 1 <= op["opacity"] <= 100)
        or "blend" in op
        and op["blend"] not in MODES
        or any(k in op for k in ("order", "grouping", "node"))
        or op["remove"]
        or op.get("scale_y", 100) != 100
        or (op["dx"], op["dy"], op["angle"], op["scale"]) != (0, 0, 0, 100)
    ):
        raise ValueError("Change opacity or blend mode separately from other edits.")


def update(state, op):
    fill, stroke, mode = state
    if "opacity" in op:
        fill = stroke = m.pdf_to_real(m.pdf_new_real(op["opacity"] / 100))
    return fill, stroke, op.get("blend", mode)


def apply(doc, page, paths, indices, op, cancel):
    from .vectors import _raster, guard, inspect

    links = page.get_links()
    for i in indices:
        pad = max(0.25, paths[i].width / 2)
        area = paths[i].bounds() + (-pad, -pad, pad, pad)
        if any(area.intersects(link["from"]) for link in links):
            raise ValueError("This artwork overlaps a link.")
    before = sha256(_raster(page).samples).digest()
    ensure_transparency(doc)
    native = pdf._as_pdf_document(doc)
    owner, resources = page_resources(page)
    local = _copy(native, resources)
    table = _copy(native, m.pdf_dict_gets(local, "ExtGState"))
    names = {}

    def instruction(state):
        if state not in names:
            if m.pdf_dict_len(table) >= 256:
                raise ValueError("Too many graphics states on this page.")
            name = "XPArt" + sha256(repr(state).encode()).hexdigest()[:24]
            if m.pdf_dict_gets(table, name).m_internal:
                if (
                    read(local, [(b"/" + name.encode(), 0)], DEFAULT) != state
                    or m.pdf_dict_len(m.pdf_dict_gets(table, name)) != 4
                ):
                    raise ValueError("Conflicting graphics state resource.")
            else:
                entry = m.pdf_new_dict(native, 4)
                for key, value in (
                    ("Type", "ExtGState"),
                    ("ca", state[0]),
                    ("CA", state[1]),
                    ("BM", state[2]),
                ):
                    m.pdf_dict_puts(
                        entry,
                        key,
                        m.pdf_new_name(value) if isinstance(value, str) else m.pdf_new_real(value),
                    )
                m.pdf_dict_puts(table, name, entry)
            names[state] = b" /" + name.encode() + b" gs "
        return names[state]

    slots = {}
    for i in indices:
        slots.setdefault(paths[i].slot, []).append(paths[i])
    for members in slots.values():
        guard(cancel)
        first = members[0]
        raw = doc.xref_stream(first.stream)
        pieces = []
        last = 0
        for path in members:
            start = path.parts[0][0]
            pieces.extend(
                (
                    raw[last:start],
                    instruction(update(path.state, op)),
                    raw[start : path.end],
                    instruction(path.state),
                )
            )
            last = path.end
        pieces.append(raw[last:])
        m.pdf_dict_puts(owner, "Contents", content_copy(native, owner, first, b"".join(pieces)))
    m.pdf_dict_puts(local, "ExtGState", table)
    m.pdf_dict_puts(owner, "Resources", local)
    fresh = doc.reload_page(page)
    _, after = inspect(fresh, cancel)
    if len(paths) != len(after):
        raise ValueError("Unexpected path count after changing paint.")
    for i, (old, new) in enumerate(zip(paths, after, strict=True)):
        expected = update(old.state, op) if i in indices else old.state
        if (
            old.public() != new.public()
            or old.paint != new.paint
            or old.style[:-2] != new.style[:-2]
            or expected[2] != new.state[2]
            or any(abs(a - b) > 1e-6 for a, b in zip(expected[:2], new.state[:2], strict=True))
        ):
            raise ValueError("Unexpected change to the artwork.")
    if sha256(_raster(fresh).samples).digest() == before:
        raise ValueError("This paint change has no visible effect at preview resolution.")
    guard(cancel)
