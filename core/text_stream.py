"""Map displayed glyphs to their original single-byte PDF text operator."""

import re
from dataclasses import dataclass, replace
from functools import lru_cache
from math import isfinite

import pymupdf as pdf

from .page_objects import page_resources

m = pdf.mupdf
SPACE = re.compile(rb"(?:[\x00\t\n\f\r ]+|%[^\r\n]*)*")
SIMPLE = frozenset(pdf.Base14_fontnames) - {"Symbol", "ZapfDingbats"}
ALTERNATIVES = {
    "Arial": "Helvetica",
    "ArialMT": "Helvetica",
    "Arial-BoldMT": "Helvetica-Bold",
    "Arial-ItalicMT": "Helvetica-Oblique",
    "Arial-BoldItalicMT": "Helvetica-BoldOblique",
    "TimesNewRomanPSMT": "Times-Roman",
    "TimesNewRomanPS-BoldMT": "Times-Bold",
    "TimesNewRomanPS-ItalicMT": "Times-Italic",
    "TimesNewRomanPS-BoldItalicMT": "Times-BoldItalic",
    "CourierNewPSMT": "Courier",
    "CourierNewPS-BoldMT": "Courier-Bold",
    "CourierNewPS-ItalicMT": "Courier-Oblique",
    "CourierNewPS-BoldItalicMT": "Courier-BoldOblique",
}


def guard(cancel):
    if cancel.is_set():
        raise InterruptedError("Text operation cancelled.")


def valid_spacing(value, size):
    # Keep exact decimal limits such as 0.66 pt at 11 pt inclusive.
    return type(value) in (int, float) and abs(value) <= size * 6 / 100 + 1e-9


@dataclass(frozen=True)
class State:
    name: str = ""
    size: float = 0
    spacing: float = 0
    word_spacing: float = 0
    rise: float = 0
    stretch: float = 100
    transformed: bool = False
    clipped: bool = False
    matrix: bool = False
    extended: bool = False


@dataclass(frozen=True)
class Operand:
    state: State
    stream: int
    slot: int
    start: int
    stop: int
    array: bool
    data: bytes
    offset: int
    pairs: tuple = ()


def _string(doc, raw):
    # The native PDF parser understands octal escapes, parentheses and line
    # continuations. The binding's string conversion stops at embedded NUL.
    if raw.startswith(b"<"):
        data = raw[1:-1].translate(None, b"\x00\t\n\f\r ")
        return bytes.fromhex((data + (b"0" if len(data) % 2 else b"")).decode("ascii"))
    stream = m.fz_open_buffer(pdf.JM_BufferFromBytes(raw + b"]"))
    lex = m.PdfLexbuf(m.PDF_LEXBUF_SMALL)
    array = m.pdf_parse_array(pdf._as_pdf_document(doc), stream, lex)
    if m.pdf_array_len(array) != 1:
        raise ValueError("Unexpected text string.")
    value, length = m.pdf_to_string(m.pdf_array_get(array, 0))
    data = value.encode("utf-8", "surrogateescape")
    if len(data) != length:
        raise ValueError("Cannot interpret a binary text string safely.")
    return data


def _tokens(raw, cancel):
    stm = m.fz_open_buffer(pdf.JM_BufferFromBytes(raw))
    lex = m.PdfLexbuf(m.PDF_LEXBUF_SMALL)
    end = 0
    count = 0
    while True:
        if count % 512 == 0:
            guard(cancel)
        count += 1
        kind = m.pdf_lex(stm, lex)
        if kind == m.PDF_TOK_EOF:
            break
        if kind == m.PDF_TOK_ERROR:
            raise ValueError("The document contains an invalid PDF token.")
        begin = SPACE.match(raw, end).end()
        end = m.fz_tell(stm)
        if not begin < end <= len(raw):
            raise ValueError("Could not locate a PDF token.")
        yield kind, raw[begin:end], begin, end


def _number(raw):
    try:
        n = float(raw)
    except (ValueError, TypeError) as e:
        raise ValueError("Invalid PDF text parameters.") from e
    if not isfinite(n):
        raise ValueError("Invalid PDF text parameters.")
    return n


def _state(state, name, args, stack):
    if name == b"q":
        stack.append(state)
    elif name == b"Q":
        if not stack:
            raise ValueError("Unbalanced page graphics state.")
        state = stack.pop()
    elif name == b"Tf" and len(args) == 2:
        alias = re.sub(rb"#([\da-fA-F]{2})", lambda match: bytes([int(match[1], 16)]), args[0][1:])
        if not args[0].startswith(b"/") or not re.fullmatch(rb"[a-zA-Z0-9_.+-]+", alias):
            raise ValueError("Cannot safely reuse this font name.")
        state = replace(state, name=alias.decode("ascii"), size=_number(args[1]))
    elif name == b"gs":
        state = replace(state, extended=True)
    elif name == b"Ts":
        if len(args) != 1:
            raise ValueError("Unexpected text rise.")
        state = replace(state, rise=_number(args[0]))
    elif name in (b"Tz", b"Tc", b"Tw") and len(args) == 1:
        key = {b"Tz": "stretch", b"Tc": "spacing", b"Tw": "word_spacing"}[name]
        state = replace(state, **{key: _number(args[0])})
    elif name in (b"cm", b"Tm") and len(args) == 6:
        a, b, c, d = map(_number, args[:4])
        bad = abs(b) > 1e-6 or abs(c) > 1e-6 or a <= 0 or abs(a - d) > 1e-6
        if name == b"cm":
            state = replace(state, transformed=state.transformed or bad)
        else:
            state = replace(state, matrix=bad)
    elif name == b"BT":
        state = replace(state, matrix=False)
    elif name in (b"W", b"W*"):
        state = replace(state, clipped=True)
    elif name in (b"BI", b"'", b'"'):
        raise ValueError("Inline images or complex text operations prevent isolating this word.")
    return state


