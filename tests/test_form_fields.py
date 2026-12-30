"""Read-only form metadata. Generated PDFs, no application windows or field values."""

import json
from contextlib import closing
from threading import Event
from types import SimpleNamespace

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from core import form_fields as forms
from core.engine import Session


def add(doc, body):
    ref = doc.get_new_xref()
    doc.update_object(ref, f"<<{body}>>")
    return ref


def sheet(tmp_path, controls, *, angle=0, unit=1, extra="", repeat=False, form="", pages=1):
    path = tmp_path / "Study.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=260)
        key = page.xref
        for _ in range(pages - 1):
            doc.new_page()
        doc.xref_set_key(key, "CropBox", "[20 30 360 230]")
        doc.xref_set_key(key, "UserUnit", str(unit))
        doc.xref_set_key(key, "Rotate", str(angle))
        refs = [
            add(doc, f"/Type/Annot/Subtype/Widget/Rect[{rect}] {control} {extra}")
            for rect, control in controls
        ]
        links = " ".join(f"{r} 0 R" for r in refs)
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"<< /Fields[{links}] {form} >>")
        if repeat:
            links += f" {refs[0]} 0 R"
        doc.xref_set_key(key, "Annots", f"[{links}]")
        doc.save(path)
    return path


RECT = "60 150 150 180"
PERSON = (RECT, "/FT/Tx/T(Visitor)/TU(Your name)/V(Private)")


@pytest.mark.parametrize(
    "flags, warning", [("", True), ("/F 0", True), ("/F 4", False), ("/F 2", False)]
)
def test_print_flag_warning_only_for_listed_fields(tmp_path, flags, warning):
    result = inspect(sheet(tmp_path, [PERSON], extra=flags))
    assert result["warnings"] == ([forms._SCREEN_ONLY] if warning else [])
    assert "Private" not in repr(result)


def inspect(path, progress=None):
    before = path.read_bytes()
    with closing(Session(path)) as session:
        state = session.state()
        doc = session.doc

        def snapshot():
            return doc.is_dirty, [doc.xref_object(x) for x in range(1, doc.xref_length())]

        prior = snapshot()
        result = forms.read(session, Event(), progress)
        assert session.state() == state and snapshot() == prior
        assert not session.past and not session.future
    assert path.read_bytes() == before
    return json.loads(json.dumps(result))


@pytest.mark.parametrize(
    "angle,expected,stationary",
    [
        (0, (40, 50, 130, 80), (40, 50, 130, 80)),
        (90, (120, 40, 150, 130), (150, 40, 200, 70)),
        (180, (210, 120, 300, 150), (300, 150, 340, 180)),
        (270, (50, 210, 80, 300), (50, 300, 140, 330)),
    ],
)
@pytest.mark.parametrize("unit", [0.5, 1, 2])
def test_cropped_scaled_rotation_and_fixed_control(tmp_path, angle, expected, stationary, unit):
    path = sheet(tmp_path, [PERSON, (RECT, "/FT/Tx/T(Fixed)/F 16")], angle=angle, unit=unit)
    result = inspect(path)
    assert result["warnings"] == [forms._SCREEN_ONLY]
    first, fixed = result["fields"]
    assert first == dict(
        index=0,
        name="Visitor",
        label="Your name",
        kind="Text box",
        read_only=False,
        required=False,
        rect=[n * unit for n in expected],
    )
    assert fixed["rect"] == [n * unit for n in stationary]


def test_real_combined_widget_fields_have_names_and_no_values(tmp_path):
    path = tmp_path / "Registration.pdf"
    canvas = Canvas(str(path), pagesize=(360, 240), invariant=True)
    canvas.drawString(15, 210, "Registration")
    canvas.acroForm.textfield(
        name="Visitor", tooltip="Visitor name", value="Private", x=15, y=160, width=130, height=21
    )
    canvas.acroForm.checkbox(
        name="Paid", checked=True, x=220, y=160, size=18, fieldFlags="required"
    )
    canvas.showPage()
    canvas.save()
    result = inspect(path)
    a, b = result["fields"]
    with closing(PdfReader(path, strict=True)) as reader:
        assert list(reader.get_fields()) == [a["name"], b["name"]] == ["Visitor", "Paid"]
    assert a["rect"] == [15, 59, 145, 80] and a["label"] == "Visitor name"
    assert b["kind"] == "Checkbox" and b["required"] and b["rect"] == [220, 62, 238, 80]
    assert "Private" not in str(result)


