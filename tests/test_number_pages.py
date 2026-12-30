"""Numbering engine tests on disposable pages and independent rendered copies."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth

from core import number_pages


def setting(**options):
    return (
        dict(
            kind="number_pages",
            page=0,
            first=0,
            last=1,
            start=8,
            digits=3,
            prefix="A-",
            suffix="",
            position="bottom-left",
        )
        | options
    )


def stream(doc, raw):
    ref = doc.get_new_xref()
    doc.update_object(ref, "<<>>")
    doc.update_stream(ref, raw)
    return ref


def image(data, index, width):
    with closing(pdfium.PdfDocument(data)) as doc, closing(doc[index]) as page:
        with closing(page.render(scale=width * 3 / page.get_width())) as bitmap:
            return bitmap.to_pil().convert("RGB")


@pytest.mark.parametrize("rotation, unit", [(0, 1), (90, 0.75), (180, 2), (270, 1.5)])
def test_shared_stream_array_direct_fonts_and_rendered_change(rotation, unit):
    # The white page background is real content. The label must be drawn
    # above it. A graphics scope and a path span multiple shared streams.
    with pdf.open() as doc:
        body = (
            b"q 1 g 0 0 300 240 re f 0.2 0.3 0.6 rg 82 90 100 48 re\n",
            b"f Q\nBT /AstraNumber1 11 Tf 1 0 0 1 87 104 Tm (Q BT EMC) Tj ET",
        )
        refs = [stream(doc, text) for text in body]
        array = doc.get_new_xref()
        doc.update_object(array, "[" + " ".join(f"{ref} 0 R" for ref in refs) + "]")
        for _ in range(2):
            page = doc.new_page(width=300, height=240)
            doc.xref_set_key(page.xref, "CropBox", "[10 20 290 220]")
            doc.xref_set_key(page.xref, "UserUnit", str(unit))
            doc.xref_set_key(page.xref, "Contents", f"{array} 0 R")
            doc.xref_set_key(
                page.xref,
                "Resources",
                "<</Font<</AstraNumber1<</Type/Font/Subtype/Type1/BaseFont/Courier>>>>>>",
            )
            page.set_rotation(rotation)
        original = doc.tobytes()
    with pdf.open(stream=original) as doc:
        # Replay may already own a live page object.
        page = doc[0]
        op = setting(position="top-right", suffix="/B")
        number_pages.apply(doc, op, Event())
        assert "A-008/B" in page.get_text()
        saved = doc.tobytes(garbage=1)
    with closing(PdfReader(BytesIO(saved), strict=True)) as reader:
        first, second = reader.pages
        assert second.raw_get("/Contents").idnum == array
        assert [ref.idnum for ref in first["/Contents"][1:-1]] == refs
        assert tuple(ref.get_object().get_data() for ref in second["/Contents"]) == body
        assert list(second["/Resources"]["/Font"]) == ["/AstraNumber1"]
        fonts = first["/Resources"]["/Font"]
        assert fonts["/AstraNumber1"]["/BaseFont"] == "/Courier"
        (added,) = set(fonts) - {"/AstraNumber1"}
        assert fonts[added]["/BaseFont"] == "/Helvetica"
    width = (200 if rotation % 180 else 280) * unit
    assert image(original, 1, width).tobytes() == image(saved, 1, width).tobytes()
    delta = ImageChops.difference(image(original, 0, width), image(saved, 0, width))
    left, top, right, bottom = delta.getbbox()
    assert left / 3 == pytest.approx(width - 24 - stringWidth("A-008/B", "Helvetica", 11), abs=1)
    assert right / 3 == pytest.approx(width - 24, abs=1.5)
    assert 22 <= top / 3 < 26 and 31 <= bottom / 3 < 35


def test_deterministic_alias_skips_an_actual_collision():
    with pdf.open() as doc:
        doc.new_page()
        original = doc.tobytes()

    def write(existing=None):
        with pdf.open(stream=original) as doc:
            if existing:
                doc.xref_set_key(
                    doc.page_xref(0),
                    "Resources",
                    f"<</Font<</{existing}<</Type/Font/Subtype/Type1/BaseFont/Courier>>>>>>",
                )
            number_pages.apply(doc, setting(), Event())
            return {font[4]: font[3] for font in doc[0].get_fonts()}

    aliases = write()
    assert write() == aliases
    (alias,) = aliases
    assert aliases[alias] == "Helvetica"
    second = write(alias)
    assert second.pop(alias) == "Courier"
    assert list(second.values()) == ["Helvetica"]


@pytest.mark.parametrize("start", range(32, 127, 24))
def test_printable_ascii_is_exact_text_in_one_literal(start):
    prefix = "".join(chr(i) for i in range(start, min(127, start + 24)))
    suffix = r"'\() <> % # [] ET Q"
    expected = prefix + "008" + suffix
    with pdf.open() as doc:
        page = doc.new_page()
        number_pages.apply(doc, setting(prefix=prefix, suffix=suffix), Event())
        encoded = doc.xref_stream(page.get_contents()[-1])
        assert b"<" + expected.encode().hex().encode() + b"> Tj" in encoded
        assert page.get_text().removesuffix("\n") == expected
        saved = doc.tobytes()
    with closing(PdfReader(BytesIO(saved), strict=True)) as reader:
        operations = reader.pages[0].get_contents().operations
        assert [args[0] for args, op in operations if op == b"Tj"] == [expected]


@pytest.mark.parametrize("kind", ["white", "print-only", "highlight", "invisible", "stroke"])
def test_occupied_or_ambiguous_ink_and_annotation_areas_declined(kind):
    with pdf.open() as doc:
        page = doc.new_page(width=250, height=200)
        rect = pdf.Rect(26, 159, 30, 168)
        if kind == "stroke":
            page.draw_line(rect.tl, rect.br, color=(1, 1, 0.97), width=0.5)
        elif kind == "invisible":
            page.insert_text((25, 168), "x", render_mode=3)
        elif kind == "highlight":
            page.add_highlight_annot(rect)
        else:
            square = page.add_rect_annot(rect)
            square.set_colors(stroke=(1, 1, 1), fill=(1, 1, 1))
            if kind == "print-only":
                square.set_flags(pdf.PDF_ANNOT_IS_PRINT | pdf.PDF_ANNOT_IS_NO_VIEW)
            square.update()
        with pytest.raises(ValueError, match="Page 1.*margin"):
            number_pages.apply(doc, setting(), Event())


@pytest.mark.parametrize(
    "raw", [b"Q q", b"q", b"BT", b"ET", b"/Span BMC", b"EMC", b"BI", b"[", b"BX", b"EX"]
)
def test_unbalanced_scope_or_inline_data(raw):
    with pdf.open() as doc:
        page = doc.new_page()
        page.set_contents(stream(doc, raw))
        with pytest.raises(ValueError, match="Page 1"):
            number_pages.apply(doc, setting(), Event())


def test_decoded_limit_and_preexisting_cancellation(monkeypatch):
    with pdf.open() as doc:
        page = doc.new_page()
        page.set_contents(stream(doc, b"q Q " * 2048))
        monkeypatch.setattr(number_pages, "_MAX_CONTENT", 32)
        cancelled = Event()
        cancelled.set()
        with pytest.raises(InterruptedError):
            number_pages.apply(doc, setting(), cancelled)
        with pytest.raises(ValueError, match="isolate"):
            number_pages.apply(doc, setting(), Event())


@pytest.mark.parametrize(
    "key,value",
    [
        ("OCProperties", "<<>>"),
        ("StructTreeRoot", "<<>>"),
        ("MarkInfo", "<</Marked true>>"),
        ("AcroForm", "<<>>"),
        ("Perms", "<<>>"),
    ],
)
def test_ambiguous_or_read_only_catalog(key, value):
    with pdf.open() as doc:
        page = doc.new_page()
        doc.xref_set_key(doc.pdf_catalog(), key, value)
        with pytest.raises(ValueError):
            number_pages.apply(doc, setting(), Event())
        assert not page.get_contents()


@pytest.mark.parametrize("missing", [pdf.PDF_PERM_COPY, pdf.PDF_PERM_MODIFY])
def test_permission_check_precedes_writes(missing, monkeypatch):
    with pdf.open() as doc:
        doc.new_page()
        before = doc.xref_length()
        monkeypatch.setattr(pdf.Document, "permissions", property(lambda _: ~missing))
        with pytest.raises(ValueError, match="unrestricted"):
            number_pages.apply(doc, setting(), Event())
        assert doc.xref_length() == before


@pytest.mark.parametrize(
    "key,value",
    [
        ("CropBox", "[0 0 300 500]"),
        ("UserUnit", "0"),
        ("Rotate", "45"),
        ("StructParents", "0"),
        ("CropBox", "[10 15 260 75]"),
    ],
)
def test_invalid_or_unsupported_sheet(key, value):
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=400)
        doc.xref_set_key(page.xref, key, value)
        with pytest.raises(ValueError, match="Page 1"):
            number_pages.apply(doc, setting(), Event())


@pytest.mark.parametrize("fonts", [True, False])
def test_resource_dictionary_limit_includes_new_entry(fonts):
    with pdf.open() as doc:
        page = doc.new_page()
        items = " ".join(f"/A{i} <</Type/Font/Subtype/Type1/BaseFont/Courier>>" for i in range(256))
        value = f"<</Font <<{items}>>>>" if fonts else f"<<{items}>>"
        doc.xref_set_key(page.xref, "Resources", value)
        with pytest.raises(ValueError, match="resources"):
            number_pages.apply(doc, setting(), Event())


@pytest.mark.parametrize("fault", ["ink", "text"])
def test_recheck_before_progress_rejects_wrong_text_or_white_ink(fault, monkeypatch):
    real = number_pages._stream

    def altered(native, data):
        if fault == "ink":
            data = data.replace(b"0 g", b"1 g")
        else:
            data = data.replace(b"38> Tj", b"36> Tj")
        return real(native, data)

    monkeypatch.setattr(number_pages, "_stream", altered)
    with pdf.open() as doc:
        doc.new_page()
        with pytest.raises(ValueError, match="selectable"):
            number_pages.apply(doc, setting(), Event(), lambda *_: pytest.fail("premature success"))


def test_abort_after_last_sheet_and_skip_unselected_small_page():
    updates = []
    cancel = Event()

    def stop(done, total):
        updates.append((done, total))
        if done == total:
            cancel.set()

    with pdf.open() as doc:
        doc.new_page(width=50, height=64)
        doc.new_page()
        doc.new_page()
        with pytest.raises(ValueError, match="fit"):
            number_pages.apply(doc, setting(), Event())
        with pytest.raises(InterruptedError):
            number_pages.apply(doc, setting(first=1, last=3), cancel, stop)
        assert updates == [(1, 2), (2, 2)]
        assert not doc[0].get_contents()
