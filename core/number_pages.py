"""Add fixed page numbers to a disposable working document.

Keep old content streams intact between two new streams. The first saves
graphics state, the last restores it and draws upright text in displayed
physical points. Copy the resource and font dictionaries before installing
the new font. Nothing in this module writes the original PDF.
"""

from hashlib import sha256
from math import isfinite

import pymupdf as pdf

from .engine import guard, restrictions
from .ink import check_ink
from .number_options import label, validate
from .page_crop import _geometry
from .page_objects import check_rotation, page_resources, page_text, view_rotation

m = pdf.mupdf
HEAD = b"q\n"
FONT_PREFIX = "AstraNumber"
_FONT = dict(Type="Font", Subtype="Type1", BaseFont="Helvetica", Encoding="WinAnsiEncoding")
_SIZE = 11
_MAX_CONTENT = 8 * 1024 * 1024
_UNSAFE = "Cannot isolate the existing drawing commands safely."
_RESOURCES = "Cannot preserve this page's existing resources."
_FIT = "The number does not fit this page. Choose a shorter label or a different range."
_OCCUPIED = "This margin is occupied. Choose a different position or range."
_FAILED = "Could not verify a visible, selectable number."


def _program(native, body, used, cancel):
    # A Q underflow could consume our opening q. A surviving q, BT or
    # marked-content scope could transform, clip or hide the new number.
    # Use the native lexer so strings and comments cannot look like commands.
    source = m.pdf_open_contents_stream(native, body)
    stream = m.fz_open_null_filter(source, _MAX_CONTENT + 1, 0)
    lex = m.PdfLexbuf(m.PDF_LEXBUF_SMALL)
    count = graphics = marked = text = compatibility = 0
    containers = []
    while True:
        if count % 512 == 0:
            guard(cancel)
        count += 1
        kind = m.pdf_lex(stream, lex)
        if kind == m.PDF_TOK_EOF:
            break
        if kind in (m.PDF_TOK_ERROR, m.PDF_TOK_OPEN_BRACE, m.PDF_TOK_CLOSE_BRACE):
            raise ValueError(_UNSAFE)
        if kind in (m.PDF_TOK_OPEN_ARRAY, m.PDF_TOK_OPEN_DICT):
            if len(containers) == 128:
                raise ValueError(_UNSAFE)
            close = m.PDF_TOK_CLOSE_ARRAY if kind == m.PDF_TOK_OPEN_ARRAY else m.PDF_TOK_CLOSE_DICT
            containers.append(close)
        elif kind in (m.PDF_TOK_CLOSE_ARRAY, m.PDF_TOK_CLOSE_DICT):
            if not containers or containers.pop() != kind:
                raise ValueError(_UNSAFE)
        if kind == m.PDF_TOK_NAME:
            name = lex.m_internal.scratch
            if name.startswith(FONT_PREFIX):
                used.add(name)
                if len(used) > 4096:
                    raise ValueError(_RESOURCES)
            continue
        if kind != m.PDF_TOK_KEYWORD:
            continue
        if containers:
            raise ValueError(_UNSAFE)
        op = lex.m_internal.scratch
        if op == "q":
            graphics += 1
        elif op == "Q":
            graphics -= 1
        elif op == "BT":
            text += 1
        elif op == "ET":
            text -= 1
        elif op in ("BMC", "BDC"):
            marked += 1
        elif op == "EMC":
            marked -= 1
        elif op == "BX":
            compatibility += 1
        elif op == "EX":
            compatibility -= 1
        elif op in ("BI", "ID", "EI"):
            raise ValueError("Inline image data prevents safe page numbering.")
        if not (
            0 <= graphics < 128
            and 0 <= marked <= 128
            and 0 <= compatibility <= 128
            and 0 <= text <= 1
        ):
            raise ValueError(_UNSAFE)
    if (
        source.m_internal.error
        or stream.m_internal.error
        or m.fz_tell(stream) > _MAX_CONTENT
        or containers
        or graphics
        or text
        or marked
        or compatibility
    ):
        raise ValueError(_UNSAFE)


def _stream(native, data):
    return m.pdf_add_stream(native, pdf.JM_BufferFromBytes(data), m.pdf_new_dict(native, 1), 0)


def _contents(native, owner, used, cancel, *, head=HEAD):
    body = m.pdf_dict_gets(owner, "Contents")
    array = m.pdf_is_array(body)
    count = m.pdf_array_len(body) if array else int(bool(body.m_internal))
    if count > 4096:
        raise ValueError(_UNSAFE)
    result = m.pdf_new_array(native, count + 2)
    m.pdf_array_push(result, _stream(native, head))
    for i in range(count):
        guard(cancel)
        item = m.pdf_array_get(body, i) if array else body
        if not m.pdf_is_stream(item) or m.pdf_dict_gets(item, "F").m_internal:
            raise ValueError(_UNSAFE)
        m.pdf_array_push(result, item)
    if count:
        _program(native, body, used, cancel)
    return result


