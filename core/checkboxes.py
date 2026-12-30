"""Save explicitly reviewed form fields to a separate verified PDF."""

import re
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unicodedata import normalize

import pymupdf as pdf
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    FloatObject,
    IndirectObject,
    NameObject,
    NumberObject,
    StreamObject,
    TextStringObject,
)

from .engine import _Document, check_page_objects, guard, open_pdf
from .form_fields import MAX_LABEL, MAX_NAME, _geometry, _text
from .storage import lock_source, publish_export

m = pdf.mupdf
MAX_BYTES = 32 << 20
MAX_FIELDS = 4096
MAX_PAGES = 1024
MAX_OBJECTS = 20_000
_UNSUPPORTED = "Only simple, visible controls in unsigned forms are supported."
_FAILED = "The form copy did not pass verification. No file was published."
_PERMISSIONS = sum(getattr(pdf, name) for name in dir(pdf) if name.startswith("PDF_PERM_"))
_DISALLOWED = frozenset(
    "/A /AA /JS /JavaScript /OpenAction /Next /XFA /CO /Perms /SigFlags /ByteRange "
    "/TransformMethod /DocMDP /UR3 /EmbeddedFiles /EF /Collection /RichMediaContent "
    "/OC /OCProperties /Encrypt /XRefStm /Prev /Linearized".split()
)


def _require(valid, reason=_UNSUPPORTED):
    if not valid:
        raise ValueError(reason)


def _freeze(obj, refs, depth=0):
    """Capture the direct object tree. References never recurse into their targets."""
    _require(depth < 48)
    if isinstance(obj, IndirectObject):
        _require(obj.generation == 0)
        refs[obj.idnum] += 1
        return "ref", obj.idnum
    if isinstance(obj, DictionaryObject):
        _require(_DISALLOWED.isdisjoint(obj))
        _require(obj.get("/Type") not in ("/Action", "/Sig", "/DocTimeStamp", "/XRef", "/ObjStm"))
        _require(
            obj.get("/FT") != "/Sig"
            and obj.get("/S") not in ("/JavaScript", "/Launch", "/SubmitForm")
        )
        values = tuple((k, _freeze(v, refs, depth + 1)) for k, v in sorted(obj.items()))
        # Compare encoded stream data, including all appearance and content streams.
        raw = sha256(obj._data).digest() if isinstance(obj, StreamObject) else None
        return "dict", values, raw
    if isinstance(obj, ArrayObject):
        return "array", tuple(_freeze(v, refs, depth + 1) for v in obj)
    if isinstance(obj, FloatObject):
        # pypdf formats numbers for display and can round distinct coordinates.
        return "real", float(obj)
    if isinstance(obj, TextStringObject):
        return "text", obj.original_bytes
    return type(obj).__name__, str(obj)


def _snapshot(reader, cancel):
    _require(not reader.is_encrypted and not reader.xref_objStm)
    _require(set(reader.xref) <= {0, 65535} and 0 in reader.xref)
    numbers = reader.xref[0]
    _require(len(numbers) < MAX_OBJECTS, "This form has too many objects to verify.")
    refs, objects = Counter(), {}
    objects[0] = reader.pdf_header, _freeze(reader.trailer, refs)
    for n in numbers:
        guard(cancel)
        _require(n > 0)
        objects[n] = _freeze(reader.get_object(n), refs)
    _require(refs.keys() <= numbers.keys())
    return objects, refs


def _appearance(ref):
    _require(isinstance(ref, IndirectObject))
    obj = ref.get_object()
    _require(
        isinstance(obj, StreamObject)
        and isinstance(obj.get("/Subtype"), NameObject)
        and obj.get("/Subtype") == "/Form"
    )
    _require(obj.get("/Matrix", [1, 0, 0, 1, 0, 0]) == [1, 0, 0, 1, 0, 0])
    bounds = obj.get("/BBox")
    _require(isinstance(bounds, ArrayObject) and len(bounds) == 4)
    box = pdf.Rect(bounds)
    _require(not box.is_empty and box.width <= 14400 and box.height <= 14400)
    return obj


