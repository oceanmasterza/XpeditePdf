"""Read-only suggestions for reviewing blank or repeated pages.

Neither a matching screen render nor a matching page program proves PDF
equivalence. Hidden text, tags and resource dictionaries can still differ.
All page indices are zero based. No text, images or fingerprints leave here.
"""

from hashlib import sha256
from struct import pack
from time import monotonic

import pymupdf as pdf

from . import stream_check
from .engine import allows_copy, guard
from .ink import nonprinting_ink
from .slides import _fit

m = pdf.mupdf
MAX_ROWS = 20_000
# One dictionary of 33-byte keys. At most one original index and one
# 32-byte confirmation digest per key, including secondary collision groups.
MAX_KEYS = 150_000
_MAX_RAW = 32 << 20
_MAX_DECODED = 16 << 20
_MAX_PIXELS = 12_000_000
_SIMPLE_BYTES = 4096
_MAP_BYTES = 4 << 20
_SMALL, _LARGE = 256, 1536
_STALE = "The document changed. Run page review again."
_UNASSESSABLE = (
    ValueError,
    m.FzErrorArgument,
    m.FzErrorFormat,
    m.FzErrorLimit,
    m.FzErrorSyntax,
    m.FzErrorUnsupported,
)


def _white(pix, cancel):
    # The binding's is_unicolor reads individual pixels in Python. Check
    # every channel in bounded C-level runs. The Pixmap owns this view.
    data = pix.samples_mv
    for start in range(0, len(data), 262144):
        guard(cancel)
        block = data[start : start + 262144].tobytes()
        if block.count(255) != len(block):
            return False
    return True


def _render(page, edge, cancel):
    matrix, bounds = _fit(page.rect, edge, edge)
    guard(cancel)
    pix = page.get_pixmap(matrix=matrix, colorspace=pdf.csRGB, alpha=False, annots=True)
    guard(cancel)
    if pix.irect != bounds or pix.n != 3 or pix.stride != pix.width * 3 or pix.alpha:
        raise ValueError
    if _white(pix, cancel):
        return None
    box = page.rect
    key = sha256(pack(">ddIIi", box.width, box.height, pix.width, pix.height, page.rotation))
    key.update(pix.samples_mv)
    return key.digest()


def _commands(page, streams, buffer, cancel):
    """Match fullcopy_page's decoded program even when a copy is recompressed."""
    key = sha256(pack(">8d", *page.mediabox, *page.cropbox))
    total = len(streams) - 1  # Include the one-byte array separators.
    program = bytearray()
    for i, item in enumerate(streams):
        # MuPDF joins an array of page streams with a single separating space.
        if i:
            key.update(b" ")
            if program is not None:
                # Never let a trailing comment conceal the following stream.
                program.extend(b"\n")
        stream = m.pdf_open_stream(item)
        while True:
            guard(cancel)
            n = stream.fz_read(m.python_buffer_data(buffer), len(buffer))
            if not n:
                break
            total += n
            if total > _MAX_DECODED:
                raise ValueError
            key.update(memoryview(buffer)[:n])
            if total > _SIMPLE_BYTES:
                program = None
            if program is not None:
                program.extend(buffer[:n])
        if stream.m_internal.error:
            raise ValueError
    return key.digest(), bytes(program) if program is not None else None


_TEXT_ARGS = {
    "Tc": 1,
    "Tw": 1,
    "Tz": 1,
    "TL": 1,
    "Tr": 1,
    "Ts": 1,
    "Td": 2,
    "TD": 2,
    "Tm": 6,
    "T*": 0,
}


def _simple(program):
    """Return '' for no paint, an image name for one draw, or None if uncertain."""
    # Ordinary labels include strings. Avoid lexing those unless a comment
    # might contain the delimiter. Only the lexer can prove a positive.
    if program is None or (b"%" not in program and (b"(" in program or b"<" in program)):
        return None
    reader = m.fz_open_buffer(pdf.JM_BufferFromBytes(program))
    lex = m.PdfLexbuf(m.PDF_LEXBUF_SMALL)
    depth = numbers = 0
    name = drawn = ""
    text = False
    for _ in range(96):
        kind = m.pdf_lex(reader, lex)
        if kind == m.PDF_TOK_EOF:
            return drawn if not (numbers or depth or name or text) else None
        if kind in (m.PDF_TOK_INT, m.PDF_TOK_REAL):
            numbers += 1
        elif kind == m.PDF_TOK_NAME and not (name or numbers):
            name = lex.m_internal.scratch
            if not name:
                return None
        elif kind == m.PDF_TOK_KEYWORD:
            op = lex.m_internal.scratch
            if text:
                if op == "ET" and not (name or numbers):
                    text = False
                elif op == "Tf" and name and numbers == 1:
                    name, numbers = "", 0
                elif not name and _TEXT_ARGS.get(op) == numbers:
                    numbers = 0
                else:
                    return None
            elif op == "BT" and not (name or numbers):
                text = True
            elif op == "Do" and name and not (numbers or drawn):
                drawn, name = name, ""
            elif op == "cm" and numbers == 6 and not name:
                numbers = 0
            elif op in ("q", "Q") and not (name or numbers):
                depth += 1 if op == "q" else -1
                if not 0 <= depth <= 8:
                    return None
            else:
                return None
        else:
            return None
    return None