def _join_pairs(raw, fragments, first, last, offset, cancel):
    """Join only the selected portion of one TJ array with small numeric gaps."""
    start = None
    pairs = []
    for i, (data, begin, stop) in enumerate(fragments):
        guard(cancel)
        if offset <= first < offset + len(data):
            start = i
        elif start is not None:
            gap = raw[fragments[i - 1][2] : begin].strip()
            if (
                not data
                or len(gap) > 32
                or not re.fullmatch(rb"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", gap)
            ):
                return fragments, ()
            delta = -_number(gap)
            if not 0 < abs(delta) <= 60:
                return fragments, ()
            pairs.append((offset - first, delta))
        offset += len(data)
        if start is not None and last <= offset:
            if start == i:
                break
            joined = b"".join(item[0] for item in fragments[start : i + 1])
            return fragments[:start] + [(joined, fragments[start][1], stop)] + fragments[
                i + 1 :
            ], tuple(pairs)
    return fragments, ()


def locate_many(page, ranges, glyph_count, cancel):
    """Resolve sorted, disjoint glyph intervals in one pass over the page."""
    first, last = ranges[0]
    if page.get_xobjects():
        raise ValueError("Text in pages with nested forms cannot yet be isolated.")
    doc = page.parent
    state = State()
    stack = []
    marked = []
    offset = 0
    chosen = []
    total = 0
    fonts = {item[4]: item for item in page.get_fonts(full=True) if item[-1] == 0}
    streams = page.get_contents()
    if len(streams) > 2048:
        raise ValueError("Too many page content streams for text replacement.")
    for slot, stream in enumerate(streams):
        raw = doc.xref_stream(stream)
        total += len(raw)
        if total > 16 * 1024**2:
            raise ValueError("Page content is too large for direct text editing.")
        args = []
        strings = []
        for kind, token, start, end in _tokens(raw, cancel):
            if kind != m.PDF_TOK_KEYWORD:
                if kind == m.PDF_TOK_STRING:
                    strings.append((token, start, end))
                if len(args) < 7:
                    args.append(token)
                continue
            if len(ranges) > 1 and token == b"Tr" and args != [b"0"]:
                raise ValueError("Paragraph editing requires ordinary filled text.")
            if token in (b"BDC", b"BMC"):
                marked.append(token)
            elif token == b"EMC" and marked:
                marked.pop()
            elif token in (b"Tj", b"TJ"):
                if state.name not in fonts or fonts[state.name][2] not in (
                    "TrueType",
                    "Type1",
                    "MMType1",
                ):
                    raise ValueError("This page needs multi-byte or nonstandard font handling.")
                if token == b"Tj" and len(strings) != 1:
                    raise ValueError("Cannot resolve the PDF text operands.")
                fragments = ((_string(doc, value), begin, stop) for value, begin, stop in strings)
                pairs = ()
                if token == b"TJ" and len(ranges) == 1 and not chosen and len(strings) > 1:
                    fragments, pairs = _join_pairs(
                        raw, list(fragments), first, last, offset, cancel
                    )
                for data, begin, stop in fragments:
                    if len(chosen) < len(ranges) and offset <= first and last <= offset + len(data):
                        if b"BDC" in marked:
                            raise ValueError(
                                "Marked text can have alternate content that cannot be safely updated."
                            )
                        chosen.append(
                            Operand(
                                state,
                                stream,
                                slot,
                                begin,
                                stop if token == b"TJ" else end,
                                token == b"TJ",
                                data,
                                offset,
                                pairs,
                            )
                        )
                        if len(chosen) < len(ranges):
                            first, last = ranges[len(chosen)]
                    offset += len(data)
            state = _state(state, token, args, stack)
            args.clear()
            strings.clear()
    if offset != glyph_count or len(chosen) != len(ranges):
        raise ValueError(
            "Select words in one unbroken text run. Cannot match all displayed glyphs."
        )
    return [(_checked(op), fonts[op.state.name]) for op in chosen]


def _checked(chosen):
    st = chosen.state
    if (
        st.clipped
        or st.extended
        or st.transformed
        or st.matrix
        or st.size <= 0
        or not valid_spacing(st.spacing, st.size)
        or st.word_spacing
        or st.stretch != 100
    ):
        raise ValueError("This text is clipped, transformed or has unsupported spacing.")
    return chosen


