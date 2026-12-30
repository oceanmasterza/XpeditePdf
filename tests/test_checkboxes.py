"""Generated checkbox-only copies, independent streams, field values and rendered pages."""

from contextlib import closing
from hashlib import sha256
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from pypdf.generic import NameObject
from reportlab.pdfgen.canvas import Canvas

from benchmarks.equipment import sheet
from core import checkboxes as cb
from core.engine import Session


def pixels(data):
    with closing(pdfium.PdfDocument(data)) as doc:
        doc.init_forms()
        pages = []
        for i in range(len(doc)):
            with (
                closing(doc[i]) as page,
                closing(page.render(scale=2, may_draw_forms=True)) as bitmap,
            ):
                pages.append(sha256(bitmap.to_pil().tobytes()).digest())
        return pages


def field_states(data):
    with closing(PdfReader(BytesIO(data), strict=True)) as reader:
        values, appearances = {}, {}
        for ref in reader.trailer["/Root"]["/AcroForm"]["/Fields"]:
            item = ref.get_object()
            name = str(item["/T"])
            values[name] = item["/V"]
            if item["/FT"] == "/Btn":
                assert isinstance(item["/V"], NameObject) and isinstance(item["/AS"], NameObject)
                assert item["/V"] == item["/AS"]
                for role, states in item["/AP"].items():
                    for key, appearance in states.items():
                        appearances[name, role, key] = (
                            appearance.idnum,
                            appearance.get_object().get_data(),
                        )
        return values, appearances


def toggle(name="case_included", before=True):
    return dict(name=name, before=before, checked=not before)


def write(session, target, changes=None, cancel=None, progress=None):
    return cb.save(
        session,
        cancel or Event(),
        progress,
        path=target,
        changes=[toggle()] if changes is None else changes,
    )


@pytest.mark.parametrize(
    "case,plate,returned", [(False, True, True), (True, True, False), (True, False, True)]
)
def test_two_page_copy_matches_independently_drawn_reference(tmp_path, case, plate, returned):
    original = sheet(flat=True)
    reference = sheet(flat=True, case=case, plate=plate, returned=returned)
    path, target = tmp_path / "Equipment.pdf", tmp_path / "Review.PDF"
    path.write_bytes(original)
    with closing(Session(path)) as session:
        before = session.state(), session.reason, session.doc.is_dirty
        fields = cb.inspect(session, Event(), None)["boxes"]
        assert fields == [
            dict(
                index=0,
                name="case_included",
                label="Carry case included",
                rect=[34, 399, 52, 417],
                checked=True,
                required=False,
            ),
            dict(
                index=0,
                name="plate_included",
                label="Spare base plate included",
                rect=[34, 430, 52, 448],
                checked=False,
                required=False,
            ),
            dict(
                index=1,
                name="returned",
                label="Equipment returned to stores",
                rect=[34, 317, 52, 335],
                checked=False,
                required=False,
            ),
        ]
        changes = [
            toggle(box["name"], box["checked"])
            for box, wanted in zip(fields, (case, plate, returned), strict=True)
            if box["checked"] != wanted
        ]
        notices = []
        assert write(session, target, changes, progress=lambda *pair: notices.append(pair)) == {
            "changed": len(changes)
        }
        assert notices[-1][0] == notices[-1][1]
        assert (session.state(), session.reason, session.doc.is_dirty) == before
        assert cb.inspect(session, Event(), None)["boxes"] == fields
        with pytest.raises(ValueError):
            session.edit("rotate", 0, Event(), None, degrees=90)
        with pytest.raises(ValueError):
            session.save(tmp_path / "Ordinary.pdf", Event())
        assert not (tmp_path / "Ordinary.pdf").exists()
        assert not session.past and not session.future
    assert path.read_bytes() == original
    actual = target.read_bytes()
    assert pixels(actual) == pixels(reference) != pixels(original)
    values, drawings = field_states(actual)
    assert values == dict(
        borrower="Sam Rivera",
        record="HW-0018",
        equipment="Survey tripod",
        case_included="/Yes" if case else "/Off",
        plate_included="/Yes" if plate else "/Off",
        returned="/Yes" if returned else "/Off",
    )
    assert drawings == field_states(original)[1]
    with closing(Session(target)) as reopened:
        assert [v["checked"] for v in cb.inspect(reopened, Event(), None)["boxes"]] == [
            case,
            plate,
            returned,
        ]