def test_radio_group_inherits_names_and_flags_across_pages(tmp_path):
    path = tmp_path / "Group.pdf"
    with pdf.open() as doc:
        root = add(doc, "/T(Trip)")
        group = add(doc, f"/T(Meal)/TU(Choose a meal)/FT/Btn/Ff 32771/Parent {root} 0 R")
        kids = []
        for _ in range(2):
            page = doc.new_page()
            child = add(doc, f"/Subtype/Widget/Parent {group} 0 R/P {page.xref} 0 R/Rect[{RECT}]")
            kids.append(f"{child} 0 R")
            doc.xref_set_key(page.xref, "Annots", f"[{kids[-1]}]")
        doc.xref_set_key(group, "Kids", f"[{' '.join(kids)}]")
        doc.xref_set_key(root, "Kids", f"[{group} 0 R]")
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"<</Fields[{root} 0 R]>>")
        doc.save(path)
    rows = inspect(path)["fields"]
    assert [r["index"] for r in rows] == [0, 1]
    assert all(r["name"] == "Trip.Meal" and r["label"] == "Choose a meal" for r in rows)
    assert all(r["kind"] == "Radio button" and r["required"] and r["read_only"] for r in rows)


def test_no_values_hidden_or_conditional_widgets(tmp_path, monkeypatch):
    controls = [
        (RECT, "/FT/Tx/T(PIN)/Ff 8192/TU(Private password)"),
        (RECT, "/FT/Sig/T(Approval)/TU(Private signature)"),
        (RECT, "/FT/Ch/T(Pick)/Ff 131072"),
        (RECT, "/FT/Ch/T(List)"),
        (RECT, "/FT/Btn/T(Go)/Ff 65536"),
        (RECT, "/FT/Unknown/T(Misc)/TU(Private label)"),
        (RECT, "/FT/Tx/T(Name)/TU(" + ("X" * 129) + ")"),
        (RECT, "/FT/Tx/T(Private layer)/OC<</Type/OCG>>"),
        ("0 0 5 10", "/FT/Tx/T(Private off-page)"),
        *((RECT, f"/FT/Tx/T(Private flag)/F {f}") for f in (1, 2, 32, 8, 256)),
    ]
    path = sheet(tmp_path, controls, extra="/V(Private)/DV(Private)/Contents(Private)/TM(Private)")
    original = forms._get

    def metadata_only(node, key):
        assert key not in ("V", "DV", "Contents", "TM", "A", "AA", "JS", "AP")
        return original(node, key)

    monkeypatch.setattr(forms, "_get", metadata_only)
    monkeypatch.setattr(pdf.Document, "load_page", lambda *_: pytest.fail("Loaded a Page"))
    result = inspect(path)
    assert "Private" not in str(result) and "X" * 129 not in str(result)
    assert [item["kind"] for item in result["fields"]] == [
        "Password",
        "Signature",
        "Dropdown",
        "List box",
        "Push button",
        "Unknown",
        "Text box",
    ]
    assert all(item["label"] == "" for item in result["fields"])
    assert any("not been verified" in w and "empty" in w for w in result["warnings"])


@pytest.mark.parametrize("issue", ["repeat", "XFA", "flags", "bounds", "parent", "rotation"])
def test_malformed_form_or_dynamic_form_fails_visibly(tmp_path, issue):
    extra = {"flags": "/Ff (bad)", "parent": "/P 1 0 R"}.get(issue, "")
    box = "42 30" if issue == "bounds" else RECT
    path = sheet(
        tmp_path,
        [(box, "/FT/Tx/T(A)")],
        angle=45 if issue == "rotation" else 0,
        extra=extra,
        repeat=issue == "repeat",
        form="/XFA []" if issue == "XFA" else "",
    )
    with closing(Session(path)) as s, pytest.raises(ValueError):
        forms.read(s, Event(), None)


