"""Generated AcroForms. Check the stored text, rendered text, baseline and reset value."""

import ctypes
from contextlib import closing
from io import BytesIO
from threading import Event
from unittest.mock import patch

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from pypdf.generic import ContentStream, TextStringObject
from reportlab.pdfbase import acroform
from reportlab.pdfbase.pdfdoc import PDFString

from benchmarks.equipment import sheet
from core import checkboxes as cb
from core.engine import Session
from tests.test_checkboxes import pixels

NAME = "Sam Rivera"
RESET = "Default name"


def equipment(value=NAME, *, required=True, size=14, height=34, default=RESET, octal=False):
    """Construct independent appearances at the desired value before PDF generation."""
    add = acroform.AcroForm.textfield
    escape = acroform.escPDF

    def field(form, *args, **kw):
        borrower = kw["name"] == "borrower"
        if borrower:
            kw.update(value=value, fieldFlags="required" if required else "")
        kw.update(fontSize=size, height=height)
        add(form, *args, **kw)
        if borrower:
            widget = form.canv._doc.idToObject[form.fields[-1].name]
            if default is None:
                widget.dict.pop("DV")
            else:
                widget["DV"] = PDFString(default)

    def show(text):
        # ReportLab normalizes double spaces while laying out the appearance
        # stream. Encode the reference's spaces before that normalization.
        return escape(text).replace(" ", r"\040") if octal else escape(text)

    with (
        patch.object(acroform.AcroForm, "textfield", field),
        patch.object(acroform, "escPDF", show),
    ):
        return sheet()


def inspect(session):
    return cb.inspect(session, Event(), None, include_choices=True, include_text=True)


def write(session, path, value, before=NAME, *, name="borrower"):
    return cb.save(
        session,
        Event(),
        None,
        path=path,
        changes=[],
        selections=[],
        texts=[dict(name=name, before=before, value=value)],
    )


