"""Single-select AcroForm combos with a verifiable, fixed Helvetica appearance.

Keep the form interactive. Replace exactly one literal in its private normal
appearance, preserving the border, clip, text matrix, colour and resources.
Never ask another viewer to reconstruct an appearance or run form actions.
"""

import re
import zlib
from collections import Counter
from dataclasses import dataclass

import pymupdf as pdf
from pypdf.generic import (
    ArrayObject,
    ContentStream,
    DecodedStreamObject,
    DictionaryObject,
    IndirectObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

from . import checkboxes as cb
from .form_fields import _text

m = pdf.mupdf
_require = cb._require
_FIELD = frozenset(
    "/AP /BS /DA /DV /F /FT /Ff /I /MK /Opt /P /Rect /Subtype /T /TU /Type /V /Q".split()
)
# Safe intersection of PDFDocEncoding and the supported Helvetica encodings.
# No literal-string delimiters, escapes, control characters or ambiguous spaces.
_OPTION = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .,/_-]{0,63}")
_MAPPING = "This form's font cannot display all the requested characters reliably."
_FIT = "This entry is too wide or tall for its text field. Choose shorter text."


def _literal(value):
    _require(isinstance(value, TextStringObject) and _OPTION.fullmatch(value))
    _require(not value.endswith(" ") and "  " not in value)
    _require(value.original_bytes == value.encode("ascii"))
    return str(value)


def _selection(field):
    options = field.get("/Opt")
    # Export/display pairs and custom values need independent text mapping.
    _require(isinstance(options, ArrayObject) and 2 <= len(options) <= 128)
    choices = [_literal(option) for option in options]
    _require(len({s.casefold() for s in choices}) == len(choices))
    selected = _literal(field.get("/V"))
    _require(selected in choices and ("/DV" not in field or _literal(field.get("/DV")) in choices))
    if "/I" in field:
        indices = field.get("/I")
        _require(
            isinstance(indices, ArrayObject)
            and indices == [choices.index(selected)]
            and isinstance(indices[0], NumberObject)
        )
    return choices, selected


def _font(item, used):
    _require(isinstance(item, DictionaryObject))
    _require(set(item) <= {"/Type", "/Name", "/BaseFont", "/Subtype", "/Encoding"})
    _require(all(isinstance(item.get(k), NameObject) for k in ("/Type", "/Subtype", "/BaseFont")))
    _require(item["/Type"] == "/Font" and item["/Subtype"] == "/Type1")
    _require(item["/BaseFont"] == "/Helvetica")
    allowed = ("/WinAnsiEncoding", "/StandardEncoding")
    # In StandardEncoding 39 and 96 are curly quotation marks. Straight
    # apostrophes and grave accents require an explicit matching encoding.
    exceptions = {39: "/quotesingle", 96: "/grave"}
    needed = used.intersection(exceptions)
    if "/Encoding" not in item or isinstance(item.get("/Encoding"), NameObject):
        encoding = item.get("/Encoding", "/StandardEncoding")
        _require(encoding in allowed and (not needed or encoding == "/WinAnsiEncoding"), _MAPPING)
        return
    # Validate differences for every requested byte, including all dropdown
    # options. Never assume an embedded or remapped glyph uses Base-14 metrics.
    encoding = item["/Encoding"]
    _require(isinstance(encoding, DictionaryObject))
    _require(set(encoding) <= {"/Type", "/Differences", "/BaseEncoding"})
    if "/BaseEncoding" in encoding:
        _require(isinstance(encoding.get("/BaseEncoding"), NameObject))
        _require(encoding["/BaseEncoding"] in allowed)
        if encoding["/BaseEncoding"] == "/WinAnsiEncoding":
            needed.clear()
    _require(
        isinstance(encoding.get("/Differences"), ArrayObject)
        and len(encoding["/Differences"]) <= 512
    )
    offset = None
    for value in encoding["/Differences"]:
        if isinstance(value, NumberObject):
            offset = int(value)
            _require(0 <= offset < 256)
        else:
            _require(isinstance(value, NameObject) and offset is not None)
            _require(offset < 256)
            if offset in used:
                _require(exceptions.get(offset) == value, _MAPPING)
                needed.discard(offset)
            offset += 1
    _require(not needed, _MAPPING)


