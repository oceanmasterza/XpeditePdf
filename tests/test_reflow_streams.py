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


def report(lines, layout, leading=22):
    buffer = BytesIO()
    c = Canvas(buffer, pagesize=(370, 290), invariant=True)
    c.saveState()
    if layout == "scaled":
        c.translate(6, 9)
        c.scale(1.2, 1.2)
    if layout in ("shared", "array", "compact", "aligned"):
        c.setFont("Courier", 14)
        for i, line in enumerate(lines):
            y = 202 - leading * i
            if layout == "compact":
                c.addLiteral(f"BT 1 0 0 1 32 {y} Tm [0({line})0] TJ ET")
            elif layout == "array":
                c.addLiteral(f"BT 1 0 0 1 32 {y} Tm [0 ({line}) 0] TJ ET")
            else:
                x = 32 + (max(map(len, OLD)) - len(line)) * 8.4 if layout == "aligned" else 32
                c.drawString(x, y, line)
    else:
        # T* moves down from the original line matrix after each Tj.
        block = c.beginText(32, 202)
        block.setFont("Courier", 14, 15.5 if layout == "tight" else leading)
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


@pytest.mark.parametrize("layout", ["array", "compact", "shared"])
def test_right_alignment_leaves_other_stream_users_unchanged(tmp_path, layout):
    source, saved = tmp_path / "source.pdf", tmp_path / "aligned.pdf"
    original = shared_input() if layout == "shared" else report(OLD, layout)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        words = session.render(0, 1)[0]["words"][:-2]
        edit(session, rects=[w[:4] for w in words], value=" ".join(OLD), alignment="right")
        session.save(saved, Event())
    assert source.read_bytes() == original
    if layout == "shared":
        before = PdfReader(BytesIO(original), strict=True).pages[1]
        after = PdfReader(saved, strict=True).pages[1]
        assert before.get_contents().get_data() == after.get_contents().get_data()
    with (
        pdfium.PdfDocument(saved.read_bytes()) as actual,
        pdfium.PdfDocument(report(OLD, "aligned")) as expected,
    ):
        assert (
            ImageChops.difference(
                actual[0].render(scale=2).to_pil().convert("RGB"),
                expected[0].render(scale=2).to_pil().convert("RGB"),
            ).getbbox()
            is None
        )


@pytest.mark.parametrize("layout", ["array", "compact", "shared", "surrounded"])
def test_repeated_alignment_restores_stream_geometry(tmp_path, layout):
    source = tmp_path / "original.pdf"
    original = shared_input() if layout == "shared" else report(OLD, layout)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        for old, new in (("left", "center"), ("center", "right"), ("right", "left")):
            start = int(layout == "surrounded")
            words = session.render(0, 1)[0]["words"][start : start + len(" ".join(OLD).split())]
            boxes = [w[:4] for w in words]
            assert session.text_info(0, boxes, Event())["alignment"] == old
            edit(session, rects=boxes, value=" ".join(OLD), alignment=new)
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], Event())
        saved = tmp_path / "recovered.pdf"
        session.save(saved, Event())
    if layout == "shared":
        compare_shared(original, OLD, saved.read_bytes())
    else:
        compare(original, saved.read_bytes())
    assert source.read_bytes() == original


@pytest.mark.parametrize("layout", ["array", "compact", "scaled", "shared"])
def test_line_height_in_text_streams(tmp_path, layout):
    source = tmp_path / "source.pdf"
    source.write_bytes(report(OLD, layout))
    with closing(Session(source)) as session:
        words = session.render(0, 1)[0]["words"][:-2]
        height = 27 * (1.2 if layout == "scaled" else 1)
        edit(session, rects=[w[:4] for w in words], value=" ".join(OLD), leading=height)
        saved = tmp_path / "result.pdf"
        session.save(saved, Event())
    compare(report(OLD, layout, leading=27), saved.read_bytes())


@pytest.mark.parametrize("layout", ["surrounded", "compact", "scaled"])
def test_repeated_line_height_preserves_following_text(tmp_path, layout):
    source = tmp_path / "source.pdf"
    original = report(OLD, layout)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        scale = 1.2 if layout == "scaled" else 1
        for height in (20, 21.5, 22):
            start = int(layout == "surrounded")
            words = session.render(0, 1)[0]["words"][start : start + len(" ".join(OLD).split())]
            boxes = [w[:4] for w in words]
            edit(session, rects=boxes, value=" ".join(OLD), leading=height * scale)
            updated = session.render(0, 1)[0]["words"][start : start + len(words)]
            info = session.text_info(0, [w[:4] for w in updated], Event())
            assert info["leading"] == pytest.approx(height * scale)
        saved = tmp_path / "restored.pdf"
        session.save(saved, Event())
    compare(original, saved.read_bytes())
    assert source.read_bytes() == original
