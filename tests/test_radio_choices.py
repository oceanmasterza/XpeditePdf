"""Generated, unsigned radio forms. Compare native controls and independent rendered pages."""

from contextlib import closing
from io import BytesIO
from threading import Event
from unittest.mock import patch

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from pypdf.generic import NameObject
from reportlab.pdfbase.acroform import AcroForm
from reportlab.pdfgen.canvas import Canvas

from benchmarks.equipment import sheet
from core import checkboxes as cb
from core.engine import Session
from tests.test_checkboxes import pixels

WEST, MAIN = "West landing", "Main workshop"
DESK = dict(name="desk", before=WEST, selected=MAIN)
CASE = dict(name="case_included", before=True, checked=False)


def workshop(case=True):
    """Generate ground truth at creation time. Never call the form writer."""
    original = AcroForm.radio

    def radio(self, *args, **kwargs):
        kwargs["selected"] = kwargs["value"] == MAIN
        return original(self, *args, **kwargs)

    with patch.object(AcroForm, "radio", radio):
        return sheet(case=case)


def choices(session):
    return cb.inspect(session, Event(), None, include_choices=True)


def save(session, dest, selections, changes=None, **kwargs):
    return cb.save(
        session,
        kwargs.get("cancel", Event()),
        kwargs.get("progress"),
        path=dest,
        changes=[] if changes is None else changes,
        selections=selections,
    )


def radio_states(data):
    api = pdfium.raw
    checked = []
    with closing(pdfium.PdfDocument(data)) as doc:
        doc.init_forms()
        for n in range(len(doc)):
            with closing(doc[n]) as page:
                for i in range(api.FPDFPage_GetAnnotCount(page)):
                    annot = api.FPDFPage_GetAnnot(page, i)
                    try:
                        if (
                            api.FPDFAnnot_GetFormFieldType(doc.formenv, annot)
                            == api.FPDF_FORMFIELD_RADIOBUTTON
                        ):
                            checked.append(bool(api.FPDFAnnot_IsChecked(doc.formenv, annot)))
                    finally:
                        api.FPDFPage_CloseAnnot(annot)
    return checked


def appearances(data, selected):
    result = {}
    with closing(PdfReader(BytesIO(data), strict=True)) as reader:
        groups = [
            obj
            for obj in reader.trailer["/Root"]["/AcroForm"]["/Fields"]
            if "/Kids" in obj.get_object()
        ]
        assert [f.get_object()["/T"] for f in groups] == list(selected)
        for group in groups:
            parent = group.get_object()
            value = selected[parent["/T"]]
            assert isinstance(parent["/V"], NameObject) and parent["/V"] == "/" + value
            for child in parent["/Kids"]:
                widget = child.get_object()
                assert widget.raw_get("/Parent") == group
                assert not {"/V", "/DV", "/Ff", "/T"} & widget.keys()
                normal = widget["/AP"]["/N"]
                assert isinstance(widget["/AS"], NameObject)
                assert widget["/AS"] == ("/" + value if "/" + value in normal else "/Off")
                for role, states in widget["/AP"].items():
                    for state, stream in states.items():
                        result[child.idnum, role, state] = (
                            stream.idnum,
                            stream.get_object().get_data(),
                        )
    return result


@pytest.mark.parametrize("change_case,change_desk", [(False, True), (True, False), (True, True)])
def test_equipment_independent_form_state_and_page_pixels(tmp_path, change_case, change_desk):
    original = sheet()
    src, output = tmp_path / "Equipment.pdf", tmp_path / "Checked.pdf"
    src.write_bytes(original)
    with closing(Session(src)) as s:
        before = s.state()
        with pytest.raises(ValueError):
            cb.inspect(s, Event(), None)
        with pytest.raises(ValueError):
            cb.save(s, Event(), None, path=output, changes=[CASE])
        info = choices(s)
        assert set(info) == {"boxes", "groups"} and len(info["boxes"]) == 3
        assert info["groups"] == [
            dict(
                name="desk",
                label="Return desk",
                required=True,
                selected=WEST,
                options=[
                    dict(choice=WEST, index=1, rect=[34, 215, 52, 233]),
                    dict(choice=MAIN, index=1, rect=[260, 215, 278, 233]),
                ],
            )
        ]
        assert all(v not in repr(info) for v in ["HW-0018", "Sam Rivera", "Survey tripod"])
        progress = []
        assert save(
            s,
            output,
            [DESK] if change_desk else [],
            [CASE] if change_case else [],
            progress=lambda *pair: progress.append(pair),
        ) == dict(changed=int(change_case) + int(change_desk))
        assert progress[-1] == (4, 4)
        assert s.state() == before and choices(s) == info and not s.doc.is_dirty
    assert src.read_bytes() == original
    actual = output.read_bytes()
    reference = workshop(case=not change_case) if change_desk else sheet(case=False)
    assert pixels(actual) == pixels(reference) != pixels(original)
    assert radio_states(actual) == [not change_desk, change_desk]
    assert appearances(actual, {"desk": MAIN if change_desk else WEST}) == appearances(
        original, {"desk": WEST}
    )
    with closing(Session(output)) as s:
        assert choices(s)["groups"][0]["selected"] == (MAIN if change_desk else WEST)
        restored = tmp_path / "Restored.pdf"
        if change_desk:
            assert save(s, restored, [dict(name="desk", before=MAIN, selected=WEST)]) == dict(
                changed=1
            )
            assert pixels(restored.read_bytes()) == pixels(sheet(case=not change_case))