def _state(item, flags, *, radio=False):
    _require(flags in (0, pdf.PDF_FIELD_IS_REQUIRED))
    _require("/Opt" not in item)
    ap = item["/AP"]
    _require("/N" in ap and set(ap) <= {"/N", "/D", "/R"})
    normal = ap["/N"]
    _require(isinstance(normal, DictionaryObject) and len(normal) == 2 and "/Off" in normal)
    on = next(name for name in normal if name != "/Off")
    if radio:
        _require(len(on) <= 65 and re.fullmatch(r"/[a-zA-Z0-9_-]+(?: [a-zA-Z0-9_-]+)*", on))
        _require(on.casefold() != "/off")
    else:
        _require(re.fullmatch(r"/[a-zA-Z0-9_-]{1,64}", on))
    for kind in ap:
        states = ap[kind]
        _require(isinstance(states, DictionaryObject) and set(states) == {on, "/Off"})
        a, b = (_appearance(states.get(key)) for key in (on, "/Off"))
        _require(a is not b and a._data != b._data)
    value = item.get("/AS" if radio else "/V")
    _require(isinstance(value, NameObject) and value in normal)
    _require(isinstance(item.get("/AS"), NameObject) and item.get("/AS") == value)
    if "/DV" in item:
        _require(isinstance(item.get("/DV"), NameObject) and item.get("/DV") in normal)
    return str(on), value == on


def _integer(obj, key):
    if key not in obj:
        return 0
    value = obj.get(key)
    _require(isinstance(value, NumberObject) and value >= 0)
    return int(value)


def _separate(rectangles, cancel):
    active = []
    for box in sorted(rectangles, key=lambda r: r.y0):
        guard(cancel)
        active = [r for r in active if r.y1 > box.y0]
        _require(all(r.x1 <= box.x0 or box.x1 <= r.x0 for r in active))
        active.append(box)


# These invisible marks can pass str.isprintable(). Conservative scope
# for fillable field identifiers only. Never change actual PDF names.
_INVISIBLE = re.compile(
    "[\\u034f\\u115f\\u1160\\u17b4\\u17b5\\u180b-\\u180f\\u3164\\ufe00-\\ufe0f\\uffa0\\U000e0100-\\U000e01ef]"
)


def _comparison(name):
    return " ".join(normalize("NFKC", name).casefold().split())


def _name(item, native, names):
    name = _text(m.pdf_dict_gets(native, "T"), MAX_NAME)
    _require(name and name == name.strip() and "." not in name and name not in names)
    _require(not _INVISIBLE.search(name))
    _require(isinstance(item.get("/T"), TextStringObject) and item.get("/T") == name)
    names.add(name)
    return name


def _label(native):
    try:
        return _text(m.pdf_dict_gets(native, "TU"), MAX_LABEL)
    except ValueError:
        # The locator has warned about omitted labels. Always use
        # the verified full name, never the label, as the edit key.
        return ""


@dataclass
class _Group:
    ref: int
    name: str
    label: str
    required: bool
    selected: str
    default: str
    options: dict = field(default_factory=dict)
    unique: set = field(default_factory=set)

    def attach(self, ref, widget, item, index, rect):
        parent = item.get("/Parent")
        _require(isinstance(parent, IndirectObject) and parent.idnum == self.ref)
        _require(m.pdf_to_num(m.pdf_dict_gets(widget, "Parent")) == self.ref)
        _require({"/T", "/TU", "/TM", "/Ff", "/V", "/DV"}.isdisjoint(item))
        if "/FT" in item:
            _require(isinstance(item.get("/FT"), NameObject) and item.get("/FT") == "/Btn")
        on, checked = _state(item, 0, radio=True)
        choice = on[1:]
        _require(choice.casefold() not in self.unique and checked == (choice == self.selected))
        self.unique.add(choice.casefold())
        _require(m.pdf_to_name(m.pdf_dict_gets(widget, "AS")) == (choice if checked else "Off"))
        normal = m.pdf_dict_gets(m.pdf_dict_gets(widget, "AP"), "N")
        _require(m.pdf_dict_len(normal) == 2)
        for state in ("Off", choice):
            _require(
                m.pdf_to_num(m.pdf_dict_gets(normal, state))
                == item["/AP"]["/N"].get("/" + state).idnum
            )
        self.options[choice] = (ref, dict(choice=choice, index=index, rect=list(rect)))

    def public(self):
        return dict(
            name=self.name,
            label=self.label,
            required=self.required,
            selected=self.selected,
            options=[info for _, info in self.options.values()],
        )


