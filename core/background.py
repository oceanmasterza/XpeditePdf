"""Paint a removable solid background underneath the original page programs."""

import re
from contextlib import closing
from hashlib import sha256

import pymupdf as pdf

from .number_pages import _copy, _stream
from .page_crop import _geometry
from .page_objects import page_resources
from .transparency import ensure_transparency
from .vectors import _raster, guard

m = pdf.mupdf
PREFIX = b"%XpeditePdf-Background-1 "
NUMBER = rb"-?[0-9]+\.[0-9]{6}"
BODY = re.compile(
    rb"q\n/XPBackground[0-9a-f]{24} gs\n"
    + (NUMBER + b" ") * 3
    + rb"rg\n"
    + (NUMBER + b" ") * 4
    + rb"re f\nQ\n"
)


def validate(op):
    if (
        set(op) != {"kind", "page", "first", "last", "color", "opacity", "remove"}
        or op["kind"] != "background"
        or any(type(op[k]) is not int for k in ("first", "last", "page", "opacity"))
        or not 0 <= op["first"] <= op["page"] < op["last"]
        or not 1 <= op["opacity"] <= 100
        or type(op["remove"]) is not bool
        or type(op["color"]) is not str
        or not re.fullmatch("#[0-9a-fA-F]{6}", op["color"])
    ):
        raise ValueError(
            "Choose a range including the current page, a #RRGGBB color and 1–100% opacity."
        )


def existing(doc, ref):
    # Bound reads even if the first page program is a large scanned image.
    native = pdf._as_pdf_document(doc)
    stream = m.pdf_open_stream_number(native, ref)
    data = bytearray()
    for _ in range(512):
        ch = m.fz_read_byte(stream)
        if ch < 0:
            break
        data.append(ch)
        if len(data) <= len(PREFIX) and data[-1] != PREFIX[len(data) - 1]:
            return False
    if len(data) == 512:
        raise ValueError("Oversized background stream.")
    if not data.startswith(PREFIX):
        return False
    checksum, _, body = data[len(PREFIX) :].partition(b"\n")
    if not BODY.fullmatch(body) or sha256(body).hexdigest().encode() != checksum:
        raise ValueError("A modified background cannot be safely replaced.")
    return True


def paint(page, op, cancel):
    doc = page.parent
    native = pdf._as_pdf_document(doc)
    owner, resources = page_resources(page)
    box = _geometry(owner)[0]
    body = m.pdf_dict_gets(owner, "Contents")
    array = m.pdf_is_array(body)
    count = m.pdf_array_len(body) if array else int(bool(body.m_internal))
    if count > 4096:
        raise ValueError("Too many page content streams.")
    contents = m.pdf_new_array(native, count + 1)
    if not op["remove"]:
        local = _copy(native, resources)
        states = _copy(native, m.pdf_dict_gets(local, "ExtGState"))
        # Reuse only a plain matching fill alpha. Never mutate an existing
        # state, which may also be referenced from unrelated content.
        for salt in range(257):
            seed = f"{page.xref}/{op['opacity']}/{salt}".encode()
            name = "XPBackground" + sha256(seed).hexdigest()[:24]
            alpha = m.pdf_dict_gets(states, name)
            if not alpha.m_internal:
                alpha = m.pdf_new_dict(native, 2)
                m.pdf_dict_puts(alpha, "Type", m.pdf_new_name("ExtGState"))
                m.pdf_dict_puts(alpha, "ca", m.pdf_new_real(op["opacity"] / 100))
                m.pdf_dict_puts(states, name, alpha)
                break
            if (
                m.pdf_is_dict(alpha)
                and not m.pdf_is_stream(alpha)
                and m.pdf_dict_len(alpha) == 2
                and m.pdf_to_name(m.pdf_dict_gets(alpha, "Type")) == "ExtGState"
                and abs(m.pdf_to_real(m.pdf_dict_gets(alpha, "ca")) - op["opacity"] / 100) < 1e-7
            ):
                break
        else:
            raise ValueError("Background resource names already in use.")
        m.pdf_dict_puts(local, "ExtGState", states)
        rgb = " ".join(f"{v / 255:.6f}" for v in bytes.fromhex(op["color"][1:]))
        rect = " ".join(f"{v:.6f}" for v in (box.x0, box.y0, box.width, box.height))
        program = f"q\n/{name} gs\n{rgb} rg\n{rect} re f\nQ\n".encode()
        data = PREFIX + sha256(program).hexdigest().encode() + b"\n" + program
        m.pdf_array_push(contents, _stream(native, data))
        m.pdf_dict_puts(owner, "Resources", local)
    found = False
    for i in range(count):
        guard(cancel)
        item = m.pdf_array_get(body, i) if array else body
        if not m.pdf_is_stream(item) or m.pdf_dict_gets(item, "F").m_internal:
            raise ValueError("Unsupported page content.")
        if i == 0 and existing(doc, m.pdf_to_num(item)):
            found = True
            continue
        m.pdf_array_push(contents, item)
    if op["remove"] and not found:
        raise ValueError(f"Page {page.number + 1} has no removable XpeditePdf background.")
    m.pdf_dict_puts(owner, "Contents", contents)


def apply(doc, op, cancel, progress=None):
    validate(op)
    if op["last"] > len(doc):
        raise ValueError("Choose pages within this document.")
    if not op["remove"]:
        ensure_transparency(doc)
    for index in range(op["first"], op["last"]):
        guard(cancel)
        paint(doc[index], op, cancel)
        if progress:
            progress(index - op["first"] + 1, op["last"] - op["first"])
    guard(cancel)


def review(session, index, cancel, change):
    if session.reason:
        raise ValueError(session.reason)
    session._check_source_pages(cancel)
    op = dict(kind="background", page=index, **change)
    validate(op)
    if op["last"] > len(session.doc):
        raise ValueError("Choose pages within this document.")
    op.update(first=index, last=index + 1)
    with closing(session._candidate([*session.past, op], cancel)) as candidate:
        raster = _raster(candidate[index])
    guard(cancel)
    return dict(width=raster.width, height=raster.height), raster
