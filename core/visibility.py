"""Default screen visibility for independent optional content groups."""

import re
from contextlib import closing
from hashlib import sha256

import pymupdf as pdf

from .vectors import _raster, guard

UNSUPPORTED = "Only independent, unlocked View layers with simple default visibility are supported."


def inspect(doc):
    root = doc.pdf_catalog()

    def key(name):
        return doc.xref_get_key(root, "OCProperties/" + name)

    def refs(name):
        kind, raw = key(name)
        if kind == "null":
            return []
        if kind != "array" or not re.fullmatch(r"\[(?:\d+ 0 R ?)*\]", raw):
            raise ValueError(UNSUPPORTED)
        return [int(x) for x in re.findall(r"(\d+) 0 R", raw)]

    if doc.xref_get_key(root, "OCProperties")[0] == "null":
        raise ValueError("This document has no PDF layers.")
    if (
        doc.xref_get_key(root, "OCProperties")[0] != "dict"
        or key("D")[0] != "dict"
        or key("D/BaseState")[1] not in ("null", "/ON", "/OFF")
        or key("D/Intent")[1] not in ("null", "/View", "[/View]")
        or any(
            key(name)[1] not in ("null", "[]")
            for name in ("Configs", "D/AS", "D/Locked", "D/RBGroups")
        )
    ):
        raise ValueError(UNSUPPORTED)
    ids = refs("OCGs")
    on, off = refs("D/ON"), refs("D/OFF")
    if (
        not 1 <= len(ids) <= 256
        or len(set(ids)) != len(ids)
        or len(set(on + off)) != len(on + off)
        or not set(on + off) <= set(ids)
    ):
        raise ValueError(UNSUPPORTED)
    native = pdf._as_pdf_document(doc)
    m = pdf.mupdf
    if m.pdf_count_layers(native) != len(ids):
        raise ValueError(UNSUPPORTED)
    slots = {m.pdf_layer_name(native, i): i for i in range(len(ids))}
    rows = []
    base = key("D/BaseState")[1] != "/OFF"
    for x in ids:
        kind, name = doc.xref_get_key(x, "Name")
        visible = x in on or (base and x not in off)
        if (
            doc.xref_get_key(x, "Type")[1] != "/OCG"
            or kind != "string"
            or not name.strip()
            or len(name) > 256
            or not name.isprintable()
            or doc.xref_get_key(x, "Intent")[1] not in ("null", "/View", "[/View]")
            or doc.xref_get_key(x, "Usage/View")[0] != "null"
            or name not in slots
            or bool(m.pdf_layer_is_enabled(native, slots.pop(name))) != visible
        ):
            raise ValueError(UNSUPPORTED)
        rows.append(dict(name=name, visible=visible))
    token = sha256(repr((ids, rows)).encode()).hexdigest()
    return ids, dict(token=token, rows=rows)


def validate(op):
    if (
        set(op) != {"kind", "page", "token", "visible"}
        or op["kind"] != "visibility"
        or type(op["page"]) is not int
        or op["page"] < 0
        or not isinstance(op["token"], str)
        or not re.fullmatch("[0-9a-f]{64}", op["token"])
        or type(op["visible"]) is not list
        or not 1 <= len(op["visible"]) <= 256
        or any(type(v) is not bool for v in op["visible"])
    ):
        raise ValueError("Invalid layer visibility.")


def apply(doc, op, cancel):
    validate(op)
    guard(cancel)
    ids, data = inspect(doc)
    values = op["visible"]
    if (
        data["token"] != op["token"]
        or len(values) != len(ids)
        or values == [r["visible"] for r in data["rows"]]
    ):
        raise ValueError("Layers changed or no change selected. Review again.")
    for key, state in (("ON", True), ("OFF", False)):
        refs = " ".join(f"{x} 0 R" for x, v in zip(ids, values, strict=True) if v == state)
        doc.xref_set_key(doc.pdf_catalog(), "OCProperties/D/" + key, "[" + refs + "]")
    native = pdf._as_pdf_document(doc)
    states = {r["name"]: v for r, v in zip(data["rows"], values, strict=True)}
    for i in range(len(ids)):
        pdf.mupdf.pdf_enable_layer(native, i, int(states[pdf.mupdf.pdf_layer_name(native, i)]))
    if [r["visible"] for r in inspect(doc)[1]["rows"]] != values:
        raise ValueError("Cannot verify layer visibility.")
    guard(cancel)


def review(session, index, cancel, change=None):
    if session.reason:
        raise ValueError(session.reason)
    session._check_source_pages(cancel)
    guard(cancel)
    if change is None:
        _, data = inspect(session.doc)
        raster = _raster(session.doc[index])
    else:
        op = dict(kind="visibility", page=index, **change)
        validate(op)
        with closing(session._candidate([*session.past, op], cancel)) as candidate:
            raster = _raster(candidate[index])
            data = dict(token=op["token"])
    guard(cancel)
    return dict(data, width=raster.width, height=raster.height), raster