def alternate(checked=False, angle=0, *, fault=None):
    """A distinct size, custom state and required control, no equipment sample metadata."""
    data = BytesIO()
    canvas = Canvas(data, pagesize=(210, 270), invariant=True)
    canvas.drawString(60, 158, "Special handling")
    canvas.acroForm.checkbox(
        name="priority",
        tooltip="Handle separately",
        checked=checked,
        x=35,
        y=155,
        size=16,
        fieldFlags="required",
    )
    canvas.showPage()
    canvas.save()
    with pdf.open(stream=data.getvalue(), filetype="pdf") as doc:
        page = doc.page_xref(0)
        doc.xref_set_key(page, "CropBox", "[10 20 200 260]")
        doc.xref_set_key(page, "Rotate", str(angle))
        ref = next(i for i in range(1, doc.xref_length()) if doc.xref_get_key(i, "FT")[1] == "/Btn")
        doc.update_object(ref, doc.xref_object(ref).replace("/Yes", "/Approved"))
        doc.xref_set_key(ref, "DV", "/Off")
        if fault:
            fault(doc, ref, page)
        return doc.tobytes(no_new_id=True)


@pytest.mark.parametrize(
    "angle,rect",
    [
        (0, [25, 89, 41, 105]),
        (90, [135, 25, 151, 41]),
        (180, [149, 135, 165, 151]),
        (270, [89, 149, 105, 165]),
    ],
)
def test_custom_state_and_required_cropped_rotations(tmp_path, angle, rect):
    path, target = tmp_path / "Control.pdf", tmp_path / "New.pdf"
    original = alternate(angle=angle)
    path.write_bytes(original)
    with closing(Session(path)) as session:
        assert cb.inspect(session, Event(), None)["boxes"] == [
            dict(
                index=0,
                name="priority",
                label="Handle separately",
                rect=rect,
                checked=False,
                required=True,
            )
        ]
        assert write(session, target, [toggle("priority", False)]) == {"changed": 1}
    data = target.read_bytes()
    assert field_states(data) == ({"priority": "/Approved"}, field_states(original)[1])
    assert pixels(data) == pixels(alternate(True, angle)) != pixels(original)
    restored = tmp_path / "Restored.pdf"
    with closing(Session(target)) as session:
        assert write(session, restored, [toggle("priority")]) == {"changed": 1}
    assert pixels(restored.read_bytes()) == pixels(original)
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "owner,key,value",
    [
        ("field", "Ff", "1"),
        ("field", "Ff", "4"),
        ("field", "Ff", "32768"),
        ("field", "Ff", "65536"),
        ("field", "F", "2"),
        ("field", "F", "32"),
        ("field", "F", "8"),
        ("field", "F", "128"),
        ("field", "V", "(Off)"),
        ("field", "AS", "/Approved"),
        ("field", "AS", "(Off)"),
        ("field", "DV", "/Missing"),
        ("field", "AS", "null"),
        ("field", "V", "null"),
        ("field", "AP/N/Approved", "null"),
        ("field", "AP/R/Extra", "<<>>"),
        ("field", "Rect", "[1 1 25 23]"),
        ("field", "P", "1 0 R"),
        ("field", "T", "(Team.priority)"),
        ("field", "A", "<<>>"),
        ("page", "AA", "<<>>"),
        ("field", "OC", "<<>>"),
        ("field", "FT", "/Sig"),
        ("field", "Kids", "[]"),
        ("root", "OpenAction", "<<>>"),
        ("root", "Perms", "<<>>"),
        ("form", "SigFlags", "1"),
        ("form", "NeedAppearances", "true"),
        ("form", "XFA", "[]"),
        ("form", "CO", "[]"),
    ],
)
def test_ineligible_input_rejected_on_inspect_and_save(tmp_path, owner, key, value):
    def fault(doc, ref, page):
        root = doc.pdf_catalog()
        form = int(doc.xref_get_key(root, "AcroForm")[1].split()[0])
        doc.xref_set_key(
            {"root": root, "form": form, "page": page, "field": ref}[owner], key, value
        )

    original = alternate(fault=fault)
    refuse(tmp_path, original, [toggle("priority", False)])


