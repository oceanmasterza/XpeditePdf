"""Verify saved replacements with independent ReportLab, pypdf and PDFium output."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from benchmarks.typeproof import MONTH, REVISION, generate, proof
from core.engine import Session

FACES = (
    "Helvetica",
    "Helvetica-Bold",
    "Helvetica-Oblique",
    "Helvetica-BoldOblique",
    "Times-Roman",
    "Times-Bold",
    "Times-Italic",
    "Times-BoldItalic",
    "Courier",
    "Courier-Bold",
    "Courier-Oblique",
    "Courier-BoldOblique",
)


def permit(face, year, angle=0):
    """Keep the neighbours in a single text run. Each face uses tabular digits."""
    buffer = BytesIO()
    page_size = (150, 420) if angle % 180 else (420, 150)
    canvas = Canvas(buffer, pagesize=page_size, invariant=True)
    canvas.setPageRotation(angle)
    canvas.setFillColorRGB(0.9375, 0.96875, 0.96875)
    canvas.rect(16, 24, 388, 102, stroke=0, fill=1)
    canvas.setFillColorRGB(0.125, 0.375, 0.625)
    canvas.setFont(face, 18)
    canvas.drawString(38, 73, f"Permit {year} filed")
    canvas.setStrokeColorRGB(0.25, 0.5, 0.625)
    canvas.line(38, 56, 382, 56)
    canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def card(face, month=None, *, layout="plain"):
    """Draw a single run over a raster panel, or typeset a reference with fixed neighbours."""
    buffer = BytesIO()
    page = Canvas(buffer, pagesize=(420, 150), invariant=True)
    panel = Image.new("RGB", (12, 9), "#f1f1f8")
    for i in range(0, 12, 2):
        panel.paste("#cfdfef", (i, 1, i + 1, 8))
    page.drawImage(ImageReader(panel), 16, 24, 388, 102)
    page.setFillColorRGB(0.125, 0.375, 0.625)
    page.setFont(face, 18)
    if month is None and layout == "middle":
        page.addLiteral(
            "BT 1 0 0 1 38 73 Tm [(Case )90.00% Tj /F1 99 Tf ET BT\n"
            "<4f63746f626572> -60 ( filed)]TJ ET"
        )
    elif month is None and layout == "leading":
        page.addLiteral("BT 1 0 0 1 38 73 Tm [90 (October) -60 ( filed)] TJ ET")
    elif month is None and layout == "isolated":
        page.addLiteral("BT 1 0 0 1 38 73 Tm [(October)] TJ ( filed) Tj ET")
    elif month is None:
        page.drawString(38, 73, f"Case {MONTH} filed")
    else:
        # Use ReportLab metrics and three absolute origins, independent of the
        # editor's advance calculations and relative positioning operators.
        width = page.stringWidth(MONTH)
        prefix = "Case " if layout in ("plain", "middle") else ""
        kerned = layout in ("middle", "leading")
        target = 38 + page.stringWidth(prefix) - (90 * 18 / 1000 if kerned else 0)
        suffix = target + width + (60 * 18 / 1000 if kerned else 0)
        size = 18 * min(1, width / page.stringWidth(month))
        if prefix:
            page.drawString(38, 73, prefix)
        page.setFont(face, size)
        page.drawString(target, 73, month)
        page.setFont(face, 18)
        page.drawString(suffix, 73, " filed")
    page.setLineWidth(2)
    page.setStrokeColorRGB(0.5, 0.625, 0.25)
    page.line(38, 67, 382, 67)
    page.showPage()
    page.save()
    return buffer.getvalue()


def replace(session, before, after, page=0, occurrence=0):
    data, _ = session.render(page, 4 / 3)
    word = [w for w in data["words"] if w[4] == before][occurrence]
    return session.edit("replace", page, Event(), lambda *_: None, rects=[word[:4]], value=after)


def pixels(document, page):
    with pdfium.PdfDocument(document) as doc:
        return doc[page].render(scale=2).to_pil().convert("RGB")


def typography(page):
    glyphs = []

    def visit(text, matrix, text_matrix, font, size):
        for character in text:
            if not character.isspace():
                glyphs.append((character, font["/BaseFont"], round(size, 4)))

    words = page.extract_text(visitor_text=visit).split()
    return words, glyphs


def navigation(reader):
    outline = [(item.title, reader.get_destination_page_number(item)) for item in reader.outline]
    indices = {page.indirect_reference.idnum: i for i, page in enumerate(reader.pages)}
    links = []
    for i, page in enumerate(reader.pages):
        for ref in page.get("/Annots", []):
            annot = ref.get_object()
            target, fit = annot["/Dest"]
            links.append((i, annot["/Subtype"], list(annot["/Rect"]), indices[target.idnum], fit))
    return outline, links


def compare(expected, saved):
    reference = PdfReader(BytesIO(expected), strict=True)
    result = PdfReader(BytesIO(saved), strict=True)
    assert len(reference.pages) == len(result.pages)
    assert reference.metadata == result.metadata
    assert navigation(reference) == navigation(result)
    for i, (left, right) in enumerate(zip(reference.pages, result.pages, strict=True)):
        assert left.rotation == right.rotation
        assert list(left.mediabox) == list(right.mediabox)
        assert list(left.cropbox) == list(right.cropbox)
        a, b = pixels(expected, i), pixels(saved, i)
        assert a.size == b.size
        assert ImageChops.difference(a, b).getbbox() is None
        assert typography(left) == typography(right)
    with pdfium.PdfDocument(expected) as a, pdfium.PdfDocument(saved) as b:
        for i in range(len(a)):
            expected_words = a[i].get_textpage().get_text_range().split()
            assert expected_words == b[i].get_textpage().get_text_range().split()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("face", FACES)
def test_save_copy_matches_reference_face_and_neighbours(tmp_path, face, angle):
    source, output = tmp_path / "permit.pdf", tmp_path / "changed.pdf"
    original = permit(face, "2025", angle)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        replace(session, "2025", "2026")
        assert not session.save(output, Event())["dirty"]
    assert source.read_bytes() == original
    compare(permit(face, "2026", angle), output.read_bytes())


def test_latin_accents_and_neighbours_in_same_run(tmp_path):
    source, output = tmp_path / "accent.pdf", tmp_path / "changed.pdf"
    original = permit("Courier-BoldOblique", "café")
    source.write_bytes(original)
    with closing(Session(source)) as session:
        replace(session, "café", "côté")
        session.save(output, Event())
    assert source.read_bytes() == original
    compare(permit("Courier-BoldOblique", "côté"), output.read_bytes())


@pytest.mark.parametrize("month", ["August", "September"])
@pytest.mark.parametrize("face", FACES)
def test_shorter_and_fitted_between_neighbours_over_raster(tmp_path, face, month):
    source, output = tmp_path / "card.pdf", tmp_path / "changed.pdf"
    original = card(face)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        replace(session, MONTH, month)
        assert not session.save(output, Event())["dirty"]
    assert source.read_bytes() == original
    compare(card(face, month), output.read_bytes())


@pytest.mark.parametrize("month", ["August", "September"])
@pytest.mark.parametrize("layout", ["middle", "leading", "isolated"])
def test_kerned_array_preserves_both_spacing_adjustments(tmp_path, layout, month):
    # A trailing empty string following the 90 adjustment causes PDFium to
    # drop 1.62 pt of kerning, even when MuPDF still shows correct positions.
    source, output = tmp_path / "kerned.pdf", tmp_path / "changed.pdf"
    original = card("Helvetica", layout=layout)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        replace(session, MONTH, month)
        assert not session.save(output, Event())["dirty"]
    assert source.read_bytes() == original
    compare(card("Helvetica", month, layout=layout), output.read_bytes())
    # Numeric-only or empty arrays around a fitted word must remain editable.
    with closing(Session(output)) as session:
        replace(session, month, "May")
        assert session.state()["dirty"]
        assert not session.edit("undo", 0, Event(), lambda *_: None)["dirty"]


def test_excessive_shrink_is_refused_without_touching_the_journal(tmp_path):
    source = tmp_path / "permit.pdf"
    original = permit("Courier", "2025")
    source.write_bytes(original)
    with closing(Session(source)) as session:
        state = session.state()
        with pytest.raises(ValueError, match="too small"):
            replace(session, "2025", "1202505")
        assert session.state() == state and not session.past
        assert not session.journal.scan()
    assert source.read_bytes() == original


def test_brief_saved_recovered_undone_and_redone(tmp_path):
    source = generate(tmp_path)
    original = source.read_bytes()
    expected = proof(REVISION)
    assert original == proof() and original != expected
    before = PdfReader(BytesIO(original), strict=True)
    assert [p.rotation for p in before.pages] == [0, 90]
    assert [p.extract_text().split().count(MONTH) for p in before.pages] == [2, 2]
    assert [len(items) for items in navigation(before)] == [2, 2]
    with closing(Session(source)) as session:
        state = replace(session, MONTH, REVISION)
        assert state["dirty"] and state["undo"]
    # The source and actual Windows journal are the only inputs after reopen.
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        assert session.recover(entry["id"], Event())["dirty"]
        for action, reference in (("recovered", expected), ("undo", original), ("redo", expected)):
            if action != "recovered":
                session.edit(action, 0, Event(), lambda *_: None)
            output = tmp_path / f"{action}.pdf"
            state = session.save(output, Event())
            assert not state["dirty"] and "warning" not in state
            compare(reference, output.read_bytes())
            assert source.read_bytes() == original
    assert source.read_bytes() == original


def test_cancellation_after_candidate_change_does_not_publish_it(tmp_path, monkeypatch):
    source, output = generate(tmp_path), tmp_path / "cancelled.pdf"
    original = source.read_bytes()
    with closing(Session(source)) as session:
        state = session.state()
        apply = session._apply

        def cancel_after_change(document, operation, signal):
            apply(document, operation, signal)
            assert REVISION in document[0].get_text()
            signal.set()

        monkeypatch.setattr(session, "_apply", cancel_after_change)
        with pytest.raises(InterruptedError):
            replace(session, MONTH, REVISION)
        assert session.state() == state and not session.past
        assert not session.journal.scan()
        session.save(output, Event())
    compare(original, output.read_bytes())
    assert source.read_bytes() == original