def _int(obj, key):
    value = m.pdf_dict_gets(obj, key)
    if not m.pdf_is_int(value):
        raise ValueError
    return m.pdf_to_int64(value)


def _white_scan(page, objects, name, cancel):
    # A single faint mark can disappear in both previews. Check the full
    # decoded source too, and never infer a blank from hidden or cropped text.
    if page.cropbox != page.mediabox:
        return False
    if not name:
        return False
    item = m.pdf_dict_gets(objects, name)
    space = m.pdf_dict_gets(item, "ColorSpace")
    cs = m.pdf_to_name(m.pdf_array_get(space, 0) if m.pdf_is_array(space) else space)
    bits = _int(item, "BitsPerComponent")
    if cs not in ("DeviceGray", "DeviceRGB", "ICCBased") or bits not in (1, 8):
        return False
    guard(cancel)
    image = pdf.Pixmap(page.parent, m.pdf_to_num(item))
    return (
        image.width == _int(item, "Width")
        and image.height == _int(item, "Height")
        and not image.alpha
        and image.n in (1, 3)
        and _white(image, cancel)
    )


def _present(obj, names):
    return any(m.pdf_dict_gets(obj, key).m_internal for key in names)


def _empty(value):
    return not value.m_internal or (m.pdf_is_array(value) and not m.pdf_array_len(value))


def _font_maps(fonts, buffer, cancel):
    """Equal pixels and operators can still represent different invisible OCR.

    Compare named fonts and their ToUnicode streams by content. Distinct
    resource IDs can legitimately contain the same mapping.
    """
    parts = []
    budget = _MAP_BYTES
    for i in range(m.pdf_dict_len(fonts)):
        guard(cancel)
        font = m.pdf_dict_get_val(fonts, i)
        if not m.pdf_is_dict(font):
            raise ValueError
        entry = sha256()
        mapping = m.pdf_dict_gets(font, "ToUnicode")
        for value in (
            m.pdf_dict_get_key(fonts, i),
            m.pdf_dict_gets(font, "Subtype"),
            m.pdf_dict_gets(font, "BaseFont"),
            m.pdf_dict_gets(font, "Encoding"),
            m.pdf_dict_gets(mapping, "Filter"),
        ):
            if value.m_internal and not m.pdf_is_name(value):
                raise ValueError
            name = m.pdf_to_name(value).encode()
            if len(name) > 256:
                raise ValueError
            entry.update(pack(">H", len(name)) + name)
        if mapping.m_internal:
            length = _int(mapping, "Length")
            if not 0 < length <= budget or _present(mapping, ("UseCMap", "DecodeParms")):
                raise ValueError
            budget -= length
            _, digest = stream_check.raw(mapping, buffer, cancel)
            entry.update(digest)
        parts.append(entry.digest())
    return sha256(b"".join(sorted(parts))).digest()