def _fits(choices, clip, origin, size, *, text):
    left, bottom, width, height = clip
    start, baseline = origin
    font = pdf.Font("helv")
    # Keep space for an interactive dropdown arrow at the right edge.
    right = left + width - (0 if text else 18)
    message = _FIT if text else cb._UNSUPPORTED
    metrics = {
        ch: (font.glyph_bbox(ord(ch)), font.text_length(ch, fontsize=size))
        for ch in set("".join(choices))
    }
    for choice in choices:
        x = start
        for ch in choice:
            box, advance = metrics[ch]
            if ch != " ":
                _require(left < x + size * box.x0 and x + size * box.x1 < right, message)
                _require(bottom < baseline + size * box.y0, message)
                _require(baseline + size * box.y1 < bottom + height, message)
            x += advance
        _require(x <= right, message)


def _decoded(obj):
    _require(
        set(obj) <= {"/Type", "/BBox", "/Resources", "/Subtype", "/FormType", "/Matrix", "/Filter"}
    )
    _require(len(obj._data) <= 8192)
    _require(isinstance(obj.get("/Type"), NameObject) and obj["/Type"] == "/XObject")
    _require(cb._integer(obj, "/FormType") == 1)
    if "/Filter" not in obj:
        return obj._data
    method = obj.get("/Filter")
    if isinstance(method, ArrayObject) and len(method) == 1:
        method = method[0]
    _require(isinstance(method, NameObject) and method == "/FlateDecode")
    decoder = zlib.decompressobj()
    try:
        raw = decoder.decompress(obj._data, 8193)
    except zlib.error:
        raise ValueError(cb._UNSUPPORTED) from None
    _require(decoder.eof and not decoder.unused_data and len(raw) <= 8192)
    return raw


def _operators(raw, reader):
    stream = DecodedStreamObject()
    stream.set_data(raw)
    try:
        return ContentStream(stream, reader).operations
    except ValueError:
        raise ValueError(cb._UNSUPPORTED) from None


def _shown(value):
    return b"(" + value.encode("ascii") + b") Tj"


def _appearance(reader, field, normal, selected, choices, *, text=False, positioned=None):
    """Validate a complete drawing. A blank template may supply its proven empty run."""
    form = reader.trailer["/Root"]["/AcroForm"]
    _require(cb._integer(form, "/Q") == cb._integer(field, "/Q") == 0)
    _require(field.get("/BS") == {"/S": "/S", "/W": 1})
    _require(isinstance(field.get("/MK"), DictionaryObject))
    _require(set(field["/MK"]) <= {"/BG", "/BC", "/R"})
    ap = cb._appearance(normal)
    x0, y0, x1, y1 = field["/Rect"]
    width, height = x1 - x0, y1 - y0
    _require(40 <= width <= 1024 and 12 <= height <= 96)
    _require(ap["/BBox"] == [0, 0, width, height])
    raw = _decoded(ap) if positioned is None else positioned
    _require(raw.count(b"(") == raw.count(b")") == raw.count(_shown(selected)) == 1)
    outside = raw.replace(_shown(selected), b"")
    _require(not any(c in outside for c in b"%\\<>[]"))
    ops = _operators(raw, reader)
    _require(
        b" ".join(op for _, op in ops)
        == b"rg re f RG w re s BMC q re W n g G BT Tf rg Tm Tj ET Q EMC"
    )
    _require(
        all(
            not args
            for args, op in ops
            if op in {b"f", b"s", b"q", b"W", b"n", b"BT", b"ET", b"Q", b"EMC"}
        )
    )
    _require(ops[12][0] == [0] and ops[13][0] == [0])
    # Only a solid background, rectangular frame and one clipped, left-aligned
    # text run inside /Tx. No nested resources, transformations or other ink.
    background, bounds, _, border, line, frame, _, tag, _, clip = [a for a, _ in ops[:10]]
    font, ink, matrix, show = [a for a, _ in ops[15:19]]
    _require(bounds == [0, 0, width, height] and frame == [0.5, 0.5, width - 1, height - 1])
    _require(line == [1] and tag == ["/Tx"] and clip == [2, 2, width - 4, height - 4])
    _require(background == field["/MK"]["/BG"] and border == field["/MK"]["/BC"])
    _require(
        all(len(rgb) == 3 and all(0 <= c <= 1 for c in rgb) for rgb in (background, ink, border))
    )
    _require(sum((a - b) ** 2 for a, b in zip(background, ink, strict=True)) > 0.25)
    _require(len(font) == 2 and font[0] == "/Helv" and 7 <= font[1] <= 28)
    _require(len(matrix) == 6 and matrix[:5] == [1, 0, 0, 1, 4] and show == [selected])
    _require(isinstance(field.get("/DA"), TextStringObject) and len(field["/DA"]) <= 256)
    appearance = field["/DA"].original_bytes
    _require(re.fullmatch(rb"[-./\w\s]+", appearance))
    _require(_operators(appearance, reader) == ops[15:17])
    used = set(map(ord, "".join(choices)))
    _require(set(ap["/Resources"]) <= {"/ProcSet", "/Font"})
    for resources in (ap["/Resources"], form["/DR"]):
        _font(resources["/Font"]["/Helv"], used)
    _fits(choices, clip, matrix[4:], font[1], text=text)
    return raw