def _owners(fields, native, refs, cancel, allow_groups):
    """Only one optional level, a radio parent with direct, unique widget children."""
    native_fields = m.pdf_dict_gets(
        m.pdf_dict_gets(m.pdf_dict_gets(m.pdf_trailer(native), "Root"), "AcroForm"), "Fields"
    )
    _require(m.pdf_array_len(native_fields) == len(fields))
    remaining, top, names = set(), set(), set()
    owners, groups = {}, {}
    for i, ref in enumerate(fields):
        guard(cancel)
        _require(isinstance(ref, IndirectObject) and ref.idnum not in top)
        top.add(ref.idnum)
        obj = ref.get_object()
        raw = m.pdf_array_get(native_fields, i)
        _require(m.pdf_to_num(raw) == ref.idnum)
        if "/Kids" not in obj:
            _require(refs[ref.idnum] == 2 and ref.idnum not in remaining)
            remaining.add(ref.idnum)
            continue
        _require(allow_groups)
        _require(set(obj) <= {"/FT", "/T", "/TU", "/V", "/DV", "/Ff", "/Kids"})
        _require(isinstance(obj.get("/FT"), NameObject) and obj["/FT"] == "/Btn")
        flags = _integer(obj, "/Ff")
        _require(
            flags & ~(pdf.PDF_BTN_FIELD_IS_NO_TOGGLE_TO_OFF | pdf.PDF_FIELD_IS_REQUIRED)
            == pdf.PDF_BTN_FIELD_IS_RADIO
        )
        kids = obj.get("/Kids")
        _require(isinstance(kids, ArrayObject) and 2 <= len(kids) <= MAX_FIELDS)
        _require(refs[ref.idnum] == len(kids) + 1 and len(remaining) + len(kids) <= MAX_FIELDS)
        native_kids = m.pdf_dict_gets(raw, "Kids")
        _require(m.pdf_array_len(native_kids) == len(kids))
        name = _name(obj, raw, names)
        value = obj.get("/V")
        default = obj.get("/DV", value)
        _require(isinstance(value, NameObject) and isinstance(default, NameObject))
        _require(m.pdf_to_name(m.pdf_dict_gets(raw, "V")) == value[1:])
        group = groups[name] = _Group(
            ref.idnum,
            name,
            _label(raw),
            bool(flags & pdf.PDF_FIELD_IS_REQUIRED),
            value[1:],
            default[1:],
        )
        for position, kid in enumerate(kids):
            guard(cancel)
            _require(isinstance(kid, IndirectObject) and refs[kid.idnum] == 2)
            _require(kid.idnum not in remaining and kid.idnum not in top)
            _require(m.pdf_to_num(m.pdf_array_get(native_kids, position)) == kid.idnum)
            remaining.add(kid.idnum)
            owners[kid.idnum] = group
    _require(len(remaining) <= MAX_FIELDS)
    return remaining, owners, groups


@dataclass(frozen=True)
class _Fields:
    boxes: dict
    groups: dict
    dropdowns: dict
    texts: dict