class _Sheet:
    """Resolve one page only. Drop all native objects before reporting progress."""

    def __init__(self, doc, index, buffer, cancel):
        owner = m.pdf_lookup_page_obj(pdf._as_pdf_document(doc), index)
        if (
            not m.pdf_is_dict(owner)
            or not _empty(m.pdf_dict_gets(owner, "Annots"))
            or _present(owner, ("AA", "OC", "AF"))
        ):
            raise ValueError
        angle = m.pdf_dict_gets_inheritable(owner, "Rotate")
        if angle.m_internal and (not m.pdf_is_int(angle) or m.pdf_to_int64(angle) % 90):
            raise ValueError
        contents = m.pdf_dict_gets(owner, "Contents")
        self.streams = []
        if _empty(contents):
            return
        resources = m.pdf_dict_gets_inheritable(owner, "Resources")
        self.fonts = m.pdf_dict_gets(resources, "Font")
        self.objects = m.pdf_dict_gets(resources, "XObject")
        count = m.pdf_dict_len(self.objects)
        states = m.pdf_dict_gets(resources, "ExtGState")
        if (
            m.pdf_array_len(contents) > 256
            or count > 32
            or m.pdf_dict_len(self.fonts) > 128
            or (self.fonts.m_internal and not m.pdf_is_dict(self.fonts))
            or m.pdf_dict_len(states) > 256
            or (resources.m_internal and not m.pdf_is_dict(resources))
            or _present(resources, ("Properties", "Pattern"))
            or (self.objects.m_internal and not m.pdf_is_dict(self.objects))
        ):
            raise ValueError
        for i in range(m.pdf_dict_len(states)):
            if _present(m.pdf_dict_get_val(states, i), ("SMask", "Font")):
                raise ValueError
        self.streams = list(stream_check.refs(contents))
        self.images = [m.pdf_dict_get_val(self.objects, i) for i in range(count)]
        pixels = raw = 0
        for image in self.images:
            if m.pdf_to_name(m.pdf_dict_gets(image, "Subtype")) != "Image" or _present(
                image, ("OC", "SMask", "Mask", "ImageMask", "Alternates", "SMaskInData")
            ):
                raise ValueError
            width, height = _int(image, "Width"), _int(image, "Height")
            pixels += width * height
            if min(width, height) <= 0 or pixels > _MAX_PIXELS:
                raise ValueError
        for stream in (*self.streams, *self.images):
            guard(cancel)
            length = _int(stream, "Length")
            raw += length
            if not m.pdf_is_stream(stream) or length < 0 or raw > _MAX_RAW:
                raise ValueError
        self.page = doc[index]
        if nonprinting_ink(self.page):
            raise ValueError
        self.digest, program = _commands(self.page, self.streams, buffer, cancel)
        self.draw = _simple(program)

    def candidate(self, cancel):
        if not self.images:
            # Unique text and drawing programs need no raster at all.
            return b"D" + self.digest
        preview = _render(self.page, _SMALL, cancel)
        if preview is not None:
            return b"I" + preview
        if _render(self.page, _LARGE, cancel) is not None or not _white_scan(
            self.page, self.objects, self.draw, cancel
        ):
            raise ValueError
        return None

    def confirm(self, buffer, cancel):
        maps = _font_maps(self.fonts, buffer, cancel)
        detail = _render(self.page, _LARGE, cancel)
        if detail is None:
            raise ValueError
        key = sha256(detail + self.digest + maps)
        for image in self.images:
            # The same draw operator can point at scans differing by just a
            # single pixel. Include unsaved image buffers and file-backed data.
            _, digest = stream_check.raw(image, buffer, cancel)
            key.update(digest)
        return key.digest()


class _Index:
    def __init__(self):
        self.seen = {}
        self.buffer = bytearray(65536)
        self.skipped = 0

    def remember(self, key, index):
        if len(self.seen) < MAX_KEYS:
            self.seen[key] = index
        else:
            self.skipped += 1

    def check(self, doc, index, cancel):
        sheet = _Sheet(doc, index, self.buffer, cancel)
        if not sheet.streams or sheet.draw == "":
            return [index, "empty", -1]
        key = sheet.candidate(cancel)
        if key is None:
            return [index, "white", -1]
        if key not in self.seen:
            self.remember(key, index)
            return
        first = self.seen[key]
        if type(first) is int:
            try:
                prior = _Sheet(doc, first, self.buffer, cancel)
                first = (first, prior.confirm(self.buffer, cancel))
            except _UNASSESSABLE:
                # Earlier confirmation failed. Count it once, then wait for
                # the first assessable member of this preview group.
                self.skipped += 1
                first = None
            self.seen[key] = first
        current = sheet.confirm(self.buffer, cancel)
        if first is None:
            self.seen[key] = (index, current)
            return
        original, proof = first
        if current != proof:
            # A small preview can miss individual digits. Preserve distinct
            # confirmation groups without rescanning the bucket for each hit.
            other = b"F" + sha256(key + current).digest()
            original = self.seen.get(other)
            if original is None:
                self.remember(other, index)
                return
        return [index, "repeat", original]


def _check(session, doc, revision, cancel):
    guard(cancel)
    if type(revision) is not int or revision != session.revision or doc is not session.doc:
        raise ValueError(_STALE)
    session.unchanged()
    if session.reason or not allows_copy(session):
        raise ValueError("Page review requires an unrestricted PDF.")


def _scan(session, cancel, progress, *, revision, rows, limit):
    """Append to either the direct caller's list or the worker's compact buffer."""
    doc = session.doc
    _check(session, doc, revision, cancel)
    total = len(doc)
    lookup, extra = _Index(), 0
    if progress:
        progress(0, total)
        _check(session, doc, revision, cancel)
    deadline = monotonic() + 1 / 30
    try:
        for index in range(total):
            guard(cancel)
            try:
                row = lookup.check(doc, index, cancel)
            except _UNASSESSABLE:
                lookup.skipped += 1
            else:
                if row is not None:
                    if len(rows) < limit:
                        rows.append(row)
                    else:
                        extra += 1
            guard(cancel)
            done = index + 1
            if not done % 16:
                pdf.TOOLS.store_shrink(85)
            if progress and (done == total or monotonic() >= deadline):
                progress(done, total)
                _check(session, doc, revision, cancel)
                deadline = monotonic() + 1 / 30
    finally:
        pdf.TOOLS.store_shrink(100)
    _check(session, doc, revision, cancel)
    return dict(total=total, revision=revision, skipped=lookup.skipped, extra=extra)


def review(session, cancel, progress, *, revision):
    """Review the working revision without changing history or writing files."""
    rows = []
    result = _scan(session, cancel, progress, revision=revision, rows=rows, limit=MAX_ROWS)
    return dict(result, rows=rows)