def refuse(tmp_path, original, changes):
    path, target = tmp_path / "Study.pdf", tmp_path / "Rejected.pdf"
    path.write_bytes(original)
    with closing(Session(path)) as session:
        with pytest.raises(ValueError):
            cb.inspect(session, Event(), None)
        with pytest.raises(ValueError):
            write(session, target, changes)
    assert path.read_bytes() == original and not target.exists()


@pytest.mark.parametrize(
    "fault", ["hierarchy", "overlap", "repeat", "duplicate", "alias", "orphan"]
)
def test_reject_ambiguous_widget_ownership(tmp_path, fault):
    if fault == "hierarchy":
        refuse(tmp_path, sheet(), [toggle()])
        return
    with pdf.open(stream=sheet(flat=True), filetype="pdf") as doc:
        refs = [i for i in range(1, doc.xref_length()) if doc.xref_get_key(i, "FT")[1] == "/Btn"]
        first, second, _ = refs
        page = doc.page_xref(0)
        if fault == "overlap":
            doc.xref_set_key(second, "Rect", doc.xref_get_key(first, "Rect")[1])
        elif fault == "duplicate":
            doc.xref_set_key(second, "T", "(case_included)")
        elif fault == "alias":
            doc.xref_set_key(doc.pdf_catalog(), "Other", f"{first} 0 R")
        else:
            annots = doc.xref_get_key(page, "Annots")[1]
            annots = annots.replace(f"{first} 0 R", "" if fault == "orphan" else f"{second} 0 R")
            doc.xref_set_key(page, "Annots", annots)
        refuse(tmp_path, doc.tobytes(no_new_id=True), [toggle()])


@pytest.mark.parametrize(
    "changes",
    [
        [],
        [toggle(), toggle()],
        [toggle(before=False)],
        [toggle("borrower")],
        [toggle("unknown")],
        [toggle("record")],
        [dict(name="case_included", before=True, checked=True)],
        [toggle(before=1)],
        [dict(toggle(), checked=0)],
        [dict(toggle(), extra="x")],
    ],
)
def test_input_change_protocol_is_strict(tmp_path, changes):
    path, target = tmp_path / "Input.pdf", tmp_path / "New.pdf"
    path.write_bytes(sheet(flat=True))
    with closing(Session(path)) as session, pytest.raises(ValueError):
        write(session, target, changes)
    assert not target.exists()


def test_cancellation_preflight_after_render_and_racing_destination(tmp_path, monkeypatch):
    path, target = tmp_path / "Input.pdf", tmp_path / "New.pdf"
    original = sheet(flat=True)
    path.write_bytes(original)
    with closing(Session(path)) as session:
        with pytest.raises(FileExistsError):
            write(session, path)
        with pytest.raises(ValueError):
            write(session, target.with_suffix(".txt"))
        stop = Event()
        with pytest.raises(InterruptedError):
            write(session, target, cancel=stop, progress=lambda *_: stop.set())
        with pytest.raises(InterruptedError):
            cb.inspect(session, stop, None)
        assert not target.exists()
        stop.clear()
        with pytest.raises(InterruptedError):
            write(
                session,
                target,
                cancel=stop,
                progress=lambda done, total: stop.set() if done == total else None,
            )
        assert not target.exists()
        stop.clear()
        real = cb._write

        def late(doc, staged, cancel):
            real(doc, staged, cancel)
            stop.set()

        monkeypatch.setattr(cb, "_write", late)
        with pytest.raises(InterruptedError):
            write(session, target, cancel=stop)
        assert not target.exists()
        stop.clear()

        def race(doc, staged, cancel):
            real(doc, staged, cancel)
            target.write_bytes(b"Different program")

        monkeypatch.setattr(cb, "_write", race)
        with pytest.raises(FileExistsError):
            write(session, target)
        assert target.read_bytes() == b"Different program"
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("damage", ["artwork", "other", "metadata", "state"])
def test_independent_staged_comparison_detects_drift(tmp_path, monkeypatch, damage):
    path, target = tmp_path / "Study.pdf", tmp_path / "Do not publish.pdf"
    original = sheet(flat=True)
    path.write_bytes(original)
    real = cb._write

    def altered(doc, target, cancel):
        first = next(
            i for i in range(1, doc.xref_length()) if doc.xref_get_key(i, "T")[1] == "case_included"
        )
        if damage == "artwork":
            on = int(doc.xref_get_key(first, "AP/N/Yes")[1].split()[0])
            doc.update_stream(on, b"q Q")
        elif damage == "other":
            record = next(
                i for i in range(1, doc.xref_length()) if doc.xref_get_key(i, "T")[1] == "record"
            )
            doc.xref_set_key(record, "V", "(Altered)")
        elif damage == "metadata":
            doc.set_metadata(dict(doc.metadata, title="Replaced"))
        else:
            doc.xref_set_key(first, "AS", "/Yes")
        return real(doc, target, cancel)

    monkeypatch.setattr(cb, "_write", altered)
    with closing(Session(path)) as session, pytest.raises(ValueError, match="verification"):
        write(session, target)
    assert path.read_bytes() == original and not target.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("same_state", ["alias", "same_bytes", "same_pixels"])
