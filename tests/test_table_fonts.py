"""Preserve visible financial signs and identifiers when a PDF supplies ToUnicode."""

from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
import reportlab
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from benchmarks.ledger import sheet
from core.table_cells import extract
from core.table_fonts import check_mappings
from tests.test_table_cells import ROWS, invoice, mapped_invoice
from tests.test_word_grid import _objects


def remap(original, replacement, *, shared=False):
    """Change extraction codes independently of the rendered glyphs."""
    with pdf.open(stream=mapped_invoice(ord(replacement))) as doc:
        regular = next(f[0] for f in doc[0].get_fonts() if f[3] == "Helvetica")
        _, mapping = doc.xref_get_key(regular, "ToUnicode")
        ref = int(mapping.split()[0])
        stream = doc.xref_stream(ref)
        assert stream.count(b"<40>") == 1
        doc.update_stream(ref, stream.replace(b"<40>", f"<{ord(original):02X}>".encode()))
        if shared:
            # The first font agrees with the CMap. The second paints /one
            # instead of /four and must be checked against that same CMap.
            second = next(f[0] for f in doc[0].get_fonts() if f[3] == "Helvetica-Bold")
            doc.xref_set_key(second, "ToUnicode", mapping)
            doc.xref_set_key(
                second, "Encoding", "<< /BaseEncoding /WinAnsiEncoding /Differences [52 /one] >>"
            )
        return doc.tobytes()


def pixels(data):
    with closing(pdfium.PdfDocument(data)) as doc, closing(doc[0]) as page:
        with closing(page.render(scale=2)) as pix:
            return bytes(pix.buffer)


@pytest.mark.parametrize(
    "printed,claimed",
    [("-", "+"), (".", ","), ("4", "1"), ("4", " "), ("4", "\xa0"), ("4", "\u2009")],
)
def test_conflicting_glyphs_declined_even_when_extraction_succeeds(printed, claimed):
    data = remap(printed, claimed)
    assert pixels(data) == pixels(invoice())
    with pdf.open(stream=data) as doc:
        before = _objects(doc)
        assert "-1,234.56".replace(printed, claimed) in doc[0].get_text()
        with pytest.raises(ValueError, match="glyph"):
            check_mappings(doc[0], Event())
        assert not doc.is_dirty and _objects(doc) == before


def test_same_character_map_is_verified_per_simple_font():
    with pdf.open(stream=remap("4", "4")) as doc:
        check_mappings(doc[0], Event())
    with pdf.open(stream=remap("4", "4", shared=True)) as doc:
        before = _objects(doc)
        with pytest.raises(ValueError, match="glyph"):
            check_mappings(doc[0], Event())
        assert not doc.is_dirty and _objects(doc) == before


def test_ordinary_invoice_and_ledger_are_unchanged():
    for data in (invoice(), mapped_invoice(ord("@")), sheet()):
        with pdf.open(stream=data) as doc:
            before = _objects(doc)
            check_mappings(doc[0], Event())
            assert not doc.is_dirty and _objects(doc) == before


def test_embedded_subset_keeps_valid_accents_without_reverse_map():
    stream = BytesIO()
    canvas = Canvas(stream, pagesize=(460, 180), invariant=True)
    file = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
    pdfmetrics.registerFont(TTFont("MappedVera", str(file)))
    canvas.setFont("MappedVera", 11)
    canvas.drawString(24, 100, "€ Café  -004721.390")
    canvas.showPage()
    canvas.save()
    with pdf.open(stream=stream.getvalue()) as doc:
        before = _objects(doc)
        check_mappings(doc[0], Event())
        assert not doc.is_dirty and _objects(doc) == before
        ref = next(f[0] for f in doc[0].get_fonts() if f[2] == "TrueType")
        doc.xref_set_key(ref, "ToUnicode", "null")
        with pytest.raises(ValueError, match="symbol font"):
            check_mappings(doc[0], Event())


