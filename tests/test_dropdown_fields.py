"""Independent form state and appearance checks on generated unsigned dropdowns."""

from contextlib import closing
from io import BytesIO
from threading import Event
from unittest.mock import patch

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from pypdf.generic import TextStringObject
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.acroform import AcroForm
from reportlab.pdfgen.canvas import Canvas

from benchmarks.equipment import sheet
from core import checkboxes as cb
from core.engine import Session
from tests.test_checkboxes import pixels
from tests.test_radio_choices import CASE, DESK, workshop

OPTIONS = ["West pier", "Sector 5", "Dock A"]
PORT = dict(name="port", before="West pier", selected="Dock A")


def shipping(selected="West pier", angle=0, fault=None, *, indexed=True):
    buf = BytesIO()
    c = Canvas(buf, pagesize=(420, 280), invariant=True)
    c.drawString(26, 237, "Shipping manifest")
    c.drawString(26, 185, "Destination")
    c.acroForm.choice(
        x=26,
        y=125,
        width=235,
        height=36,
        fontSize=12,
        name="port",
        tooltip="Harbour",
        options=OPTIONS,
        value=selected,
        fieldFlags="combo required",
        fillColor=HexColor("#FEF8F0"),
        borderColor=HexColor("#186045"),
        textColor=HexColor("#183045"),
        borderWidth=1,
    )
    c.showPage()
    c.save()
    with pdf.open(stream=buf.getvalue(), filetype="pdf") as doc:
        page = doc.page_xref(0)
        doc.xref_set_key(page, "Rotate", str(angle))
        doc.xref_set_key(page, "CropBox", "[10 20 410 270]")
        ref = next(n for n in range(1, doc.xref_length()) if doc.xref_get_key(n, "FT")[1] == "/Ch")
        if not indexed:
            m = pdf.mupdf
            m.pdf_dict_dels(m.pdf_load_object(pdf._as_pdf_document(doc), ref), "I")
        if fault:
            fault(doc, ref, int(doc.xref_get_key(ref, "AP/N")[1].split()[0]))
        return doc.tobytes(no_new_id=True)


def inspect(session):
    return cb.inspect(session, Event(), None, include_choices=True, include_dropdowns=True)


def save(session, path, *dropdowns, cancel=None, boxes=None, groups=None):
    return cb.save(
        session,
        cancel or Event(),
        None,
        path=path,
        changes=boxes or [],
        selections=groups or [],
        dropdowns=list(dropdowns),
    )


def field(data, selected, indexed):
    with closing(PdfReader(BytesIO(data), strict=True)) as reader:
        (ref,) = reader.trailer["/Root"]["/AcroForm"]["/Fields"]
        obj = ref.get_object()
        assert obj["/Opt"] == OPTIONS and obj["/DV"] == OPTIONS[0]
        assert obj["/Ff"] == 131074
        assert isinstance(obj["/V"], TextStringObject) and obj["/V"] == selected
        if indexed:
            assert obj["/I"] == [OPTIONS.index(selected)]
        else:
            assert "/I" not in obj
        normal = obj["/AP"].raw_get("/N")
        stream = normal.get_object().get_data()
        literal = b"(" + selected.encode("ascii") + b") Tj"
        assert stream.count(literal) == 1
    api = pdfium.raw
    with closing(pdfium.PdfDocument(data)) as doc:
        doc.init_forms()
        with closing(doc[0]) as page:
            assert api.FPDFPage_GetAnnotCount(page) == 1
            annot = api.FPDFPage_GetAnnot(page, 0)
            try:
                assert (
                    api.FPDFAnnot_GetFormFieldType(doc.formenv, annot)
                    == api.FPDF_FORMFIELD_COMBOBOX
                )
                assert api.FPDFAnnot_GetOptionCount(doc.formenv, annot) == len(OPTIONS)
                for i, option in enumerate(OPTIONS):
                    assert bool(api.FPDFAnnot_IsOptionSelected(doc.formenv, annot, i)) == (
                        option == selected
                    )
            finally:
                api.FPDFPage_CloseAnnot(annot)
    return normal.idnum, stream.replace(literal, b"")


