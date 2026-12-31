"""Isolate a single directly painted image without rewriting adjacent PDF operators."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256

import pymupdf as pdf

from .page_objects import page_resources, view_rotation

m = pdf.mupdf
MAX_CONTENT = 16 * 1024**2
MAX_DRAWS = 4096


@dataclass(frozen=True)
class Draw:
    xref: int
    slot: int
    stream: int
    start: int
    end: int
    rect: tuple
    width: int
    height: int
    transform: tuple


class _ImageGeometry(m.FzDevice2):
    """Recover faint placements omitted by the structured text device."""

    def __init__(self, rotation, cancel):
        super().__init__()
        self.unrotate = ~rotation
        self.cancel = cancel
        self.rows = []
        self.failed = False
        self.use_virtual_fill_image()

    def fill_image(self, ctx, image, ctm, alpha, *args):
        if self.failed:
            return
        try:
            _check(self.cancel)
            if len(self.rows) >= MAX_DRAWS or not 0 < alpha <= 1:
                self.failed = True
                return
            matrix = pdf.Matrix(ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f) * self.unrotate
            self.rows.append(
                dict(
                    width=image.w,
                    height=image.h,
                    bbox=tuple(pdf.Rect(0, 0, 1, 1) * matrix),
                    transform=tuple(matrix),
                    alpha=alpha,
                )
            )
        except Exception:
            # Never propagate Python exceptions through a native device callback.
            self.failed = True


def _faint_images(page, rotation, positions, cancel):
    device = _ImageGeometry(rotation, cancel)
    cookie = m.FzCookie()
    source = page.parent.this.fz_load_page(page.number)
    m.fz_run_page_contents(source, device, m.FzMatrix(1, 0, 0, 1, 0, 0), cookie)
    m.fz_close_device(device)
    _check(cancel)
    visible = [r for r in device.rows if r["alpha"] >= 0.5]
    if (
        device.failed
        or cookie.errors()
        or cookie.incomplete()
        or len(visible) != len(positions)
        or any(
            a["width"] != b["width"]
            or a["height"] != b["height"]
            or max(abs(x - y) for x, y in zip(a["transform"], b["transform"], strict=True)) > 0.02
            for a, b in zip(visible, positions, strict=True)
        )
    ):
        raise ValueError("Cannot verify translucent image placement.")
    return device.rows


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Image change cancelled.")


def _calls(raw, cancel):
    """Use MuPDF's lexer. Strings, comments and escaped delimiters are not operators."""
    buf = pdf.JM_BufferFromBytes(raw)
    stm = m.fz_open_buffer(buf)
    lex = m.PdfLexbuf(m.PDF_LEXBUF_SMALL)
    previous = None
    count = 0
    while True:
        if count % 512 == 0:
            _check(cancel)
        count += 1
        kind = m.pdf_lex(stm, lex)
        if kind == m.PDF_TOK_EOF:
            break
        if kind == m.PDF_TOK_ERROR:
            raise ValueError("The page contains an invalid content stream.")
        if kind == m.PDF_TOK_KEYWORD:
            op = lex.m_internal.scratch
            if op == "BI":
                raise ValueError("Inline images prevent reliable placement selection.")
            if op == "Do":
                if previous is None:
                    raise ValueError("Cannot identify the image resource operand.")
                name, end = previous
                # Only accept a literal, unescaped resource name. The recorded
                # range must exactly cover the token excluding any comments.
                if not name.isascii() or not name or "#" in name:
                    raise ValueError("Unusual image resource name.")
                start = end - len(name) - 1
                if start < 0 or raw[start:end] != b"/" + name.encode("ascii"):
                    raise ValueError("Cannot verify an escaped image resource name.")
                yield name, start, end
        previous = (lex.m_internal.scratch, m.fz_tell(stm)) if kind == m.PDF_TOK_NAME else None


def _resources(page):
    owner, resources = page_resources(page)
    return owner, resources, m.pdf_dict_gets(resources, "XObject")


def inspect(page, cancel=None):
    """Match each native image geometry with the corresponding named Do.

    get_image_rects matches by digest, which is insufficient when two distinct
    image objects decode to the same pixels. Resolve resource names instead.
    """
    doc = page.parent
    _, _, objects = _resources(page)
    operations = []
    total = 0
    streams = page.get_contents()
    if len(streams) > 2048:
        raise ValueError("Too many content streams for individual placement editing.")
    for slot, stream in enumerate(streams):
        _check(cancel)
        raw = doc.xref_stream(stream)
        if raw is None:
            raise ValueError("Missing page content.")
        total += len(raw)
        if total > MAX_CONTENT:
            raise ValueError("This page is too large for individual placement editing.")
        for name, start, end in _calls(raw, cancel):
            obj = m.pdf_dict_gets(objects, name)
            xref = m.pdf_to_num(obj)
            if not xref or m.pdf_to_name(m.pdf_dict_gets(obj, "Subtype")) != "Image":
                raise ValueError("Form or unknown XObjects prevent individual placement editing.")
            operations.append((xref, slot, stream, start, end))
            if len(operations) > MAX_DRAWS:
                raise ValueError("Too many image placements on this page.")
    _check(cancel)
    positions = page.get_image_info()
    rotation = view_rotation(page)
    if len(positions) < len(operations):
        positions = _faint_images(page, rotation, positions, cancel)
    if len(positions) != len(operations):
        raise ValueError("Cannot match all image calls to the displayed page.")
    result = []
    for op, info in zip(operations, positions, strict=True):
        width, height = info["width"], info["height"]
        if (str(width), str(height)) != tuple(
            doc.xref_get_key(op[0], k)[1] for k in ("Width", "Height")
        ):
            raise ValueError("Image dimensions do not match the resource.")
        rect = pdf.Rect(info["bbox"]) * rotation
        if not rect.is_valid or rect.is_empty or rect.is_infinite:
            raise ValueError("Unsupported image bounds.")
        result.append(Draw(*op, tuple(rect), width, height, tuple(info["transform"])))
    return result


