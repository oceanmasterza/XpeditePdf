"""Change the graphics state for one verified image draw, without resampling."""

from contextlib import closing
from hashlib import sha256

import pymupdf as pdf

from . import placements
from .blend_modes import MODES
from .crop import _operator_end
from .engine import guard
from .number_pages import _copy
from .page_objects import page_resources
from .transparency import ensure_transparency
from .vectors import _raster

m = pdf.mupdf


def validate(op):
    if (
        set(op) - {"opacity", "blend"} != {"kind", "page", "xref", "occurrence"}
        or op["kind"] != "image_paint"
        or any(type(op[k]) is not int or op[k] < 0 for k in ("page", "xref", "occurrence"))
        or not op["xref"]
        or not {"opacity", "blend"}.intersection(op)
        or ("opacity" in op and (type(op["opacity"]) is not int or not 1 <= op["opacity"] <= 100))
        or ("blend" in op and op["blend"] not in MODES)
    ):
        raise ValueError("Select an image and choose 1–100% opacity or a blend mode.")


def apply(doc, page, op, cancel):
    validate(op)
    guard(cancel)
    draws = placements.target(page, op, cancel)
    chosen = draws[op["occurrence"]]
    if any(pdf.Rect(chosen.rect).intersects(link["from"]) for link in page.get_links()):
        raise ValueError("The selected image overlaps a link.")
    raw, end = _operator_end(page, chosen, cancel, allow_clip=True)
    before = placements._appearance(page, chosen)
    native = pdf._as_pdf_document(doc)
    owner, resources = page_resources(page)
    local = _copy(native, resources)
    states = _copy(native, m.pdf_dict_gets(local, "ExtGState"))
    if m.pdf_dict_len(states) >= 256:
        raise ValueError("Too many graphics states on this page.")
    # Keep unspecified attributes inherited from the surrounding program.
    state = m.pdf_new_dict(native, 3)
    m.pdf_dict_puts(state, "Type", m.pdf_new_name("ExtGState"))
    if "opacity" in op:
        m.pdf_dict_puts(state, "ca", m.pdf_new_real(op["opacity"] / 100))
    if "blend" in op:
        m.pdf_dict_puts(state, "BM", m.pdf_new_name(op["blend"]))
    seed = sha256(raw).hexdigest()[:24]
    for i in range(257):
        name = f"XPImage{seed}_{i}"
        if not m.pdf_dict_gets(states, name).m_internal:
            break
    else:
        raise ValueError("Cannot allocate an image graphics state.")
    m.pdf_dict_puts(states, name, state)
    m.pdf_dict_puts(local, "ExtGState", states)
    changed = (
        raw[: chosen.start]
        + f"\nq /{name} gs\n".encode()
        + raw[chosen.start : end]
        + b"\nQ\n"
        + raw[end:]
    )
    guard(cancel)
    ensure_transparency(doc)
    contents = placements.content_copy(native, owner, chosen, changed)
    m.pdf_dict_puts(owner, "Resources", local)
    m.pdf_dict_puts(owner, "Contents", contents)
    probe = doc.reload_page(page)
    after = placements.inspect(probe, cancel)
    if len(after) != len(draws) or any(
        (a.xref, a.slot, a.rect) != (b.xref, b.slot, b.rect)
        for a, b in zip(draws, after, strict=True)
    ):
        raise ValueError("Unexpected change in image placement.")
    if before == placements._appearance(probe, chosen):
        raise ValueError("No visible change to this image at preview resolution.")
    guard(cancel)


def review(session, index, cancel, change):
    if session.reason:
        raise ValueError(session.reason)
    session._check_source_pages(cancel)
    op = dict(kind="image_paint", page=index, **change)
    validate(op)
    with closing(session._candidate([*session.past, op], cancel)) as candidate:
        raster = _raster(candidate[index])
    guard(cancel)
    return dict(width=raster.width, height=raster.height), raster