@pytest.mark.parametrize("indexed", [True, False])
@pytest.mark.parametrize(
    "angle,rect",
    [
        (0, [16, 109, 251, 145]),
        (90, [105, 16, 141, 251]),
        (180, [149, 105, 384, 141]),
        (270, [109, 149, 145, 384]),
    ],
)
def test_dropdown_only_crop_turn_and_roundtrip(tmp_path, angle, rect, indexed):
    src, out, reverse = (tmp_path / name for name in ("Port.pdf", "Changed.pdf", "Restored.pdf"))
    original = shipping(angle=angle, indexed=indexed)
    reference = shipping("Dock A", angle, indexed=indexed)
    src.write_bytes(original)
    with closing(Session(src)) as session:
        state = session.state()
        info = inspect(session)
        assert info == dict(
            boxes=[],
            groups=[],
            dropdowns=[
                dict(
                    index=0,
                    name="port",
                    label="Harbour",
                    selected="West pier",
                    options=OPTIONS,
                    required=True,
                    rect=rect,
                )
            ],
        )
        assert save(session, out, PORT) == {"changed": 1}
        assert session.state() == state and inspect(session) == info
        assert not session.past and not session.future and not session.doc.is_dirty
    actual = out.read_bytes()
    assert src.read_bytes() == original
    assert field(actual, "Dock A", indexed) == field(original, "West pier", indexed)
    assert pixels(actual) == pixels(reference) != pixels(original)
    with closing(Session(out)) as session:
        assert inspect(session)["dropdowns"][0]["selected"] == "Dock A"
        save(session, reverse, dict(name="port", before="Dock A", selected="West pier"))
    assert pixels(reverse.read_bytes()) == pixels(original)
    assert field(reverse.read_bytes(), "West pier", indexed) == field(
        original, "West pier", indexed
    )
    assert out.read_bytes() == actual


def test_mixed_choices_preserve_other_fields_and_legacy_review(tmp_path):
    src, out = tmp_path / "Loan.pdf", tmp_path / "Completed.pdf"
    original = sheet()
    src.write_bytes(original)
    with closing(Session(src)) as session:
        legacy = cb.inspect(session, Event(), None, include_choices=True)
        assert "dropdowns" not in legacy and "Survey tripod" not in repr(legacy)
        review = inspect(session)
        assert review["dropdowns"] == [
            dict(
                index=0,
                name="equipment",
                label="Equipment type",
                selected="Survey tripod",
                options=["Survey tripod", "Range pole", "Field case"],
                required=False,
                rect=[34, 296, 506, 330],
            )
        ]
        assert "Sam Rivera" not in repr(review) and "HW-0018" not in repr(review)
        change = dict(name="equipment", before="Survey tripod", selected="Range pole")
        assert save(session, out, change, boxes=[CASE], groups=[DESK]) == {"changed": 3}
    # An independently authored reference with all three choices set up front.
    original_choice = AcroForm.choice

    def choice(self, *args, **kwargs):
        kwargs["value"] = "Range pole"
        return original_choice(self, *args, **kwargs)

    with patch.object(AcroForm, "choice", choice):
        reference = workshop(case=False)
    assert pixels(out.read_bytes()) == pixels(reference) != pixels(original)
    assert src.read_bytes() == original


def _fault(case):
    def edit(doc, ref, normal):
        if case == "shared appearance":
            doc.xref_set_key(doc.pdf_catalog(), "Other", f"{normal} 0 R")
        elif case == "remapped font":
            enc = int(doc.xref_get_key(normal, "Resources/Font/Helv/Encoding")[1].split()[0])
            # A is used only in an unselected item.
            doc.xref_set_key(enc, "Differences", "[65 /B]")
        elif case in ("stale appearance", "extra text", "clipped", "missing clip"):
            before, after = {
                "stale appearance": (b"West pier", b"Sector 5"),
                "extra text": (b"(West pier) Tj", b"(West pier) Tj (Extra) Tj"),
                "clipped": (b"2 2 231 32 re", b"2 2 15 32 re"),
                "missing clip": (b"W\nn\n", b"n\n"),
            }[case]
            stream = doc.xref_stream(normal)
            assert stream.count(before) == 1
            doc.update_stream(normal, stream.replace(before, after))
        elif case == "calculation order":
            form = int(doc.xref_get_key(doc.pdf_catalog(), "AcroForm")[1].split()[0])
            doc.xref_set_key(form, "CO", "[]")
        else:
            doc.xref_set_key(ref, *case)

    return edit