def _copy(native, table):
    if not table.m_internal:
        return m.pdf_new_dict(native, 1)
    if not m.pdf_is_dict(table) or m.pdf_is_stream(table) or m.pdf_dict_len(table) > 256:
        raise ValueError(_RESOURCES)
    return m.pdf_copy_dict(table)


def _position(page, node, text, position, face):
    crop, _, _, _, _ = _geometry(node)
    area, transform = m.FzRect(), m.FzMatrix()
    m.pdf_page_obj_transform(node, area, transform)
    box = page.rect
    width = face.text_length(text, fontsize=_SIZE)
    if (
        pdf.Rect(area) != crop
        or not all(map(isfinite, box))
        or box.x0
        or box.y0
        or max(box.width, box.height) > 2_000_000
        or box.height < 64
        or box.width < width + 48
    ):
        raise ValueError(_FIT)
    edge, align = position.split("-")
    space = box.width - width
    x = {"left": 24, "center": space / 2, "right": space - 24}[align]
    y = 32 if edge == "top" else box.height - 32
    # Include ascenders, descenders and a small clearance around the run.
    clip = pdf.Rect(x - 2, y - 14, x + width + 2, y + 6)
    # Native page transform goes from PDF user space to top-left display
    # coordinates. Invert it only after placing a right-handed text matrix.
    desired = pdf.Matrix(1, 0, 0, -1, x, y)
    transform = pdf.Matrix(transform)
    matrix = desired * ~transform
    if (
        not all(map(isfinite, matrix))
        or not matrix.is_rectilinear
        or any(abs(a - b) > 0.01 for a, b in zip(desired, matrix * transform, strict=True))
    ):
        raise ValueError(_FIT)
    return clip, " ".join(f"{n:.10f}" for n in matrix), transform


def _clear_annotations(node, clip, transform, cancel):
    # Even white or display-hidden appearances can hide part of the number
    # in print. Keep interactive regions (including borderless links) clear.
    items = m.pdf_dict_gets(node, "Annots")
    rect = m.pdf_new_name("Rect")
    for i in range(m.pdf_array_len(items)):
        guard(cancel)
        item = m.pdf_array_get(items, i)
        box = pdf.Rect(m.pdf_dict_get_rect(item, rect)) * transform
        flags = m.pdf_to_int(m.pdf_dict_gets(item, "F"))
        if flags & (pdf.PDF_ANNOT_IS_NO_ROTATE | pdf.PDF_ANNOT_IS_NO_ZOOM):
            # A fixed icon may stay upright about an edge on a rotated page.
            side = max(box.width, box.height)
            box += (-side, -side, side, side)
        if box.intersects(clip):
            raise ValueError(_OCCUPIED)


def _review(page, clip, expected, cancel):
    guard(cancel)
    pixels = page.get_pixmap(
        matrix=pdf.Matrix(2, 2), colorspace=pdf.csRGB, clip=clip, alpha=False, annots=True
    ).samples
    guard(cancel)
    flags = pdf.TEXT_PRESERVE_WHITESPACE | pdf.TEXT_INHIBIT_SPACES | pdf.TEXT_MEDIABOX_CLIP
    area = clip * ~view_rotation(page)
    extracted = page_text(page, "text", flags=flags, clip=area)
    guard(cancel)
    if not pixels:
        raise ValueError(_FAILED)
    if expected is None:
        if pixels.count(255) != len(pixels) or extracted:
            raise ValueError(_OCCUPIED)
        # Some readers still select clipped glyphs and glyphs hidden by an
        # empty /ActualText. Keep our margin clip, ignore both PDF effects.
        underlying = (flags | pdf.TEXT_IGNORE_ACTUALTEXT) & ~pdf.TEXT_MEDIABOX_CLIP
        if page_text(page, "text", flags=underlying, clip=area):
            raise ValueError(_OCCUPIED)
        guard(cancel)
    elif extracted.removesuffix("\n") != expected or not any(
        max(pixels[i : i + 3]) <= 64 for i in range(0, len(pixels), 3)
    ):
        raise ValueError(_FAILED)