def _controls(doc, reader, refs, cancel, progress, *, allow_groups, allow_dropdowns, allow_text):
    form = reader.trailer["/Root"]["/AcroForm"]
    _require(set(form) <= {"/Fields", "/DA", "/DR", "/Q", "/NeedAppearances"})
    _require("/NeedAppearances" not in form or form.get("/NeedAppearances").value is False)
    fields = form["/Fields"]
    _require(isinstance(fields, ArrayObject) and 0 < len(fields) <= MAX_FIELDS)
    _require(len(reader.pages) == len(doc))
    native = pdf._as_pdf_document(doc)
    remaining, owners, groups = _owners(fields, native, refs, cancel, allow_groups)
    boxes, names = {}, set(groups)
    menus, texts, options = {}, {}, 0
    for index, page in enumerate(reader.pages):
        guard(cancel)
        owner = m.pdf_lookup_page_obj(native, index)
        _require(m.pdf_to_num(owner) == page.indirect_reference.idnum)
        entries = page.get("/Annots", ArrayObject())
        if isinstance(entries, IndirectObject):
            _require(refs[entries.idnum] == 1)
            entries = entries.get_object()
        _require(isinstance(entries, ArrayObject))
        native_entries = m.pdf_dict_gets(owner, "Annots")
        _require(m.pdf_array_len(native_entries) == len(entries))
        matrix, area = _geometry(owner)
        occupied = []
        for position, ref in enumerate(entries):
            guard(cancel)
            _require(isinstance(ref, IndirectObject) and ref.idnum in remaining)
            remaining.remove(ref.idnum)
            widget = m.pdf_array_get(native_entries, position)
            _require(m.pdf_to_num(widget) == ref.idnum)
            item = ref.get_object()
            _require(
                isinstance(item.get("/Subtype"), NameObject)
                and item.get("/Subtype") == "/Widget"
                and not isinstance(item, StreamObject)
            )
            _require({"/Kids", "/RV", "/Lock", "/SV"}.isdisjoint(item))
            _require(item.get("/P", page.indirect_reference) == page.indirect_reference)
            _require(_integer(item, "/F") in (0, pdf.PDF_ANNOT_IS_PRINT))
            _require(_integer(item.get("/MK", {}), "/R") == 0)
            source = item.get("/Rect")
            _require(isinstance(source, ArrayObject) and len(source) == 4)
            native_rect = pdf.Rect(m.pdf_to_rect(m.pdf_dict_gets(widget, "Rect")))
            _require(
                not native_rect.is_empty
                and all(abs(a - b) <= 0.001 for a, b in zip(native_rect, source, strict=True))
            )
            rect = native_rect * matrix
            _require(rect in area and not rect.is_empty)
            occupied.append(rect)
            valid_size = 2 <= min(rect.width, rect.height) and max(rect.width, rect.height) <= 256
            if ref.idnum in owners:
                _require(valid_size)
                owners[ref.idnum].attach(ref.idnum, widget, item, index, rect)
                continue
            _require("/Parent" not in item)
            name = _name(item, widget, names)
            flags, kind = _integer(item, "/Ff"), item.get("/FT")
            _require(isinstance(kind, NameObject))
            if kind in ("/Tx", "/Ch"):
                base = pdf.PDF_CH_FIELD_IS_COMBO if kind == "/Ch" else 0
                _require(flags & ~3 == base and set(item["/AP"]) == {"/N"})
                _appearance(item["/AP"].get("/N"))
                requested = allow_dropdowns if kind == "/Ch" else allow_text
                if requested and not flags & pdf.PDF_FIELD_IS_READ_ONLY:
                    # The appearance uses PDF units. Limit the actual region
                    # sampled at 144 dpi after UserUnit, cropping and rotation.
                    short, long = sorted((rect.width, rect.height))
                    _require(2 <= short <= 96 and long <= 1024)
                    data = dict(
                        index=index,
                        name=name,
                        label=_label(widget),
                        rect=list(rect),
                        required=bool(flags & pdf.PDF_FIELD_IS_REQUIRED),
                    )
                    if kind == "/Ch":
                        from . import dropdowns

                        menu = dropdowns.parse(doc, reader, refs, ref.idnum, data)
                        options += len(menu.info["options"])
                        _require(options <= 16_384)
                        menus[name] = menu
                    else:
                        from . import form_text

                        texts[name] = form_text.parse(doc, reader, refs, ref.idnum, data)
                continue
            _require(kind == "/Btn" and valid_size)
            on, checked = _state(item, flags)
            for key in ("V", "AS"):
                _require(
                    m.pdf_to_name(m.pdf_dict_gets(widget, key)) == (on[1:] if checked else "Off")
                )
            label = _label(widget)
            data = dict(
                index=index,
                name=name,
                label=label,
                rect=list(rect),
                checked=checked,
                required=bool(flags & pdf.PDF_FIELD_IS_REQUIRED),
            )
            boxes[name] = (ref.idnum, on, data)
        _separate(occupied, cancel)
        if progress:
            progress(index + 1, len(doc))
    _require(not remaining and (boxes or groups or menus or texts))
    # Reject ambiguous keys even for a form with only checkboxes.
    _require(len({_comparison(name) for name in names}) == len(names))
    for group in groups.values():
        _require(group.selected in group.options and group.default in group.options)
    guard(cancel)
    return _Fields(boxes, groups, menus, texts)


def _allowed(doc):
    _require(not doc.is_repaired and not doc.is_encrypted and not doc.needs_pass)
    _require(doc.version_count == 1 and doc.get_sigflags() <= 0)
    _require(doc.permissions & _PERMISSIONS == _PERMISSIONS)
    _require(doc.xref_get_key(-1, "Encrypt")[0] == "null")
    _require(len(doc) <= MAX_PAGES and doc.xref_length() <= MAX_OBJECTS)