def route(first="Dock 1", second="AM"):
    result = BytesIO()
    c = Canvas(result, pagesize=(300, 230), invariant=True)
    for number, (gate, slot) in enumerate(
        zip(("Dock 1", "Dock 2", "Depot"), ("AM", "PM", "Dusk"), strict=True)
    ):
        c.drawString(42, 182, "Transport")
        for name, y, label, selected in (("Gate", 120, gate, first), ("Shift", 64, slot, second)):
            c.drawString(66, y + 5, label)
            c.acroForm.radio(
                name=name,
                value=label,
                selected=label == selected,
                x=40,
                y=y,
                size=18,
                fieldFlags="radio noToggleToOff",
            )
        c.showPage()
    c.save()
    with pdf.open(stream=result.getvalue(), filetype="pdf") as doc:
        for i in range(len(doc)):
            key = doc.page_xref(i)
            doc.xref_set_key(key, "Rotate", str(90 * (1 + i)))
            doc.xref_set_key(key, "CropBox", "[10 10 290 220]")
        return doc.tobytes(no_new_id=True)


def test_radio_only_multiple_groups_across_cropped_rotated_pages(tmp_path):
    original = route()
    path, out = tmp_path / "Dispatch.pdf", tmp_path / "Next.pdf"
    path.write_bytes(original)
    with closing(Session(path)) as s:
        result = choices(s)
        assert not result["boxes"]
        first, second = result["groups"]
        assert first["name"] == "Gate" and not first["required"] and second["name"] == "Shift"
        assert [v["index"] for v in first["options"]] == [0, 1, 2]
        assert [v["rect"] for v in first["options"]] == [
            [110, 30, 128, 48],
            [232, 110, 250, 128],
            [82, 232, 100, 250],
        ]
        changes = [
            dict(name="Gate", before="Dock 1", selected="Depot"),
            dict(name="Shift", before="AM", selected="PM"),
        ]
        assert save(s, out, changes) == dict(changed=2)
    data = out.read_bytes()
    assert pixels(data) == pixels(route("Depot", "PM")) != pixels(original)
    assert radio_states(data) == [False, False, False, True, True, False]
    assert appearances(original, {"Gate": "Dock 1", "Shift": "AM"}) == appearances(
        data, {"Gate": "Depot", "Shift": "PM"}
    )


def mutate(operation):
    with pdf.open(stream=sheet(), filetype="pdf") as doc:
        parent = next(
            i for i in range(1, doc.xref_length()) if doc.xref_get_key(i, "T")[1] == "desk"
        )
        first, second = [
            i
            for i in range(1, doc.xref_length())
            if doc.xref_get_key(i, "Parent")[1] == f"{parent} 0 R"
        ]
        operation(doc, parent, first, second)
        return doc.tobytes(no_new_id=True)


def reject(tmp_path, payload):
    path, out = tmp_path / "Input.pdf", tmp_path / "Refused.pdf"
    path.write_bytes(payload)
    with closing(Session(path)) as s:
        before = s.state()
        with pytest.raises(ValueError):
            choices(s)
        with pytest.raises(ValueError):
            save(s, out, [DESK], [CASE])
        assert before == s.state() and not s.doc.is_dirty
    assert not out.exists() and path.read_bytes() == payload