def test_identical_visible_states_are_never_published(tmp_path, same_state):
    def fault(doc, ref, page):
        on = int(doc.xref_get_key(ref, "AP/N/Approved")[1].split()[0])
        off = int(doc.xref_get_key(ref, "AP/N/Off")[1].split()[0])
        if same_state == "alias":
            doc.xref_set_key(ref, "AP/N/Approved", f"{off} 0 R")
        else:
            doc.update_stream(
                on, doc.xref_stream(off) + (b"\n" if same_state == "same_pixels" else b"")
            )

    path = tmp_path / "Study.pdf"
    path.write_bytes(alternate(fault=fault))
    target = tmp_path / "Failed.pdf"
    with closing(Session(path)) as session, pytest.raises(ValueError):
        write(session, target, [toggle("priority", False)])
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("protected", ["encrypted", "repaired", "increments"])
def test_not_a_route_around_document_restrictions(tmp_path, protected):
    path = tmp_path / "Work.pdf"
    path.write_bytes(sheet(flat=True))
    if protected == "encrypted":
        with pdf.open(path) as doc:
            original = doc.tobytes(
                encryption=pdf.PDF_ENCRYPT_AES_256,
                owner_pw="test",
                user_pw="",
                permissions=pdf.PDF_PERM_PRINT,
            )
    elif protected == "repaired":
        original = path.read_bytes().split(b"\nxref")[0]
    else:
        with pdf.open(path) as doc:
            doc.set_metadata(dict(doc.metadata, title="Second version"))
            doc.saveIncr()
        original = path.read_bytes()
    refuse(tmp_path, original, [toggle()])


def test_limits_and_changed_source_abort_publication(tmp_path, monkeypatch):
    path, target = tmp_path / "Input.pdf", tmp_path / "New.pdf"
    original = sheet(flat=True)
    path.write_bytes(original)
    with closing(Session(path)) as session:
        for name in ("MAX_BYTES", "MAX_OBJECTS", "MAX_PAGES", "MAX_FIELDS"):
            with monkeypatch.context() as patch:
                patch.setattr(cb, name, 1)
                with pytest.raises(ValueError):
                    write(session, target)
        calls = []

        def changed():
            calls.append(True)
            if len(calls) == 4:
                raise RuntimeError("source changed")

        monkeypatch.setattr(session, "unchanged", changed)
        with pytest.raises(RuntimeError, match="source changed"):
            write(session, target)
    assert len(calls) == 4
    assert path.read_bytes() == original and not target.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_after_write_truncation_refuses_even_a_valid_original(tmp_path, monkeypatch):
    path, target = tmp_path / "Input.pdf", tmp_path / "New.pdf"
    original = sheet(flat=True)
    path.write_bytes(original)
    writer = cb._write

    def fault(doc, staged, cancel):
        writer(doc, staged, cancel)
        staged.seek(0)
        staged.write(original)
        staged.truncate()

    monkeypatch.setattr(cb, "_write", fault)
    with closing(Session(path)) as session, pytest.raises(ValueError, match="verification"):
        write(session, target)
    assert path.read_bytes() == original and not target.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


