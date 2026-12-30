"""Verify session-authored annotations on the staged PDF before publication."""

from hashlib import sha256
from struct import pack

import pymupdf as pdf

from .engine import guard
from .markup import subtype

m = pdf.mupdf


def _geometry(values):
    # MuPDF stores real operands as binary32. Its shortest decimal form
    # can look different to pypdf even when it round-trips exactly.
    return pack(f"<{len(values)}f", *values)


def _array(obj, key):
    items = m.pdf_dict_gets(obj, key)
    return _geometry([m.pdf_array_get_real(items, i) for i in range(m.pdf_array_len(items))])


def _appearance(data):
    if not data:
        raise ValueError("A text mark lost its appearance.")
    return sha256(data).digest()


def _keys(obj):
    return {m.pdf_to_name(m.pdf_dict_get_key(obj, n)) for n in range(m.pdf_dict_len(obj))}


def _independent_keys(obj):
    return {str(name).removeprefix("/") for name in obj}


def _note(item, appearance, native):
    """Check the actual PDF values. MuPDF synthesizes flags and bounds for Text."""
    if native:
        get = m.pdf_dict_gets

        def numbers(obj, key, size):
            array = get(obj, key)
            if m.pdf_array_len(array) != size or not all(
                m.pdf_is_number(m.pdf_array_get(array, i)) for i in range(size)
            ):
                raise ValueError("Invalid note geometry.")
            return tuple(m.pdf_array_get_real(array, i) for i in range(size))

        flags = get(item, "F")
        valid = (
            m.pdf_is_indirect(item)
            and m.pdf_to_name(get(item, "Name")) == "Note"
            and m.pdf_is_string(get(item, "NM"))
            and m.pdf_is_string(get(item, "Contents"))
            and m.pdf_is_int(flags)
            and m.pdf_to_int64(flags) == 28
        )
    else:
        from pypdf.generic import (
            ArrayObject,
            FloatObject,
            NameObject,
            NumberObject,
            TextStringObject,
        )

        def numbers(obj, key, size):
            array = obj["/" + key]
            if (
                not isinstance(array, ArrayObject)
                or len(array) != size
                or not all(isinstance(n, (NumberObject, FloatObject)) for n in array)
            ):
                raise ValueError("Invalid note geometry.")
            return tuple(array)

        valid = (
            item.indirect_reference is not None
            and isinstance(item["/Name"], NameObject)
            and item["/Name"] == "/Note"
            and isinstance(item["/NM"], TextStringObject)
            and isinstance(item["/Contents"], TextStringObject)
            and isinstance(item["/F"], NumberObject)
            and item["/F"] == 28
        )
    x, y, right, top = numbers(item, "Rect", 4)
    # The origin can change relative to a later crop. Compare all four raw
    # coordinates to the working copy below, allowing rounding only for size.
    return (
        valid
        and abs(right - x - 16) <= 0.005
        and abs(top - y - 16) <= 0.005
        and numbers(item, "C", 3) == (1, 1, 0)
        and numbers(appearance, "BBox", 4) == (0, 0, 16, 16)
        and numbers(appearance, "Matrix", 6) == (1, 0, 0, 1, 0, 0)
    )


def _graphics(item, appearance, parent_ok, index, *, native):
    """Validate the small graphics vocabulary emitted by the pinned writer.

    Opacity and blending can change outside the painted byte stream. Never
    apply these restrictions to imported annotations, only our own output.
    """
    if native:
        keys, get, name = _keys, m.pdf_dict_gets, m.pdf_to_name
    else:
        keys = _independent_keys

        def get(obj, key):
            return obj["/" + key]

        def name(value):
            from pypdf.generic import NameObject

            return str(value).removeprefix("/") if isinstance(value, NameObject) else ""

    error = f"Text mark verification failed on page {index + 1}."
    if not parent_ok:
        raise ValueError(error)
    mark_keys = {"Type", "Subtype", "P", "Rect", "AP", "F", "NM", "C"}
    drawing_keys = {"Type", "Subtype", "BBox", "Matrix"}
    kind = name(get(item, "Subtype"))
    if kind == "Text":
        mark_keys.add("Name")
        if not _note(item, appearance, native):
            raise ValueError(error)
    elif kind == "Ink":
        mark_keys.update({"InkList", "BS", "RD"})
    else:
        mark_keys.add("QuadPoints")
    if kind == "Highlight":
        mark_keys.add("BM")
        drawing_keys.add("Resources")
        resources = get(appearance, "Resources")
        states = get(resources, "ExtGState")
        state = get(states, "H")
        if (
            keys(resources) != {"ExtGState"}
            or keys(states) != {"H"}
            or keys(state) != {"BM"}
            or name(get(state, "BM")) != "Multiply"
            or name(get(item, "BM")) != "Multiply"
        ):
            raise ValueError(error)
    if (
        keys(item) - {"Contents"} != mark_keys
        or keys(get(item, "AP")) != {"N"}
        or keys(appearance) - {"Length", "Filter"} != drawing_keys
        or name(get(item, "Type")) != "Annot"
        or name(get(appearance, "Type")) != "XObject"
        or name(get(appearance, "Subtype")) != "Form"
    ):
        raise ValueError(error)