def test_parent_cycle_is_never_followed_indefinitely(tmp_path):
    path = tmp_path / "Loop.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        group = add(doc, "/T(Loop)")
        widget = add(
            doc, f"/Subtype/Widget/FT/Tx/Parent {group} 0 R/Kids [{group} 0 R]/Rect[{RECT}]"
        )
        doc.xref_set_key(group, "Kids", f"[{widget} 0 R]")
        doc.xref_set_key(group, "Parent", f"{widget} 0 R")
        doc.xref_set_key(page.xref, "Annots", f"[{widget} 0 R]")
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "<</Fields []>>")
        doc.save(path)
    with closing(Session(path)) as s, pytest.raises(ValueError, match="widget"):
        forms.read(s, Event(), None)


@pytest.mark.parametrize("issue", ["shared", "missing", "invalid"])
def test_bad_second_page_does_not_return_partial_results(tmp_path, issue):
    path = sheet(tmp_path, [PERSON], pages=2)
    broken = path.with_name("Broken.pdf")
    with pdf.open(path) as doc:
        first = doc.xref_get_key(doc.page_xref(0), "Annots")[1]
        entries = {"shared": first, "missing": "[9999 0 R]", "invalid": "[<</Rect[]>>]"}
        doc.xref_set_key(doc.page_xref(1), "Annots", entries[issue])
        doc.save(broken)
    with closing(Session(broken)) as session:
        with pytest.raises(ValueError, match="widget"):
            forms.read(session, Event(), None)
        assert not session.past and not session.doc.is_dirty


@pytest.mark.parametrize("name", ["<410042>", "<feff00>", "(A\\nB)", "<feff004100000042>"])
def test_damaged_name_is_not_silently_shortened(tmp_path, name):
    path = sheet(tmp_path, [(RECT, f"/FT/Tx/T{name}")])
    with closing(Session(path)) as s, pytest.raises(ValueError, match="name"):
        forms.read(s, Event(), None)


def test_unicode_name_and_suppressed_label(tmp_path):
    name = "Visiteur 東京"
    path = sheet(tmp_path, [(RECT, f"/FT/Tx/T{pdf.get_pdf_str(name)}/TU<410042>")])
    result = inspect(path)
    assert result["fields"][0]["name"] == name
    assert result["fields"][0]["label"] == ""
    assert any("withheld" in w for w in result["warnings"])


def test_document_without_forms_has_no_results(tmp_path):
    path = tmp_path / "Ordinary.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.save(path)
    signals = []
    assert inspect(path, lambda *pair: signals.append(pair)) == dict(fields=[], warnings=[])
    assert signals == [(1, 1)]


def test_cancel_between_controls_leaves_session_usable(tmp_path, monkeypatch):
    stop = Event()
    path = sheet(tmp_path, [PERSON, (RECT, "/FT/Btn/T(Paid)")])
    original = forms._describe

    def first(*args):
        result = original(*args)
        stop.set()
        return result

    with closing(Session(path)) as s:
        with monkeypatch.context() as patch:
            patch.setattr(forms, "_describe", first)
            with pytest.raises(InterruptedError):
                forms.read(s, stop, None)
        assert len(forms.read(s, Event(), None)["fields"]) == 2
        assert not s.doc.is_dirty and not s.past


@pytest.mark.parametrize("constant", ["MAX_FIELDS", "MAX_NAME", "MAX_CHARS"])
def test_refuse_a_partial_or_oversize_inventory(tmp_path, monkeypatch, constant):
    path = sheet(tmp_path, [PERSON, (RECT, "/FT/Btn/T(Paid)")])
    monkeypatch.setattr(forms, constant, 1)
    with closing(Session(path)) as s, pytest.raises(ValueError):
        forms.read(s, Event(), None)


def test_permissions_and_final_progress_cancellation(tmp_path):
    denied = SimpleNamespace(unchanged=lambda: None, doc=SimpleNamespace(permissions=0))
    with pytest.raises(ValueError, match="copy"):
        forms.read(denied, Event(), None)
    path = sheet(tmp_path, [PERSON], pages=3)
    stop, signals = Event(), []

    def cancel(done, total):
        signals.append((done, total))
        if done == total:
            stop.set()

    with closing(Session(path)) as s:
        before = s.state()
        with pytest.raises(InterruptedError):
            forms.read(s, stop, cancel)
        assert signals[-1] == (3, 3)
        with pytest.raises(InterruptedError):
            forms.read(s, stop, None)
        assert len(forms.read(s, Event(), None)["fields"]) == 1
        assert s.state() == before and not s.doc.is_dirty