def test_cancel_during_glyph_lookup_releases_the_font(monkeypatch):
    event = Event()
    lookup = pdf.mupdf.ll_pdf_font_cid_to_gid

    def interrupted(*args):
        event.set()
        return lookup(*args)

    with pdf.open(stream=remap("4", "4")) as doc:
        before = _objects(doc)
        with monkeypatch.context() as patch:
            patch.setattr(pdf.mupdf, "ll_pdf_font_cid_to_gid", interrupted)
            with pytest.raises(InterruptedError):
                check_mappings(doc[0], event)
        check_mappings(doc[0], Event())
        assert not doc.is_dirty and _objects(doc) == before


def test_missing_native_font_is_rejected_before_dereference(monkeypatch):
    monkeypatch.setattr(pdf.mupdf, "ll_pdf_load_font", lambda *_: None)
    monkeypatch.setattr(pdf.mupdf, "ll_pdf_drop_font", lambda *_: pytest.fail("Released null font"))
    with pdf.open(stream=mapped_invoice(ord("@"))) as doc:
        with pytest.raises(ValueError, match="encoding"):
            check_mappings(doc[0], Event())


@pytest.mark.parametrize("mark", ["■", "●"])
def test_dingbats_are_not_exported_as_ascii_letters(mark):
    rows = [row.copy() for row in ROWS]
    rows[1][1] = mark
    with pdf.open(stream=invoice(rows=rows)) as doc:
        assert "ZapfDingbats" in {item[3] for item in doc[0].get_fonts()}
        with pytest.raises(ValueError, match="symbol font"):
            extract(doc[0], Event())


def test_standard_symbol_is_allowed_only_with_its_original_encoding():
    rows = [row.copy() for row in ROWS]
    rows[1][1] = "π"
    rows[1][2] = "−123.45"
    with pdf.open(stream=invoice(rows=rows)) as doc:
        assert extract(doc[0], Event())[0]["rows"] == rows
        symbol = next(f[0] for f in doc[0].get_fonts() if f[3] == "Symbol")
        doc.xref_set_key(symbol, "Encoding", "/WinAnsiEncoding")
        with pytest.raises(ValueError, match="symbol font"):
            check_mappings(doc[0], Event())


def identity_invoice():
    """Embed a horizontal TrueType font as an Identity-H CID font."""
    file = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
    with pdf.open() as doc:
        page = doc.new_page(width=420, height=240)
        page.insert_font(fontname="VeraID", fontfile=str(file))
        for r, row in enumerate((("Code", "Amount"), ("001", "-004721.390"))):
            for j, text in enumerate(row):
                x, y = 32 + j * 160, 50 + r * 40
                page.draw_rect((x, y, x + 160, y + 40))
                page.insert_text((x + 8, y + 22), text, fontname="VeraID", fontsize=10)
        return doc.tobytes()


def test_identity_digit_disagrees_with_printed_digit():
    original = identity_invoice()
    with pdf.open(stream=original) as doc:
        page = doc[0]
        font = page.get_fonts()[0]
        assert font[2] == "Type0" and font[5] == "Identity-H"
        assert extract(page, Event())[0]["rows"][1][1] == "-004721.390"
        # This generated font uses identical CID and glyph indices. Change only
        # the extracted Unicode for 7 and leave the painted digit untouched.
        codes = {g: u for span in page.get_texttrace() for u, g, *_ in span["chars"]}
        values = "\n".join(f"<{g:04X}> <{(49 if u == 55 else u):04X}>" for g, u in codes.items())
        ref = int(doc.xref_get_key(font[0], "ToUnicode")[1].split()[0])
        doc.update_stream(
            ref,
            f"""/CIDInit /ProcSet findresource begin
12 dict begin begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /Adobe-Identity-UCS def /CMapType 2 def
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
{len(codes)} beginbfchar
{values}
endbfchar
endcmap CMapName currentdict /CMap defineresource pop end end
""".encode(),
        )
        changed = doc.tobytes()
    assert pixels(original) == pixels(changed)
    with pdf.open(stream=changed) as doc:
        before = _objects(doc)
        assert "-004121.390" in doc[0].get_text()
        with pytest.raises(ValueError, match="glyph"):
            extract(doc[0], Event())
        assert not doc.is_dirty and _objects(doc) == before