@contextmanager
def _source(session, cancel, progress, *, allow_groups, allow_dropdowns, allow_text):
    guard(cancel)
    session.unchanged()
    _require(not session.past and not session.future)
    _allowed(session.doc)
    _require(session.stamp[2] <= MAX_BYTES, "This form is too large to verify safely.")
    with lock_source(session.path) as stream, open_pdf(session.path) as doc:
        _allowed(doc)
        check_page_objects(doc, cancel)
        with closing(PdfReader(stream, strict=True)) as reader:
            graph, refs = _snapshot(reader, cancel)
            fields = _controls(
                doc,
                reader,
                refs,
                cancel,
                progress,
                allow_groups=allow_groups,
                allow_dropdowns=allow_dropdowns,
                allow_text=allow_text,
            )
            _allowed(doc)
            session.unchanged()
            guard(cancel)
            yield doc, reader, graph, fields


def _plan(changes):
    _require(
        type(changes) is list and 0 < len(changes) <= MAX_FIELDS, "Choose one or more checkboxes."
    )
    result = {}
    for change in changes:
        _require(type(change) is dict and set(change) == {"name", "before", "checked"})
        name, before, checked = change["name"], change["before"], change["checked"]
        _require(type(name) is str and name and name not in result)
        _require(type(before) is bool and type(checked) is bool and before != checked)
        result[name] = before
    return result


def _pixels(doc, box):
    page = doc[box["index"]]
    return page.get_pixmap(matrix=pdf.Matrix(2, 2), clip=pdf.Rect(box["rect"]), annots=True).digest


def _write(doc, target, cancel):
    guard(cancel)
    data = doc.tobytes(no_new_id=True, raise_on_repair=True)
    _require(0 < len(data) <= MAX_BYTES, _FAILED)
    guard(cancel)
    if target.write(data) != len(data):
        raise OSError("Incomplete PDF write.")
    target.flush()