def vector_form(selected):
    """A native two-stream control made without ReportLab, /P, /F or /TU."""
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=95)
        page.insert_text((46, 34), "Carried")

        def state(commands):
            n = doc.get_new_xref()
            doc.update_object(n, "<</Type/XObject/Subtype/Form/BBox [0 0 20 20] /Resources <<>>>>")
            doc.update_stream(n, b"0 0 0 RG 1 1 18 18 re S\n" + commands)
            return f"{n} 0 R"

        inactive, active = state(b""), state(b"2 w 4 4 m 16 16 l 4 16 m 16 4 l S\n")
        ref = doc.get_new_xref()
        choice = "/On" if selected else "/Off"
        doc.update_object(
            ref,
            f"<</Subtype/Widget/FT/Btn/Rect[14.25 54 34.25 74]/T(Carried)/AP<</N<</On {active} /Off {inactive}>>>>/V {choice} /AS {choice}>>",
        )
        doc.xref_set_key(page.xref, "Annots", f"[{ref} 0 R]")
        doc.xref_set_key(
            doc.pdf_catalog(), "AcroForm", f"<</Fields [{ref} 0 R]/NeedAppearances false>>"
        )
        return doc.tobytes(no_new_id=True)


def test_minimal_native_vector_form_without_reportlab(tmp_path):
    path, target = tmp_path / "Draft.pdf", tmp_path / "Carried.pdf"
    original = vector_form(False)
    path.write_bytes(original)
    with closing(Session(path)) as session:
        assert cb.inspect(session, Event(), None) == {
            "boxes": [
                dict(
                    index=0,
                    name="Carried",
                    label="",
                    rect=[14.25, 21, 34.25, 41],
                    checked=False,
                    required=False,
                )
            ]
        }
        assert write(session, target, [toggle("Carried", False)]) == {"changed": 1}
    assert field_states(target.read_bytes()) == ({"Carried": "/On"}, field_states(original)[1])
    assert pixels(target.read_bytes()) == pixels(vector_form(True)) != pixels(original)


@pytest.mark.parametrize("key", ["CropBox", "TrimBox"])
@pytest.mark.parametrize(
    "value", ["237.77290001", "252.1234001", "251.456700000001", "246.00010001"]
)
def test_reject_numeric_drift_from_native_rewrite(tmp_path, key, value):
    # Reserve a same-length placeholder so the classic xref remains exact.
    token = "(" + "x" * (len(value) - 1) + ")"

    def precision(doc, ref, page):
        doc.xref_set_key(page, key, f"[10 20 200 {token}]")

    raw = alternate(fault=precision)
    assert raw.count(token.encode()) == 1
    original = raw.replace(token.encode(), b" " + value.encode())
    source, output = tmp_path / "Precise.pdf", tmp_path / "Rounded.pdf"
    source.write_bytes(original)
    with closing(PdfReader(BytesIO(original), strict=True)) as probe:
        assert float(probe.pages[0]["/" + key][3]) == float(value)
    with closing(Session(source)) as session:
        assert cb.inspect(session, Event(), None)["boxes"]
        with pytest.raises(ValueError, match="verification"):
            write(session, output, [toggle("priority", False)])
    assert not output.exists() and source.read_bytes() == original


@pytest.mark.parametrize("variant", ["indirect", "alias", "multiline"])
def test_single_owner_annotation_array_and_optional_label(tmp_path, variant):
    def modify(doc, ref, page):
        if variant == "multiline":
            doc.xref_set_key(ref, "TU", r"(Instructions\nfor review)")
            return
        n = doc.get_new_xref()
        doc.update_object(n, doc.xref_get_key(page, "Annots")[1])
        doc.xref_set_key(page, "Annots", f"{n} 0 R")
        if variant == "alias":
            doc.xref_set_key(page, "Shared", f"{n} 0 R")

    raw = alternate(fault=modify)
    if variant == "alias":
        refuse(tmp_path, raw, [toggle("priority", False)])
        return
    source, copy = tmp_path / "Label.pdf", tmp_path / "Copy.pdf"
    source.write_bytes(raw)
    with closing(Session(source)) as session:
        info = cb.inspect(session, Event(), None)["boxes"][0]
        assert info["name"] == "priority"
        assert info["label"] == ("" if variant == "multiline" else "Handle separately")
        assert write(session, copy, [toggle("priority", False)]) == {"changed": 1}
    assert source.read_bytes() == raw
    reference = alternate(checked=True, fault=modify)
    assert pixels(copy.read_bytes()) == pixels(reference)
    assert field_states(copy.read_bytes()) == field_states(reference)
