"""Check PDF character maps before presenting literal spreadsheet values."""

import pymupdf as pdf

from .engine import guard

_ENCODING = "Cannot verify this table's character encoding."
_GLYPHS = "A font's text mapping conflicts with the printed glyphs. Choose another page."
_SYMBOLS = "This table uses a symbol font that cannot be converted to text reliably."


def _check_symbols(font, face, kind, mapping):
    """Avoid letter codes standing in for shapes such as ticks or bullets."""
    m = pdf.mupdf
    family = face.split("+")[-1].casefold().replace(" ", "").replace("-", "")
    if any(name in family for name in ("dingbat", "wingdings", "webdings")):
        raise ValueError(_SYMBOLS)
    descriptor = m.pdf_dict_gets(font, "FontDescriptor")
    if family in ("symbol", "symbolmt"):
        # Only the standard Type1 Symbol encoding has been verified here.
        if not (
            face == "Symbol"
            and kind == "Type1"
            and m.pdf_is_null(descriptor)
            and m.pdf_is_null(mapping)
            and m.pdf_is_null(m.pdf_dict_gets(font, "Encoding"))
        ):
            raise ValueError(_SYMBOLS)
    elif m.pdf_is_null(mapping) and not m.pdf_is_null(descriptor):
        # Embedded subsets such as Vera can set the symbolic flag as well.
        # Those with ToUnicode are checked against the actual font below.
        if m.pdf_to_int(m.pdf_dict_gets(descriptor, "Flags")) & 4:
            raise ValueError(_SYMBOLS)


def _glyphs(doc, font, cmap, count, cancel):
    """Compare mapped characters with the glyphs actually selected.

    A subset can have no reverse mapping for accents, even with a correct
    ToUnicode table. Still reject a known digit or amount sign disguised as
    a space or another character without a corresponding glyph.
    """
    m = pdf.mupdf
    fd = m.ll_pdf_load_font(doc.m_internal, None, font.m_internal)
    if not fd:
        raise ValueError(_ENCODING)
    try:
        if not fd.font or fd.wmode or not fd.encoding:
            raise ValueError(_ENCODING)
        numeric = {m.ll_fz_encode_character(fd.font, ord(c)) for c in "0123456789.,+-/%()"}
        numeric.discard(0)
        for code in range(count):
            if not code % 256:
                guard(cancel)
            value = m.pdf_lookup_cmap(cmap, code)
            if value <= 0:  # Unmapped positions and unused subset slots.
                continue
            if not 32 <= value <= 0x10FFFF:
                raise ValueError(_ENCODING)
            # Only Identity-H qualifies for the two-byte case. Its character
            # codes are CIDs, but the descendant font can still remap glyphs.
            cid = code if count == 65536 else m.ll_pdf_lookup_cmap(fd.encoding, code)
            if cid < 0:
                continue
            glyph = m.ll_pdf_font_cid_to_gid(fd, cid)
            if not glyph:
                continue
            expected = m.ll_fz_encode_character(fd.font, value)
            if (expected and expected != glyph) or (not expected and glyph in numeric):
                raise ValueError(_GLYPHS)
        guard(cancel)
    finally:
        m.ll_pdf_drop_font(fd)


def check_mappings(page, cancel):
    """Bound native lookups and reject mapped controls before MuPDF turns them into spaces."""
    guard(cancel)
    m = pdf.mupdf
    doc = pdf._as_pdf_document(page.parent)
    seen = set()
    remaining = 8 * 65536
    for ref, _, kind, face, _, encoding, _ in page.get_fonts(full=True):
        guard(cancel)
        if not ref or kind not in ("Type1", "TrueType", "MMType1", "Type0"):
            raise ValueError(_ENCODING)
        font = m.pdf_load_object(doc, ref)
        mapping = m.pdf_dict_gets(font, "ToUnicode")
        _check_symbols(font, face, kind, mapping)
        if kind == "Type0":
            if encoding != "Identity-H" or not m.pdf_is_name(m.pdf_dict_gets(font, "Encoding")):
                raise ValueError(_ENCODING)
            count = 65536
        elif m.pdf_is_null(mapping):
            continue
        else:
            count = 256
        # A shared ToUnicode stream can accompany different fonts and glyph IDs.
        key = m.pdf_to_num(mapping), ref
        if key in seen:
            continue
        if not key[0] or not m.pdf_is_stream(mapping) or count > remaining:
            raise ValueError(_ENCODING)
        seen.add(key)
        remaining -= count
        cmap = m.pdf_load_embedded_cmap(doc, mapping)
        if not cmap.m_internal or cmap.m_internal.mlen or cmap.m_internal.usecmap:
            raise ValueError(_ENCODING)
        _glyphs(doc, font, cmap, count, cancel)