@pytest.mark.parametrize(
    "owner,key,value",
    [
        ("group", "Ff", str(49154 | pdf.PDF_BTN_FIELD_IS_RADIOS_IN_UNISON)),
        ("group", "Ff", "49155"),
        ("group", "Ff", "2"),
        ("group", "Ff", "65536"),
        ("group", "Opt", "[(A)(B)]"),
        ("group", "V", "/Missing"),
        ("group", "V", "(West landing)"),
        ("group", "DV", "/Other"),
        ("group", "V", "/Off"),
        ("group", "V", "/Main#20workshop"),
        ("group", "T", "(borrower)"),
        ("group", "T", "(BORROWER)"),
        ("group", "T", pdf.get_pdf_str("ＢＯＲＲＯＷＥＲ")),
        ("group", "T", "(nested.name)"),
        ("group", "T", pdf.get_pdf_str("Depot\ufe0f")),
        ("group", "T", pdf.get_pdf_str("Depot\U000e0100")),
        ("group", "T", pdf.get_pdf_str("De\u034fpot")),
        ("group", "T", pdf.get_pdf_str("Depot\u3164")),
        ("group", "T", pdf.get_pdf_str("Depot\u180b")),
        ("group", "AA", "<<>>"),
        ("group", "FT", "/Sig"),
        ("first", "Parent", "null"),
        ("first", "P", "1 0 R"),
        ("first", "F", "34"),
        ("first", "AS", "/Off"),
        ("first", "AS", "(West landing)"),
        ("second", "AS", "/Main#20workshop"),
        ("second", "Ff", "1"),
        ("second", "T", "(Another)"),
        ("second", "Subtype", "(/Widget)"),
        ("second", "V", "/Off"),
        ("second", "DV", "/Off"),
        ("second", "Kids", "[]"),
        ("second", "OC", "<<>>"),
        ("second", "A", "<<>>"),
        ("second", "AP/N/Off", "null"),
        ("second", "AP/R", "<<>>"),
        ("second", "Rect", "[34 297 52 315]"),
        ("root", "Perms", "<<>>"),
        ("root", "OpenAction", "<<>>"),
    ],
)
def test_bad_radio_structure_refuses_entire_export(tmp_path, owner, key, value):
    def damage(doc, parent, first, second):
        target = {"group": parent, "first": first, "second": second, "root": doc.pdf_catalog()}[
            owner
        ]
        doc.xref_set_key(target, key, value)

    reject(tmp_path, mutate(damage))


@pytest.mark.parametrize(
    "option",
    ["West#20landing", "WEST#20LANDING", "Off", "off", "Main#20#20workshop", "East#23wing"],
)
def test_ambiguous_options_fail_closed(tmp_path, option):
    def damage(doc, parent, first, second):
        doc.update_object(second, doc.xref_object(second).replace("/Main#20workshop", "/" + option))

    reject(tmp_path, mutate(damage))


@pytest.mark.parametrize(
    "problem",
    ["unlisted", "duplicate", "page", "alias", "parent-alias", "cycle", "orphan", "no-selection"],
)
def test_repeat_alias_or_dangling_owner(tmp_path, problem):
    def alter(doc, parent, first, second):
        p = doc.page_xref(1)
        if problem == "unlisted":
            doc.xref_set_key(parent, "Kids", f"[{first} 0 R]")
        elif problem == "duplicate":
            doc.xref_set_key(parent, "Kids", f"[{first} 0 R {first} 0 R]")
        elif problem == "page":
            old = doc.xref_get_key(p, "Annots")[1]
            doc.xref_set_key(p, "Annots", old.replace(f"{second} 0 R", f"{first} 0 R"))
        elif problem in ("alias", "parent-alias"):
            target = parent if problem == "parent-alias" else first
            doc.xref_set_key(doc.pdf_catalog(), "Other", f"{target} 0 R")
        elif problem == "cycle":
            doc.xref_set_key(first, "Parent", f"{first} 0 R")
        elif problem == "orphan":
            doc.xref_set_key(second, "Parent", f"{doc.page_xref(0)} 0 R")
        else:
            doc.xref_set_key(parent, "V", "/Off")
            doc.xref_set_key(first, "AS", "/Off")

    reject(tmp_path, mutate(alter))


@pytest.mark.parametrize(
    "proposed",
    [
        [],
        [DESK, DESK],
        [dict(DESK, selected=WEST)],
        [dict(DESK, before="Other")],
        [dict(DESK, name="record")],
        [dict(DESK, selected="Off")],
        [dict(DESK, selected="Main#20workshop")],
        [dict(DESK, selected=True)],
        [dict(DESK, selected="/Main workshop")],
        [dict(DESK, index=0)],
    ],
)
def test_selection_requests_are_exact_and_detached(tmp_path, proposed):
    path, out = tmp_path / "Equipment.pdf", tmp_path / "Bad.pdf"
    path.write_bytes(sheet())
    with closing(Session(path)) as s:
        with pytest.raises(ValueError):
            save(s, out, proposed)
        with pytest.raises(ValueError):
            cb.inspect(s, Event(), None, include_choices=1)
    assert not out.exists()