def _number(page, text, position, face, font, cancel, op):
    from .watermark import locate, marked, pixels, placement

    doc = page.parent
    native = pdf._as_pdf_document(doc)
    check_rotation(page)
    check_ink(page, cancel)
    node, resources = page_resources(page)
    if m.pdf_dict_gets(node, "StructParents").m_internal:
        raise ValueError("Tagged pages cannot be numbered safely.")
    category = None
    size = _SIZE
    watermark = "watermark" in op
    if watermark:
        category = "watermark"
        matrix, size, clip = placement(page, node, text, op["angle"], face)
        before = pixels(page, clip)
    else:
        if "template" in op:
            category = "header" if position.startswith("top-") else "footer"
        clip, matrix, transform = _position(page, node, text, position, face)
        _clear_annotations(node, clip, transform, cancel)
    if category and category in locate(native, node, cancel):
        raise ValueError(f"Remove the existing {category} first.")
    local = _copy(native, resources)
    fonts = _copy(native, m.pdf_dict_gets(local, "Font"))
    used = {m.pdf_to_name(m.pdf_dict_get_key(fonts, i)) for i in range(m.pdf_dict_len(fonts))}
    if watermark:
        states = _copy(native, m.pdf_dict_gets(local, "ExtGState"))
        used.update(
            m.pdf_to_name(m.pdf_dict_get_key(states, i)) for i in range(m.pdf_dict_len(states))
        )
    contents = _contents(native, node, used, cancel)
    if not watermark:
        _review(page, clip, None, cancel)
    # Also avoid accidentally satisfying an undeclared, ordinary short alias
    # in a nested form which falls back to the page font dictionary.
    seed = f"{page.xref} {matrix} {text}".encode("ascii")
    stem = FONT_PREFIX + sha256(seed).hexdigest()[:24]
    name = stem
    suffix = 0
    while name in used:
        suffix += 1
        name = f"{stem}_{suffix}"
    paint = "0 g"
    if watermark:
        if m.pdf_dict_len(states) >= 256:
            raise ValueError(_RESOURCES)
        alpha = m.pdf_new_dict(native, 2)
        m.pdf_dict_puts(alpha, "Type", m.pdf_new_name("ExtGState"))
        m.pdf_dict_puts(alpha, "ca", m.pdf_new_real(op["opacity"] / 100))
        m.pdf_dict_puts(states, name, alpha)
        m.pdf_dict_puts(local, "ExtGState", states)
        paint = f"/{name} gs\n0.35 g"
    # Hex keeps user text (including delimiters and escapes) inside one string.
    tail = (
        f"\nn Q\nq\n{paint}\nBT\n/{name} {size} Tf\n{matrix} Tm\n"
        f"<{text.encode('ascii').hex()}> Tj\nET\nQ\n"
    ).encode("ascii")
    if category:
        tail = marked(category, tail)
    m.pdf_array_push(contents, _stream(native, tail))
    m.pdf_dict_puts(fonts, name, font)
    m.pdf_dict_puts(local, "Font", fonts)
    if m.pdf_dict_len(fonts) > 256 or m.pdf_dict_len(local) > 256:
        raise ValueError(_RESOURCES)
    guard(cancel)
    m.pdf_dict_puts(node, "Resources", local)
    m.pdf_dict_puts(node, "Contents", contents)
    # Both queries build fresh devices from this page's current dictionary.
    # reload_page cannot recycle pages still held by the replay dispatcher.
    if watermark:
        if before == pixels(page, clip):
            raise ValueError("The watermark is not visible. Try a different angle or opacity.")
    else:
        _review(page, clip, text, cancel)
    if category and category not in locate(native, node, cancel):
        raise ValueError("Could not confirm removable text.")
    if doc.is_repaired:
        raise ValueError(_FAILED)


def apply(doc, op, cancel, progress=None):
    """Only for an isolated candidate. Discard it on any exception or cancellation."""
    guard(cancel)
    validate(op, len(doc))
    required = pdf.PDF_PERM_MODIFY | pdf.PDF_PERM_COPY
    if restrictions(doc) or doc.permissions & required != required:
        raise ValueError("Page numbering needs an unrestricted PDF.")
    native = pdf._as_pdf_document(doc)
    root = m.pdf_dict_gets(m.pdf_trailer(native), "Root")
    if (
        m.pdf_dict_gets(root, "OCProperties").m_internal
        or m.pdf_dict_gets(root, "StructTreeRoot").m_internal
        or m.pdf_to_bool(m.pdf_dict_gets(m.pdf_dict_gets(root, "MarkInfo"), "Marked"))
    ):
        raise ValueError("Layered or tagged PDFs cannot be numbered safely.")
    face = pdf.Font("helv")
    font = m.pdf_new_dict(native, len(_FONT))
    for key, value in _FONT.items():
        m.pdf_dict_puts(font, key, m.pdf_new_name(value))
    ref = m.pdf_add_object(native, font)
    changed = False
    indices = range(op["first"], op["last"])
    for done, index in enumerate(indices, 1):
        guard(cancel)
        try:
            if "remove" in op:
                from .watermark import remove

                changed |= remove(doc[index], op["remove"], cancel)
            else:
                text = op["watermark"] if "watermark" in op else label(op, index, len(doc))
                _number(doc[index], text, op.get("position"), face, ref, cancel, op)
        except ValueError as exc:
            raise ValueError(f"Page {index + 1}. {exc}") from exc
        except (RuntimeError, LookupError, TypeError, ArithmeticError, m.FzErrorBase) as exc:
            raise ValueError(f"Page {index + 1}. {_FAILED}") from exc
        if progress is not None:
            progress(done, len(indices))
        guard(cancel)

    if "remove" in op and not changed:
        raise ValueError("No matching XpeditePdf running text was found on these pages.")
