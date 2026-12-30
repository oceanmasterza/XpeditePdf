"""Opt-in edits of simple single-line fields. Never expose a field's reset value."""

import re
from dataclasses import dataclass

import pymupdf as pdf
from pypdf.generic import DictionaryObject, IndirectObject, TextStringObject

from . import checkboxes as cb
from . import dropdowns as drawing
from .form_fields import _text

m = pdf.mupdf
_require = cb._require
_FIELD = drawing._FIELD.difference({"/Opt", "/I"}) | {"/MaxLen"}
_BLANK = "This empty field has no confirmed position for the new text."


def _check(value, limit):
    _require(
        type(value) is str
        and len(value) <= limit
        and value.isascii()
        and value.isprintable()
        and (not value or not value.isspace())
        and not any(ch in value for ch in "()\\"),
        "Use one line of printable ASCII within the character limit, without parentheses or backslashes.",
    )


def _stored(obj, limit):
    _require(isinstance(obj, TextStringObject))
    value = str(obj)
    _check(value, limit)
    _require(obj.original_bytes == value.encode("ascii"))
    return value


def _parameters(field):
    _require(set(field) <= _FIELD and field.get("/FT") == "/Tx")
    limit = cb._integer(field, "/MaxLen")
    _require(1 <= limit <= 128)
    value = _stored(field.get("/V"), limit)
    if "/DV" in field:
        _stored(field.get("/DV"), limit)
    ap = field.get("/AP")
    _require(isinstance(ap, DictionaryObject) and set(ap) == {"/N"})
    normal = ap.get("/N")
    _require(isinstance(normal, IndirectObject))
    return limit, value, normal


def _position(reader, refs, index, field, raw):
    """For a blank with no Tm, prove the layout against a populated sibling.

    The default appearance specifies the font and ink, not the baseline. Only
    accept an identical one-point frame, clip, height and text style on this
    page. Every matching populated field must agree on the origin.
    """
    _require(raw.endswith(b"\n0 g\n0 G\nQ\nEMC\n"), _BLANK)
    _require(isinstance(field.get("/DA"), TextStringObject), _BLANK)
    style = re.fullmatch(rb"/Helv ([1-9]\d?) Tf ((?:[.0-9]+ ){3}rg)", field["/DA"].original_bytes)
    height = field["/Rect"][3] - field["/Rect"][1]
    _require(style and height == int(height) and 12 <= height <= 96, _BLANK)
    baseline = int(height) - int(style[1]) - 2
    entries = reader.pages[index]["/Annots"]
    _require(len(entries) <= 128 and baseline > 2, _BLANK)
    proven = False
    for ref in entries:
        other = ref.get_object()
        if (
            other.get("/FT") != "/Tx"
            or not other.get("/V")
            or cb._integer(other, "/Ff") not in (0, 1, 2, 3)
            or any(other.get(key) != field.get(key) for key in ("/DA", "/MK", "/BS"))
            or other["/Rect"][3] - other["/Rect"][1] != height
        ):
            continue
        _, value, normal = _parameters(other)
        _require(refs[normal.idnum] == 1, _BLANK)
        sample = drawing._appearance(reader, other, normal, value, [value], text=True)
        matrices = [args for args, op in drawing._operators(sample, reader) if op == b"Tm"]
        _require(matrices == [[1, 0, 0, 1, 4, baseline]], _BLANK)
        proven = True
    _require(proven, _BLANK)
    # Never copy a sibling's literal, resources or other operators.
    block = b"BT\n/Helv %s Tf\n%s\n1 0 0 1 4 %d Tm\n() Tj\nET\n" % (
        style[1],
        style[2],
        baseline,
    )
    return raw.removesuffix(b"Q\nEMC\n") + block + b"Q\nEMC\n"


@dataclass(frozen=True)
class TextField:
    ref: int
    info: dict
    normal: int
    raw: bytes

    def apply(self, doc, reader, graph, before, value):
        field = reader.get_object(self.ref)
        limit, current, normal = _parameters(field)
        _require(type(before) is str and current == self.info["value"] == before)
        _require(limit == self.info["limit"] and normal.idnum == self.normal)
        _check(value, limit)
        _require(before != value and (value or not self.info["required"]))
        # Validate the proposed bytes and their ink bounds before changing the
        # private writer. A deliberate clear retains the original empty Tj.
        drawing._appearance(
            reader, field, normal, current, [current, value], text=True, positioned=self.raw
        )
        drawing._write(doc, reader, graph, self.ref, self.normal, self.raw, before, value)

    def verify(self, reader, value):
        field = reader.get_object(self.ref)
        limit, actual, normal = _parameters(field)
        _require(limit == self.info["limit"] and actual == value, cb._FAILED)
        _require(normal.idnum == self.normal, cb._FAILED)
        raw = drawing._appearance(reader, field, normal, value, [value], text=True)
        expected = self.raw.replace(drawing._shown(self.info["value"]), drawing._shown(value))
        _require(raw == expected, cb._FAILED)


def parse(doc, reader, refs, field_ref, data):
    """Called after the shared form, permission, field ownership and geometry guards."""
    field = reader.get_object(field_ref)
    limit, value, normal = _parameters(field)
    flags = cb._integer(field, "/Ff")
    _require(flags in (0, pdf.PDF_FIELD_IS_REQUIRED) and bool(flags) == data["required"])
    _require(refs[normal.idnum] == 1)
    native = m.pdf_load_object(pdf._as_pdf_document(doc), field_ref)
    _require(m.pdf_to_name(m.pdf_dict_gets(native, "FT")) == "Tx")
    _require(m.pdf_to_int64(m.pdf_dict_gets(native, "Ff")) == flags)
    _require(m.pdf_to_int64(m.pdf_dict_gets(native, "MaxLen")) == limit)
    for key in ("V", "DV"):
        if "/" + key in field:
            item = m.pdf_dict_gets(native, key)
            _require(m.pdf_is_string(item) and _text(item, limit) == field["/" + key])
    _require(doc.xref_get_key(field_ref, "AP/N") == ("xref", f"{normal.idnum} 0 R"))
    raw = drawing._decoded(cb._appearance(normal))
    _require(doc.xref_stream(normal.idnum) == raw)
    if not value and b"BT" not in raw:
        raw = _position(reader, refs, data["index"], field, raw)
    drawing._appearance(reader, field, normal, value, [value], text=True, positioned=raw)
    return TextField(field_ref, dict(data, value=value, limit=limit), normal.idnum, raw)