def test_optional_label_and_indirect_single_owner_annots(tmp_path):
    def alter(doc, parent, first, second):
        doc.xref_set_key(parent, "TU", "(" + "x" * 129 + ")")
        page = doc.page_xref(1)
        ref = doc.get_new_xref()
        doc.update_object(ref, doc.xref_get_key(page, "Annots")[1])
        doc.xref_set_key(page, "Annots", f"{ref} 0 R")
        doc.xref_set_key(parent, "DV", "/West#20landing")

    path, out = tmp_path / "Form.pdf", tmp_path / "Next.pdf"
    path.write_bytes(mutate(alter))
    with closing(Session(path)) as s:
        assert choices(s)["groups"][0]["label"] == ""
        assert save(s, out, [DESK]) == dict(changed=1)
    with closing(PdfReader(out, strict=True)) as reader:
        groups = [
            f.get_object()
            for f in reader.trailer["/Root"]["/AcroForm"]["/Fields"]
            if "/Kids" in f.get_object()
        ]
        assert groups[0]["/DV"] == "/West landing" and groups[0]["/V"] == "/Main workshop"


def test_mid_export_cancellation_and_wrong_parent_state(tmp_path, monkeypatch):
    src, out = tmp_path / "Original.pdf", tmp_path / "Copy.pdf"
    original = sheet()
    src.write_bytes(original)
    stop = Event()
    with closing(Session(src)) as s:
        with pytest.raises(InterruptedError):
            save(
                s,
                out,
                [DESK],
                [CASE],
                cancel=stop,
                progress=lambda done, total: stop.set() if done == total else None,
            )
        assert not out.exists()
        old = cb._write

        def fault(doc, target, cancel):
            ref = next(
                n for n in range(1, doc.xref_length()) if doc.xref_get_key(n, "T")[1] == "desk"
            )
            doc.xref_set_key(ref, "V", "/West#20landing")
            old(doc, target, cancel)

        monkeypatch.setattr(cb, "_write", fault)
        with pytest.raises(ValueError, match="verification"):
            save(s, out, [DESK], [CASE])
    assert (
        src.read_bytes() == original and not out.exists() and not list(tmp_path.glob(".pdf-work-*"))
    )


def test_flat_compatibility_shape(tmp_path):
    src, out = tmp_path / "Input.pdf", tmp_path / "Copy.pdf"
    original = sheet(flat=True)
    src.write_bytes(original)
    with closing(Session(src)) as s:
        assert choices(s) == dict(cb.inspect(s, Event(), None), groups=[])
        assert save(s, out, [], [CASE]) == dict(changed=1)
    assert pixels(out.read_bytes()) == pixels(sheet(flat=True, case=False))


@pytest.mark.parametrize("stale", ["old", "new"])
def test_each_switch_must_change_both_visible_states(tmp_path, stale):
    def fault(doc, parent, first, second):
        ref, choice = (first, "West landing") if stale == "old" else (second, "Main workshop")
        with closing(PdfReader(BytesIO(sheet()), strict=True)) as reader:
            artwork = reader.get_object(ref)["/AP"]["/N"]
            active = artwork.get("/" + choice).idnum
            off = artwork.get("/Off").idnum
        # The reference fixture shares artwork across both children.
        # Give only the stale child a visually identical on stream.
        new = doc.get_new_xref()
        doc.update_object(new, doc.xref_object(active))
        doc.update_stream(new, doc.xref_stream(off) + b"\n")
        doc.update_object(ref, doc.xref_object(ref).replace(f"{active} 0 R", f"{new} 0 R"))

    original = mutate(fault)
    path, out = tmp_path / "Equipment.pdf", tmp_path / "Unchanged.pdf"
    path.write_bytes(original)
    with closing(Session(path)) as s:
        assert len(choices(s)["groups"]) == 1
        with pytest.raises(ValueError, match="verification"):
            save(s, out, [DESK])
    assert not out.exists() and path.read_bytes() == original


def test_whitespace_ambiguity_in_two_names_refuses_publication(tmp_path):
    def damage(doc, parent, first, second):
        doc.xref_set_key(parent, "T", "(North pier)")
        other = next(
            i for i in range(1, doc.xref_length()) if doc.xref_get_key(i, "T")[1] == "borrower"
        )
        doc.xref_set_key(other, "T", "(North  pier)")

    reject(tmp_path, mutate(damage))