def verify(data, value, required, default, baseline):
    with closing(PdfReader(BytesIO(data), strict=True)) as reader:
        refs = reader.trailer["/Root"]["/AcroForm"]["/Fields"]
        field = refs[0].get_object()
        assert field["/T"] == "borrower" and field["/FT"] == "/Tx"
        assert field["/Ff"] == (2 if required else 0)
        assert field["/MaxLen"] == 28
        assert isinstance(field.get("/V"), TextStringObject) and field["/V"] == value
        assert field.get("/DV") == default
        assert refs[1].get_object()["/V"] == "HW-0018" and refs[1].get_object()["/Ff"] == 1
        ap = field["/AP"].raw_get("/N")
        commands = ContentStream(ap.get_object(), reader).operations
        assert [args for args, op in commands if op == b"Tm"] == [[1, 0, 0, 1, 4, baseline]]
        assert [args for args, op in commands if op == b"Tj"] == [[value]]
    api = pdfium.raw
    with closing(pdfium.PdfDocument(data)) as doc:
        doc.init_forms()
        with closing(doc[0]) as page:
            widget = api.FPDFPage_GetAnnot(page, 0)
            try:
                assert (
                    api.FPDFAnnot_GetFormFieldType(doc.formenv, widget)
                    == api.FPDF_FORMFIELD_TEXTFIELD
                )
                get_text = api.FPDFAnnot_GetFormFieldValue
                size = get_text(doc.formenv, widget, None, 0)
                assert size == 2 * (len(value) + 1)
                buf = (ctypes.c_ushort * (size // 2))()
                assert get_text(doc.formenv, widget, buf, size) == size
                assert bytes(buf).decode("utf-16le") == value + "\0"
            finally:
                api.FPDFPage_CloseAnnot(widget)


@pytest.mark.parametrize(
    "before,value,required,size,height,default",
    [
        (NAME, "Morgan Lee", True, 14, 34, RESET),
        (NAME, " O'Neil  A. ", True, 14, 34, None),
        (NAME, " ID 50% [3] <Hi> #2 ", True, 14, 34, RESET),
        (NAME, "X" * 28, True, 14, 34, RESET),
        ("", "Jordan Ivy", True, 14, 34, ""),
        ("", "Alex King", False, 12, 40, None),
        (NAME, "", False, 14, 34, NAME),
    ],
)
def test_opt_in_round_trip_and_independent_appearance(
    tmp_path, before, value, required, size, height, default
):
    src, dst, again = (tmp_path / n for n in ("Loan.pdf", "Changed.pdf", "Again.pdf"))
    args = dict(required=required, size=size, height=height, default=default)
    original = equipment(before, **args)
    reference = equipment(value, **args, octal=True)
    src.write_bytes(original)
    with closing(Session(src)) as session:
        initial = session.state()
        legacy = cb.inspect(session, Event(), None, include_choices=True)
        assert "texts" not in legacy and NAME not in repr(legacy)
        review = inspect(session)
        assert set(review) == {"boxes", "groups", "texts"}
        assert review["texts"] == [
            dict(
                index=0,
                name="borrower",
                label="Borrower name",
                rect=[34, 235 - height, 320, 235],
                value=before,
                required=required,
                limit=28,
            )
        ]
        assert all(v not in repr(review) for v in (RESET, "HW-0018", "Survey tripod"))
        assert write(session, dst, value, before) == {"changed": 1}
        assert (
            session.state() == initial and inspect(session) == review and not session.doc.is_dirty
        )
    changed = dst.read_bytes()
    assert src.read_bytes() == original
    verify(changed, value, required, default, height - size - 2)
    assert pixels(changed) == pixels(reference) != pixels(original)
    with closing(Session(dst)) as s:
        assert inspect(s)["texts"][0]["value"] == value
        # Required blank originals can be filled, but cannot be cleared.
        new = before or "Dawn Bell"
        write(s, again, new, value)
    restored = again.read_bytes()
    verify(restored, new, required, default, height - size - 2)
    assert pixels(restored) == pixels(equipment(new, **args))
    assert dst.read_bytes() == changed and not list(tmp_path.rglob("*.dpapi"))


def damaged(case):
    data = equipment("" if case.startswith("witness") else NAME)
    with pdf.open(stream=data, filetype="pdf") as doc:
        page = doc[0]
        owner, other = [w.xref for w in page.widgets() if w.field_type == pdf.PDF_WIDGET_TYPE_TEXT]
        stream = int(doc.xref_get_key(owner, "AP/N")[1].split()[0])
        if case == "shared drawing":
            doc.xref_set_key(other, "AP/N", f"{stream} 0 R")
        elif case == "remapped font":
            enc = int(doc.xref_get_key(stream, "Resources/Font/Helv/Encoding")[1].split()[0])
            doc.xref_set_key(enc, "Differences", "[77 /X]")  # M occurs only in the proposed name.
        elif case == "witness shifted":
            ref = int(doc.xref_get_key(other, "AP/N")[1].split()[0])
            raw = doc.xref_stream(ref)
            assert raw.count(b"4 18 Tm") == 1
            doc.update_stream(ref, raw.replace(b"4 18 Tm", b"4 16 Tm"))
        elif case == "witness missing":
            doc.xref_set_key(other, "V", "()")
        elif case == "witness style":
            doc.xref_set_key(other, "DA", "(/Helv 12 Tf 0 g)")
        elif case == "existing value mismatch":
            doc.update_stream(stream, doc.xref_stream(stream).replace(b"Sam Rivera", b"Different"))
        elif case == "missing limit":
            m = pdf.mupdf
            m.pdf_dict_dels(m.pdf_load_object(pdf._as_pdf_document(doc), owner), "MaxLen")
        else:
            key, value = {
                "password": ("Ff", "8192"),
                "file": ("Ff", "1048576"),
                "comb": ("Ff", "16777216"),
                "read only": ("Ff", "1"),
                "hidden": ("F", "2"),
                "multiline": ("Ff", "4096"),
                "small limit": ("MaxLen", "3"),
                "invalid limit": ("MaxLen", "2.3"),
                "large limit": ("MaxLen", "129"),
                "zero limit": ("MaxLen", "0"),
                "rich value": ("RV", "(Other)"),
                "actions": ("AA", "<<>>"),
                "center": ("Q", "1"),
            }[case]
            doc.xref_set_key(owner, key, value)
        return doc.tobytes(no_new_id=True)


@pytest.mark.parametrize(
    "case",
    [
        "shared drawing",
        "witness missing",
        "witness shifted",
        "witness style",
        "existing value mismatch",
        "password",
        "file",
        "comb",
        "hidden",
        "multiline",
        "small limit",
        "large limit",
        "invalid limit",
        "zero limit",
        "missing limit",
        "rich value",
        "actions",
        "center",
        "read only",
        "remapped font",
    ],
)
def test_refuses_ambiguous_appearance_or_unavailable_field(tmp_path, case):
    source, dest = tmp_path / "Demo.pdf", tmp_path / "Changed.pdf"
    original = damaged(case)
    source.write_bytes(original)
    with closing(Session(source)) as s:
        if case == "read only":
            assert inspect(s)["texts"] == []
        elif case != "remapped font":
            with pytest.raises(ValueError):
                inspect(s)
        with pytest.raises(ValueError, match="font" if case == "remapped font" else None):
            write(s, dest, "Morgan Lee", "" if case.startswith("witness") else NAME)
    assert not dest.exists() and source.read_bytes() == original


@pytest.mark.parametrize(
    "new",
    [
        "W" * 28,
        "i" * 29,
        "",
        "   ",
        "A\tB",
        "A\nB",
        "A\0B",
        "O’Brien",
        "André",
        "A (B)",
        "A\\B",
        NAME,
        None,
        True,
    ],
)
def test_no_clipping_truncation_or_silent_substitution(tmp_path, new):
    src, dst = tmp_path / "Form.pdf", tmp_path / "Copy.pdf"
    original = equipment()
    src.write_bytes(original)
    with closing(Session(src)) as s:
        with pytest.raises(ValueError, match="too wide" if new == "W" * 28 else None):
            write(s, dst, new)
    assert not dst.exists() and src.read_bytes() == original


def test_stale_or_read_only_request_cannot_publish(tmp_path):
    src, dst = tmp_path / "Source.pdf", tmp_path / "Result.pdf"
    original = sheet()
    src.write_bytes(original)
    with closing(Session(src)) as s:
        with pytest.raises(ValueError):
            write(s, dst, "Next", "Stale")
        with pytest.raises(ValueError):
            write(s, dst, "Next", "HW-0018", name="record")
    assert src.read_bytes() == original and not dst.exists()


@pytest.mark.parametrize("fault", ["reset", "limit", "drawing", "cancel"])
def test_failed_staged_copy_leaves_nothing(tmp_path, monkeypatch, fault):
    src, dst = tmp_path / "Source.pdf", tmp_path / "Result.pdf"
    initial = equipment()
    src.write_bytes(initial)
    store = cb._write

    def damaged_write(doc, stream, cancel):
        page = doc[0]
        ref = next(page.widgets()).xref
        if fault == "reset":
            doc.xref_set_key(ref, "DV", "(Lost)")
        elif fault == "limit":
            doc.xref_set_key(ref, "MaxLen", "30")
        elif fault == "drawing":
            ap = int(doc.xref_get_key(ref, "AP/N")[1].split()[0])
            raw = doc.xref_stream(ap)
            assert b"Morgan Lee" in raw
            doc.update_stream(ap, raw.replace(b"Morgan Lee", b"Wrong label"), compress=False)
        store(doc, stream, cancel)
        if fault == "cancel":
            cancel.set()

    monkeypatch.setattr(cb, "_write", damaged_write)
    with (
        closing(Session(src)) as s,
        pytest.raises(InterruptedError if fault == "cancel" else ValueError),
    ):
        write(s, dst, "Morgan Lee")
    assert (
        not dst.exists() and src.read_bytes() == initial and not list(tmp_path.glob(".pdf-work-*"))
    )