@pytest.mark.parametrize(
    "case",
    [
        ("I", "[2]"),
        ("I", "[0 1]"),
        ("V", "(Missing)"),
        ("DV", "(Missing)"),
        ("Opt", "[(West pier)]"),
        ("Opt", "[(West pier)(WEST PIER)(Dock A)]"),
        ("Opt", "[(West pier)(Dock A)(Cafe\\351)]"),
        ("Opt", "[[(West pier)(West)] [(Dock A)(Dock)]]"),
        ("Opt", "[(West pier)(Dock A)(" + "W" * 45 + ")]"),
        ("Opt", "[(West pier)" + "".join(f"(Port {i})" for i in range(128)) + "]"),
        ("Opt", "[(West pier)(Dock A)(Port  B)]"),
        ("F", "2"),
        ("Ff", "393216"),
        ("Ff", "131073"),
        ("Ff", "2228224"),
        ("Ff", "0"),
        ("DA", "(/Helv 20 Tf 0 g)"),
        ("AA", "<<>>"),
        ("Q", "1"),
        "shared appearance",
        "remapped font",
        "stale appearance",
        "extra text",
        "clipped",
        "missing clip",
        "calculation order",
    ],
)
def test_decline_unsafe_dropdown_without_publishing(tmp_path, case):
    path, out = tmp_path / "Original.pdf", tmp_path / "Copy.pdf"
    initial = shipping(fault=_fault(case))
    path.write_bytes(initial)
    with closing(Session(path)) as session:
        with pytest.raises(ValueError):
            inspect(session)
        with pytest.raises(ValueError):
            save(session, out, PORT)
    assert not out.exists() and path.read_bytes() == initial


@pytest.mark.parametrize(
    "items",
    [
        [dict(PORT, before="Sector 5")],
        [dict(PORT, selected="Missing")],
        [dict(PORT, selected="West pier")],
        [dict(PORT, selected=1)],
        [PORT, PORT],
    ],
)
def test_revalidate_request_against_locked_original(tmp_path, items):
    src, out = tmp_path / "Original.pdf", tmp_path / "Copy.pdf"
    initial = shipping()
    src.write_bytes(initial)
    with closing(Session(src)) as session, pytest.raises(ValueError):
        save(session, out, *items)
    assert not out.exists() and src.read_bytes() == initial


@pytest.mark.parametrize("fault", ["value", "index", "drawing", "cancel"])
def test_bad_or_interrupted_stage_has_no_copy(tmp_path, monkeypatch, fault):
    src, out = tmp_path / "Original.pdf", tmp_path / "Copy.pdf"
    initial = shipping()
    src.write_bytes(initial)
    write = cb._write

    def damage(doc, target, cancel):
        page = doc[0]
        (widget,) = page.widgets()
        if fault == "value":
            doc.xref_set_key(widget.xref, "V", "(Sector 5)")
        if fault == "index":
            doc.xref_set_key(widget.xref, "I", "[0]")
        if fault == "drawing":
            ref = int(doc.xref_get_key(widget.xref, "AP/N")[1].split()[0])
            doc.update_stream(
                ref, doc.xref_stream(ref).replace(b"Dock A", b"Dock B"), compress=False
            )
        write(doc, target, cancel)
        if fault == "cancel":
            cancel.set()

    monkeypatch.setattr(cb, "_write", damage)
    with closing(Session(src)) as session:
        with pytest.raises(InterruptedError if fault == "cancel" else ValueError):
            save(session, out, PORT)
    assert src.read_bytes() == initial and not out.exists()
    assert not list(tmp_path.rglob("*.dpapi")) and not list(tmp_path.glob(".pdf-work-*"))