def native(document, index, wanted, cancel):
    node = m.pdf_lookup_page_obj(pdf._as_pdf_document(document), index)
    entries = m.pdf_dict_gets(node, "Annots")
    for i in range(m.pdf_array_len(entries)):
        guard(cancel)
        item = m.pdf_array_get(entries, i)
        key = m.pdf_to_text_string(m.pdf_dict_gets(item, "NM"))
        if key not in wanted:
            # A detached popup can still point at a managed annotation even
            # when the annotation itself has no /Popup key.
            if m.pdf_to_name(m.pdf_dict_gets(item, "Subtype")) == "Popup":
                parent = m.pdf_dict_gets(item, "Parent")
                if m.pdf_to_text_string(m.pdf_dict_gets(parent, "NM")) in wanted:
                    raise ValueError(f"Text mark verification failed on page {index + 1}.")
            continue
        appearance = m.pdf_dict_gets(m.pdf_dict_gets(item, "AP"), "N")
        if not m.pdf_is_stream(appearance):
            raise ValueError("A text mark has no appearance.")
        parent = m.pdf_dict_gets(item, "P")
        parent_ok = m.pdf_to_num(parent) == m.pdf_to_num(node) and m.pdf_to_gen(
            parent
        ) == m.pdf_to_gen(node)
        _graphics(item, appearance, parent_ok, index, native=True)
        drawing = document.xref_stream(m.pdf_to_num(appearance))
        kind = m.pdf_to_name(m.pdf_dict_gets(item, "Subtype"))
        if kind == "Ink":
            from .freehand_verify import signature

            points = signature(node, item, appearance, drawing, wanted[key], cancel, native=True)
        else:
            points = _array(item, "QuadPoints")
        yield (
            key,
            kind,
            m.pdf_to_text_string(m.pdf_dict_gets(item, "Contents")),
            points,
            _array(item, "Rect"),
            _array(item, "C"),
            m.pdf_to_int(m.pdf_dict_gets(item, "F")),
            _array(appearance, "BBox"),
            _array(appearance, "Matrix"),
            _appearance(drawing),
        )


def independent(pages, index, wanted, cancel):
    page = pages[index]
    for ref in page["/Annots"] if "/Annots" in page else ():
        guard(cancel)
        item = ref.get_object()
        if "/NM" not in item or item["/NM"] not in wanted:
            if item.get("/Subtype") == "/Popup" and "/Parent" in item:
                parent = item["/Parent"]
                if isinstance(parent, dict) and "/NM" in parent and parent["/NM"] in wanted:
                    raise ValueError(f"Text mark verification failed on page {index + 1}.")
            continue
        appearance = item["/AP"]["/N"]
        parent_ok = "/P" in item and item.raw_get("/P") == page.indirect_reference
        _graphics(item, appearance, parent_ok, index, native=False)
        drawing = appearance.get_data()
        kind = str(item["/Subtype"]).removeprefix("/")
        if kind == "Ink":
            from .freehand_verify import signature

            points = signature(
                page, item, appearance, drawing, wanted[item["/NM"]], cancel, native=False
            )
        else:
            points = _geometry(item["/QuadPoints"] if "/QuadPoints" in item else [])
        yield (
            item["/NM"],
            kind,
            item["/Contents"] if "/Contents" in item else "",
            points,
            _geometry(item["/Rect"]),
            _geometry(item["/C"]),
            int(item["/F"]),
            _geometry(appearance["/BBox"]),
            _geometry(appearance["/Matrix"] if "/Matrix" in appearance else []),
            _appearance(drawing),
        )


def check(document, staged, pages, cancel):
    reader = native if isinstance(staged, pdf.Document) else independent
    for index, wanted in pages.items():
        guard(cancel)
        try:
            prior = list(native(document, index, wanted, cancel))
            current = list(reader(staged, index, wanted, cancel))
        except (
            LookupError,
            TypeError,
            AttributeError,
            ValueError,
            ArithmeticError,
            m.FzErrorBase,
        ) as exc:
            raise ValueError(f"Text mark verification failed on page {index + 1}.") from exc
        active = {key for key, state in wanted.items() if state is not None}
        if prior != current or len(current) != len(active) or {a[0] for a in current} != active:
            raise ValueError(f"Text mark verification failed on page {index + 1}.")
        for identifier, kind, comment, points, *_ in current:
            op = wanted[identifier]
            if kind != subtype(op) or comment != op["comment"]:
                raise ValueError(f"Unexpected text mark on page {index + 1}.")
            if kind == "Text":
                if not comment:
                    raise ValueError(f"Missing note text on page {index + 1}.")
            elif kind != "Ink" and len(points) != 32 * len(op["rects"]):
                raise ValueError(f"Unexpected text mark on page {index + 1}.")