@dataclass(frozen=True)
class Mapping:
    face: str
    codes: dict
    widths: dict
    embedded: bool
    substitute: bool
    declared: dict[int, float] | None = None

    def encode(self, text):
        try:
            return bytes(self.codes[c] for c in text)
        except KeyError as exc:
            raise ValueError(
                "A character is missing from this font. Choose text covered by the font."
            ) from exc

    def advance(self, data):
        return sum(self.widths[code] for code in data)

    def check_displacement(self, old, new, size, factor):
        if self.declared is None:
            return

        # Integer widths can be rounded differently across readers. MuPDF
        # rounds a fractional Widths entry, PDFium can truncate it. Check
        # both PDFium and a reader retaining all the declared precision.
        def difference(data, convert):
            return sum(convert(self.declared[b]) - self.widths[b] for b in data)

        for convert in (int, float):
            drift = (difference(new, convert) * factor - difference(old, convert)) * size / 1000
            if abs(drift) > 0.001:
                raise ValueError(
                    "Viewers disagree about the font widths. This edit could move later text."
                )


@lru_cache(maxsize=12)
def base(face):
    font = pdf.Font(fontname=face)
    codes = {}
    widths = {}
    for code in range(32, 256):
        char = bytes([code]).decode("cp1252", "ignore")
        if char and char.isprintable() and font.has_glyph(ord(char)):
            codes[char] = code
            widths[code] = round(font.text_length(char, fontsize=1) * 1000)
    return Mapping(face, codes, widths, False, False)


def mapping(page, used_codes, font, face):
    """Resolve the named resource itself, including the actual encoding."""
    doc = page.parent
    xref, _, subtype, basefont, name, encoding, _ = font
    native = pdf._as_pdf_document(doc)
    _, resources = page_resources(page)
    obj = m.pdf_dict_gets(m.pdf_dict_gets(resources, "Font"), name)
    if not xref or m.pdf_to_num(obj) != xref or "#" in name:
        raise ValueError("Cannot identify the font resource.")
    enc_type, enc = doc.xref_get_key(xref, "Encoding")
    if enc_type not in ("name", "null") or enc not in ("/WinAnsiEncoding", "null"):
        raise ValueError("This font uses a custom encoding.")
    if subtype == "Type1" and (basefont in SIMPLE or basefont in ALTERNATIVES):
        if face != basefont or any(
            doc.xref_get_key(xref, k)[0] != "null"
            for k in ("Widths", "ToUnicode", "FontDescriptor")
        ):
            raise ValueError("Cannot verify the metrics or encoding of this font.")
        if basefont in ALTERNATIVES:
            if enc != "/WinAnsiEncoding":
                raise ValueError("A substitute needs a known Windows encoding.")
            return replace(base(ALTERNATIVES[basefont]), substitute=True)
        result = base(face)
        if enc_type == "null":
            result = replace(
                result,
                codes={
                    k: v for k, v in result.codes.items() if 32 <= v <= 126 and v not in (39, 96)
                },
            )
        return result
    if subtype != "TrueType" or basefont.split("+", 1)[-1] != face:
        raise ValueError("Unsupported font resource. Choose simple horizontal text.")
    # Consult the actual ToUnicode map and actual font advances. A subset's
    # bytes often differ from Unicode and Windows encodings.
    fd = m.ll_pdf_load_font(native.m_internal, None, obj.m_internal)
    try:
        if not fd.is_embedded or fd.wmode or not fd.to_unicode or not fd.encoding:
            raise ValueError("This font lacks a usable embedded character map.")
        codes = {}
        widths = {}
        declared = {}
        array = m.pdf_dict_gets(obj, "Widths")
        first = m.pdf_to_int(m.pdf_dict_gets(obj, "FirstChar"))
        if not m.pdf_is_array(array):
            raise ValueError("Cannot verify the embedded font widths.")
        length = m.pdf_array_len(array)
        for code in range(256):
            cid = m.ll_pdf_lookup_cmap(fd.encoding, code)
            if cid < 0:
                continue
            unicode = m.ll_pdf_lookup_cmap(fd.to_unicode, cid)
            if not 32 <= unicode <= 0x10FFFF or not chr(unicode).isprintable():
                continue
            width = m.ll_pdf_lookup_hmtx(fd, cid).w
            glyph = m.ll_pdf_font_cid_to_gid(fd, cid)
            if not glyph or width <= 0:
                continue
            # A ToUnicode table can describe a different character from
            # the one actually painted, even at the same advance width.
            expected = m.ll_fz_encode_character(fd.font, unicode)
            if expected and expected != glyph:
                continue
            if not expected and (code not in used_codes or 32 <= unicode < 127):
                continue
            if not 0 <= code - first < length:
                continue
            exact = m.pdf_to_real(m.pdf_array_get(array, code - first))
            if not isfinite(exact) or exact <= 0:
                continue
            codes.setdefault(chr(unicode), code)
            widths[code] = width
            declared[code] = exact
        return Mapping(face, codes, widths, True, False, declared)
    finally:
        m.ll_pdf_drop_font(fd)