def coincident(draws):
    return {box for box, count in Counter(i.rect for i in draws).items() if count > 1}


def check_resource(doc, xref):
    # An OBJR can describe the object itself and a Figure can describe an
    # ancestor of a marked-content span. Neither must emit a metatext event.
    if (
        doc.xref_get_key(doc.pdf_catalog(), "StructTreeRoot")[0] != "null"
        or doc.xref_get_key(xref, "StructParent")[0] != "null"
    ):
        raise ValueError(
            "Tagged PDF. Replacing this image could break an accessible label or description."
        )
    if {"Metadata", "AF", "OPI", "PieceInfo"} & set(doc.xref_get_keys(xref)):
        raise ValueError("Cannot preserve linked image metadata or associated files.")
    for key in ("Mask", "SMask", "ImageMask", "SMaskInData", "OC", "Alternates"):
        value = doc.xref_get_key(xref, key)
        if value[0] == "null":
            continue
        if key == "ImageMask" and value == ("bool", "false"):
            continue
        if key == "SMaskInData" and value == ("int", "0"):
            continue
        raise ValueError("Masked or conditional images cannot be replaced safely.")


def supported(page, draw, ambiguous):
    if draw.rect in ambiguous:
        raise ValueError("Several images share this exact position. Cannot select one reliably.")
    check_resource(page.parent, draw.xref)
    if set(page.parent.xref_get_keys(draw.stream)) - {"Length", "Filter", "DecodeParms"}:
        raise ValueError("This drawing stream has metadata or unsupported properties.")
    if not pdf.Rect(draw.rect).intersects(page.rect):
        raise ValueError("The requested placement is outside the page.")


def target(page, op, cancel):
    draws = inspect(page, cancel)
    pos = op["occurrence"]
    if type(pos) is not int or not 0 <= pos < len(draws) or draws[pos].xref != op["xref"]:
        raise ValueError("The selected image placement no longer matches this page.")
    supported(page, draws[pos], coincident(draws))
    return draws


def _appearance(page, draw):
    # Display lists still include fully occluded or clipped drawings. Refuse
    # to report an edit if it has no observable effect at review resolution.
    clip = pdf.Rect(draw.rect) & page.rect
    scale = min(2.0, 1536 / max(clip.width, clip.height))
    pixmap = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=clip, alpha=False)
    return sha256(pixmap.samples_mv).digest()


def content_copy(native, owner, chosen, changed):
    """Replace only this content slot, even if several slots share one stream."""
    stream = m.pdf_add_stream(native, pdf.JM_BufferFromBytes(changed), m.pdf_new_dict(native, 1), 0)
    contents = m.pdf_dict_gets(owner, "Contents")
    if m.pdf_is_array(contents):
        updated = m.pdf_copy_array(contents)
        m.pdf_array_put(updated, chosen.slot, stream)
    else:
        updated = stream
    return updated


def replace(page, op, ref, cancel):
    """Copy both PDF containers and replace exactly one name in one stream slot."""
    draws = target(page, op, cancel)
    pos = op["occurrence"]
    chosen = draws[pos]
    before = _appearance(page, chosen)
    _check(cancel)
    doc = page.parent
    native = pdf._as_pdf_document(doc)
    owner, resources, objects = _resources(page)
    local = m.pdf_copy_dict(resources)
    linked = m.pdf_copy_dict(objects)
    for suffix in range(1, 8193):
        name = f"AstraImage{suffix}"
        if m.pdf_is_null(m.pdf_dict_gets(linked, name)):
            break
    else:
        raise ValueError("Cannot allocate an unused image resource name.")
    m.pdf_dict_puts(linked, name, ref)
    m.pdf_dict_puts(local, "XObject", linked)
    raw = doc.xref_stream(chosen.stream)
    changed = raw[: chosen.start] + b"/" + name.encode("ascii") + raw[chosen.end :]
    updated = content_copy(native, owner, chosen, changed)
    _check(cancel)
    m.pdf_dict_puts(owner, "Resources", local)
    m.pdf_dict_puts(owner, "Contents", updated)
    # Discard PyMuPDF's cached image geometry before verifying the mutation.
    probe = doc.reload_page(page)
    after = inspect(probe, cancel)
    if len(after) != len(draws):
        raise ValueError("Image replacement changed the number of placements.")
    for index, (old, new) in enumerate(zip(draws, after, strict=True)):
        expected = m.pdf_to_num(ref) if index == pos else old.xref
        if (
            new.xref != expected
            or max(abs(a - b) for a, b in zip(old.rect, new.rect, strict=True)) > 0.02
        ):
            raise ValueError("Image replacement changed an unexpected placement.")
    _check(cancel)
    if before == _appearance(probe, chosen):
        raise ValueError(
            "No visible image change at preview resolution. The placement may be hidden, "
            "clipped, or identical to the new image."
        )
