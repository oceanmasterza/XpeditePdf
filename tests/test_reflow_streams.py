"""Exercise paragraph reflow across PDF text operators and shared page content."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session
from tests.test_reflow_reference import compare, edit

OLD = ("The first measurements", "were taken in the yard.", "No debris.")
NEW = ("The survey was ready", "before dawn at the bay", "with no risks found.")


def report(lines, layout):
    buffer = BytesIO()
    c = Canvas(buffer, pagesize=(370, 290), invariant=True)
    c.saveState()
    if layout == "scaled":
        c.translate(6, 9)
        c.scale(1.2, 1.2)
    if layout in ("shared", "array"):
        c.setFont("Courier", 14)
        for i, line in enumerate(lines):
            y = 202 - 22 * i
            if layout == "array":
                c.addLiteral(f"BT 1 0 0 1 32 {y} Tm [0 ({line}) 0] TJ ET")
            else:
                c.drawString(32, y, line)
    else:
        # T* moves down from the original line matrix after each Tj.
        block = c.beginText(32, 202)
        block.setFont("Courier", 14, 15.5 if layout == "tight" else 22)
        if layout == "surrounded":
            block.textLine("BEFORE")
        for line in lines:
            block.textLine(line)
        if layout == "surrounded":
            block.textLine("AFTER")
        c.drawText(block)
    c.restoreState()
    c.setFont("Helvetica", 11)
    c.drawString(32, 62, "Footer 123")
    c.showPage()
    c.save()
    return buffer.getvalue()


def shared_input():
    with pdf.open(stream=report(OLD, "shared"), filetype="pdf") as doc:
        doc.fullcopy_page(0)
        # Share both the indirect /Contents array and every referenced stream.
        # The font is set in a different stream from the three row operands.
        refs = []
        for chunk in doc[0].read_contents().splitlines(keepends=True):
            ref = doc.get_new_xref()
            doc.update_object(ref, "<<>>")
            doc.update_stream(ref, chunk)
            refs.append(f"{ref} 0 R")
        container = doc.get_new_xref()
        doc.update_object(container, "[" + " ".join(refs) + "]")
        for page in doc:
            doc.xref_set_key(page.xref, "Contents", f"{container} 0 R")
        original = doc.tobytes()
    left, right = PdfReader(BytesIO(original), strict=True).pages
    assert left.raw_get("/Contents").idnum == right.raw_get("/Contents").idnum
    assert sum(b" Tj " in s.get_object().get_data() for s in left["/Contents"]) == 4
    return original


def compare_shared(original, first_page, saved):
    """Check both actual pages directly, without splitting or resaving them."""
    source = PdfReader(BytesIO(original), strict=True)
    result = PdfReader(BytesIO(saved), strict=True)
    assert len(result.pages) == 2
    untouched = source.pages[1].get_contents().get_data()
    assert result.pages[1].get_contents().get_data() == untouched
    with pdfium.PdfDocument(saved) as actual:
        assert len(actual) == 2
        for i, lines in enumerate((first_page, OLD)):
            reference = report(lines, "shared")
            page = PdfReader(BytesIO(reference), strict=True).pages[0]
            assert result.pages[i].extract_text().split() == page.extract_text().split()
            with pdfium.PdfDocument(reference) as expected:
                a = actual[i].render(scale=2).to_pil().convert("RGB")
                b = expected[0].render(scale=2).to_pil().convert("RGB")
                assert a.size == b.size
                assert ImageChops.difference(a, b).getbbox() is None


@pytest.mark.parametrize(
    "layout", ["continuous", "scaled", "tight", "surrounded", "array", "shared"]
)
def test_paragraph_stream_recovery_and_undo(tmp_path, layout):
    source = tmp_path / "report.pdf"
    original = shared_input() if layout == "shared" else report(OLD, layout)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        words = session.render(0, 1)[0]["words"]
        start = 1 if layout == "surrounded" else 0
        selected = words[start : start + len(" ".join(OLD).split())]
        assert [w[4] for w in selected] == " ".join(OLD).split()
        state = edit(session, rects=[w[:4] for w in selected], value=" ".join(NEW))
        assert [w[4] for w in state["selection"]] == " ".join(NEW).split()
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        assert session.recover(entry["id"], Event())["dirty"]
        for action, lines in (("recovered", NEW), ("undo", OLD), ("redo", NEW)):
            if action != "recovered":
                edit(session, action)
            output = tmp_path / f"{action}.pdf"
            assert not session.save(output, Event())["dirty"]
            if layout == "shared":
                compare_shared(original, lines, output.read_bytes())
            else:
                compare(report(lines, layout), output.read_bytes())
            assert source.read_bytes() == original