def _write(doc, reader, graph, ref, normal, raw, before, selected, *, index=None):
    """Apply a single verified literal to the private writer and independent snapshot."""
    field = DictionaryObject(reader.get_object(ref))
    field[NameObject("/V")] = TextStringObject(selected)
    doc.xref_set_key(ref, "V", pdf.get_pdf_str(selected))
    if index is not None:
        field[NameObject("/I")] = ArrayObject([NumberObject(index)])
        doc.xref_set_key(ref, "I", f"[{index}]")
    graph[ref] = cb._freeze(field, Counter())
    updated = raw.replace(_shown(before), _shown(selected))
    expected = DecodedStreamObject()
    expected.update(reader.get_object(normal))
    expected.pop("/Filter", None)
    expected.set_data(updated)
    graph[normal] = cb._freeze(expected, Counter())
    doc.update_stream(normal, updated, compress=False)


@dataclass(frozen=True)
class Dropdown:
    ref: int
    info: dict
    normal: int
    raw: bytes

    def apply(self, doc, reader, graph, before, selected):
        """Update only the private writer and its independently derived expectation."""
        field = reader.get_object(self.ref)
        options, current = _selection(field)
        _require(
            type(before) is str
            and type(selected) is str
            and current == self.info["selected"] == before
            and options == self.info["options"]
            and selected != current
            and selected in options,
            "The dropdown choice no longer matches this request. Review the form again.",
        )
        index = options.index(selected) if "/I" in field else None
        _write(doc, reader, graph, self.ref, self.normal, self.raw, before, selected, index=index)

    def verify(self, reader, selected):
        """Reparse the actual staged widget, its index and all appearance operators."""
        field = reader.get_object(self.ref)
        options, current = _selection(field)
        _require(current == selected and options == self.info["options"], cb._FAILED)
        normal = field["/AP"].get("/N")
        _require(isinstance(normal, IndirectObject) and normal.idnum == self.normal, cb._FAILED)
        raw = _appearance(reader, field, normal, current, options)
        _require(
            raw == self.raw.replace(_shown(self.info["selected"]), _shown(selected)), cb._FAILED
        )


def parse(doc, reader, refs, field_ref, data):
    """Called only after shared field ownership, permission and geometry checks."""
    field = reader.get_object(field_ref)
    _require(set(field) <= _FIELD and field.get("/FT") == "/Ch")
    flags = cb._integer(field, "/Ff")
    _require(flags & ~pdf.PDF_FIELD_IS_REQUIRED == pdf.PDF_CH_FIELD_IS_COMBO)
    options, selected = _selection(field)
    _require(isinstance(field.get("/AP"), DictionaryObject) and set(field["/AP"]) == {"/N"})
    normal = field["/AP"].get("/N")
    _require(isinstance(normal, IndirectObject) and refs[normal.idnum] == 1)
    raw = _appearance(reader, field, normal, selected, options)
    native = m.pdf_load_object(pdf._as_pdf_document(doc), field_ref)
    _require(m.pdf_to_int64(m.pdf_dict_gets(native, "Ff")) == flags)
    choices = m.pdf_dict_gets(native, "Opt")
    _require(m.pdf_array_len(choices) == len(options))
    _require(all(_text(m.pdf_array_get(choices, i), 64) == s for i, s in enumerate(options)))
    _require(_text(m.pdf_dict_gets(native, "V"), 64) == selected)
    if "/DV" in field:
        _require(_text(m.pdf_dict_gets(native, "DV"), 64) == field["/DV"])
    if "/I" in field:
        indices = m.pdf_dict_gets(native, "I")
        index = m.pdf_array_get(indices, 0)
        _require(m.pdf_array_len(indices) == 1 and m.pdf_is_int(index))
        _require(m.pdf_to_int64(index) == options.index(selected))
    _require(doc.xref_get_key(field_ref, "AP/N") == ("xref", f"{normal.idnum} 0 R"))
    _require(doc.xref_stream(normal.idnum) == raw)
    info = dict(data, selected=selected, options=options)
    return Dropdown(field_ref, info, normal.idnum, raw)