def _safe(fn):
    """Do not propagate malformed dictionary data or private names in parser messages."""
    from functools import wraps

    @wraps(fn)
    def public(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (
            PdfReadError,
            KeyError,
            AttributeError,
            TypeError,
            OverflowError,
            IndexError,
            RecursionError,
        ):
            raise ValueError(_UNSUPPORTED) from None

    return public


@_safe
def inspect(
    session, cancel, progress, *, include_choices=False, include_dropdowns=False, include_text=False
):
    """Return only explicitly requested interactive controls, never other values."""
    _require(type(include_choices) is bool)
    _require(type(include_dropdowns) is bool and (include_choices or not include_dropdowns))
    _require(type(include_text) is bool and (include_choices or not include_text))
    with _source(
        session,
        cancel,
        progress,
        allow_groups=include_choices,
        allow_dropdowns=include_dropdowns,
        allow_text=include_text,
    ) as (_, _, _, fields):
        result = {"boxes": [box for ref, on, box in fields.boxes.values()]}
        if include_choices:
            result["groups"] = [g.public() for g in fields.groups.values()]
        if include_dropdowns:
            result["dropdowns"] = [menu.info for menu in fields.dropdowns.values()]
        if include_text:
            result["texts"] = [item.info for item in fields.texts.values()]
        return result


def _choices(selections, occupied, *, text=False):
    choices = {}
    key = "value" if text else "selected"
    for row in selections:
        _require(type(row) is dict and set(row) == {"name", "before", key})
        name, before, selected = row["name"], row["before"], row[key]
        _require(type(name) is str and name)
        _require(type(before) is str and type(selected) is str)
        if text:
            _require(len(before) <= 128 and len(selected) <= 128)
            _require(
                before.rstrip(" ") != selected.rstrip(" "),
                "Changing only trailing spaces has no visible effect. Edit the text or restore it.",
            )
        else:
            _require(before and selected)
        _require(name not in choices and name not in occupied and selected != before)
        choices[name] = (before, selected)
    return choices


def _plans(changes, selections, dropdowns, texts):
    if selections is None:
        _require(dropdowns is None and texts is None)
        return _Fields(_plan(changes), {}, {}, {})
    menus = [] if dropdowns is None else dropdowns
    values = [] if texts is None else texts
    _require(
        type(changes) is list
        and type(selections) is list
        and type(menus) is list
        and type(values) is list
        and 0 < len(changes) + len(selections) + len(menus) + len(values) <= MAX_FIELDS
    )
    plan = _plan(changes) if changes else {}
    choices = _choices(selections, plan)
    occupied = plan.keys() | choices.keys()
    selected = _choices(menus, occupied)
    updates = _choices(values, occupied | selected.keys(), text=True)
    return _Fields(plan, choices, selected, updates)


@_safe
def save(session, cancel, progress, *, path, changes, selections=None, dropdowns=None, texts=None):
    """Stage and verify a distinct interactive copy. Never mutate the live session."""
    _require(Path(path).suffix.lower() == ".pdf", "Choose a new PDF filename.")
    updates = _plans(changes, selections, dropdowns, texts)

    def verify():
        session.unchanged()
        guard(cancel)

    def step(done, pages):
        if progress:
            progress(done, pages + 2)
        guard(cancel)

    with _source(
        session,
        cancel,
        step,
        allow_groups=selections is not None,
        allow_dropdowns=dropdowns is not None,
        allow_text=texts is not None,
    ) as (doc, reader, graph, fields):
        expected = {}
        regions = []
        appearances = []
        # Only explicitly reviewed, editable fields participate in this check.
        # Read-only and password fields must never be solicited or exposed.
        for name, control in fields.texts.items():
            guard(cancel)
            if control.info["required"]:
                value = updates.texts[name][1] if name in updates.texts else control.info["value"]
                _require(value.strip(), "Complete the required text fields before saving.")
        with open_pdf(session.path) as original:
            for name, old in updates.boxes.items():
                guard(cancel)
                _require(
                    name in fields.boxes and fields.boxes[name][2]["checked"] == old,
                    "A checkbox no longer matches this request. Review the form again.",
                )
                n, on, data = fields.boxes[name]
                expected[n] = dict.fromkeys(("V", "AS"), "/Off" if old else on)
                regions.append((data, _pixels(original, data)))
            for name, (old, new) in updates.groups.items():
                guard(cancel)
                group = fields.groups.get(name)
                _require(
                    group and group.selected == old and new in group.options,
                    "A radio group no longer matches this request. Review the form again.",
                )
                expected[group.ref] = {"V": "/" + new}
                for choice, state in ((old, "/Off"), (new, "/" + new)):
                    guard(cancel)
                    ref, data = group.options[choice]
                    expected[ref] = {"AS": state}
                    regions.append((data, _pixels(original, data)))
            for name, (old, new) in updates.dropdowns.items():
                guard(cancel)
                menu = fields.dropdowns.get(name)
                _require(
                    menu and menu.info["selected"] == old and new in menu.info["options"],
                    "A dropdown no longer matches this request. Review the form again.",
                )
                regions.append((menu.info, _pixels(original, menu.info)))
                menu.apply(doc, reader, graph, old, new)
                appearances.append((menu, new))
            for name, (old, new) in updates.texts.items():
                guard(cancel)
                item = fields.texts.get(name)
                _require(
                    item and item.info["value"] == old,
                    "A text field no longer matches this request. Review the form again.",
                )
                _require(
                    len(new) <= item.info["limit"] and (new.strip() or not item.info["required"]),
                    "Check the length and required status of the changed text fields.",
                )
                regions.append((item.info, _pixels(original, item.info)))
                item.apply(doc, reader, graph, old, new)
                appearances.append((item, new))
            _allowed(original)
        for ref, values in expected.items():
            guard(cancel)
            # Mutate only the independent expectation and the private writer.
            obj = DictionaryObject(reader.get_object(ref))
            for key, state in values.items():
                obj[NameObject("/" + key)] = NameObject(state)
                doc.xref_set_key(ref, key, state.replace(" ", "#20"))
            graph[ref] = _freeze(obj, Counter())
        verify()
        with publish_export(path, verify) as staged:
            _write(doc, staged, cancel)
            step(len(doc) + 1, len(doc))
            staged.seek(0)
            data = staged.read(MAX_BYTES + 1)
            _require(0 < len(data) <= MAX_BYTES, _FAILED)
            with closing(PdfReader(BytesIO(data), strict=True)) as probe:
                _require(graph == _snapshot(probe, cancel)[0], _FAILED)
                for control, new in appearances:
                    guard(cancel)
                    control.verify(probe, new)
            with _Document(stream=data, filetype="pdf") as copy:
                _allowed(copy)
                _require(len(copy) == len(doc), _FAILED)
                for control, new in appearances:
                    guard(cancel)
                    _require(copy.xref_get_key(control.ref, "V") == ("string", new), _FAILED)
                for info, before in regions:
                    guard(cancel)
                    _require(_pixels(copy, info) != before, _FAILED)
                _allowed(copy)
            step(len(doc) + 2, len(doc))
        return {"changed": len(updates.boxes) + len(updates.groups) + len(appearances)}
