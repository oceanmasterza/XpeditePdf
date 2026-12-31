"""Independent ReportLab layouts for complete-line paragraph edits."""

from contextlib import closing
from ctypes import c_double
from io import BytesIO
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session

ORIGINAL = ("Check the pier.", "Record the tide levels.", "File it.")
EXPANDED = ("Inspect the west pier", "before next high tide,", "then log all readings.")
SHORT = ("Café (bay 2) clear.",)
FOOTER = "ARCHIVE 114"
SIZE = 14
LEFT = 48
BASELINES = (200, 176, 152)


def proof(lines=ORIGINAL, *, face="Courier", angle=0, defect=None, align="left", leading=24):
    """Absolute origins, independent text objects and an unchanged footer."""
    buffer = BytesIO()
    dimensions = (290, 420) if angle % 180 else (420, 290)
    c = Canvas(buffer, pagesize=dimensions, invariant=True)
    c.setPageRotation(angle)
    for i, text in enumerate(lines):
        problem = defect if i == 1 else None
        x = LEFT + (9 if problem == "indent" else 0)
        if align != "left":
            width = max(stringWidth(row, face, SIZE) for row in ORIGINAL)
            x += (width - stringWidth(text, face, SIZE)) / (2 if align == "center" else 1)
        y = BASELINES[0] - i * leading - (6 if problem == "leading" else 0)
        c.setFont("Times-Roman" if problem == "face" else face, 16 if problem == "size" else SIZE)
        c.setFillColorRGB(0.5 if problem == "colour" else 0.125, 0.375, 0.625)
        if problem == "split":
            row = c.beginText(x, y)
            row.textOut(text[:7])
            row.textOut(text[7:])
            c.drawText(row)
        else:
            c.drawString(x, y, text, charSpace=0.25 if problem == "tracking" else 0)
    # Adjacent coloured badge and footer are never part of the selection.
    c.setFillColorRGB(0.75, 0.25, 0.125)
    c.rect(260, 144, 22, 80, stroke=0, fill=1)
    if defect == "below":
        c.rect(55, 135, 19, 7, stroke=0, fill=1)
    if defect == "obstacle":
        # Between the end of the original last row and the proposed right edge.
        c.rect(137, 149, 18, 15, stroke=0, fill=1)
    c.setStrokeColorRGB(0.125, 0.5, 0.625)
    c.line(LEFT, 100, 372, 100)
    c.setFillColorRGB(0.125, 0.125, 0.125)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(LEFT, 52, FOOTER)
    c.showPage()
    c.save()
    return buffer.getvalue()


def selection(session, lines=ORIGINAL, result=None):
    words = session.render(0, 1)[0]["words"]
    assert [w[4] for w in words] == " ".join((*lines, FOOTER)).split()
    paragraph = words[: -len(FOOTER.split())]
    if result is not None:
        assert result["selection"] == paragraph
    return [w[:4] for w in paragraph]


def edit(session, action="replace", **options):
    return session.edit(action, 0, Event(), lambda *_: None, **options)


def independent(data):
    page = PdfReader(BytesIO(data), strict=True).pages[0]
    runs = []

    def visit(text, matrix, tm, font, size):
        if text.strip():
            runs.append((text.strip(), font["/BaseFont"], round(size, 4)))

    words = page.extract_text(visitor_text=visit).split()
    origins = []
    with pdfium.PdfDocument(data) as doc:
        assert len(doc) == 1
        native = doc[0]
        pixels = native.render(scale=2).to_pil().convert("RGB")
        text = native.get_textpage()
        for i in range(text.count_chars()):
            character = chr(pdfium.raw.FPDFText_GetUnicode(text, i))
            if character.isspace():
                continue
            x, y = c_double(), c_double()
            assert pdfium.raw.FPDFText_GetCharOrigin(text, i, x, y)
            origins.append((character, x.value, y.value))
    return (page.rotation, list(page.mediabox), words, runs), pixels, origins


def compare(reference, saved):
    expected, before, old = independent(reference)
    actual, after, new = independent(saved)
    assert expected == actual
    assert before.size == after.size
    assert ImageChops.difference(before, after).getbbox() is None
    assert [g[0] for g in old] == [g[0] for g in new]
    for a, b in zip(old, new, strict=True):
        assert a[1:] == pytest.approx(b[1:], abs=0.002)


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("face", ["Courier", "Helvetica"])
def test_expansion_matches_three_independently_set_lines(tmp_path, angle, face):
    def width(line):
        return stringWidth(line, face, SIZE)

    # Prove the fixed reference wraps greedily at the longest *original* line.
    bound = width(ORIGINAL[1])
    assert max(map(width, EXPANDED)) <= bound
    assert width(EXPANDED[-1]) > width(ORIGINAL[-1])
    for line, following in zip(EXPANDED[:-1], EXPANDED[1:], strict=True):
        assert width(f"{line} {following.split()[0]}") > bound
    source, saved = tmp_path / "source.pdf", tmp_path / "saved.pdf"
    original = proof(face=face, angle=angle)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        before = session.state()
        boxes = selection(session)
        info = session.text_info(0, boxes, Event())
        assert info["reflow"] is True and info["text"] == " ".join(ORIGINAL)
        assert info["size"] == pytest.approx(SIZE)
        value = " ".join(EXPANDED)
        meta, image = session.text_preview(0, boxes, value, Event())
        assert (meta["width"], meta["height"]) == (image.width, image.height)
        assert meta["size"] == pytest.approx(SIZE) and image.width > 0
        assert session.state() == before and not session.journal.scan()
        assert selection(session) == boxes
        state = edit(session, rects=boxes, value=value)
        assert state["dirty"] and state["undo"]
        selection(session, EXPANDED, state)
        assert not session.save(saved, Event())["dirty"]
    assert source.read_bytes() == original
    compare(proof(EXPANDED, face=face, angle=angle), saved.read_bytes())


@pytest.mark.parametrize("replacement", [SHORT, (ORIGINAL[1], "Keep a copy.")])
def test_two_lines_with_unused_tail_or_exact_width(tmp_path, replacement):
    source, saved = tmp_path / "source.pdf", tmp_path / "saved.pdf"
    original = proof(ORIGINAL[:2])
    source.write_bytes(original)
    with closing(Session(source)) as session:
        state = edit(session, rects=selection(session, ORIGINAL[:2]), value=" ".join(replacement))
        selection(session, replacement, state)
        session.save(saved, Event())
    compare(proof(replacement), saved.read_bytes())
    assert source.read_bytes() == original


@pytest.mark.parametrize("alignment", ["left", "center", "right"])
def test_recovered_reflow_is_one_undo_step_and_restores_all_rows(tmp_path, alignment):
    source = tmp_path / "source.pdf"
    original = proof(angle=90)
    source.write_bytes(original)
    replacement = proof(SHORT, angle=90, align=alignment)
    with closing(Session(source)) as session:
        edit(session, rects=selection(session), value=SHORT[0], alignment=alignment)
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        assert session.recover(entry["id"], Event())["dirty"]
        for action, reference in (
            ("recovered", replacement),
            ("undo", original),
            ("redo", replacement),
        ):
            if action != "recovered":
                state = edit(session, action)
                assert state["undo"] == (action == "redo")
                assert state["redo"] == (action == "undo")
            saved = tmp_path / f"{action}.pdf"
            session.save(saved, Event())
            compare(reference, saved.read_bytes())
            assert source.read_bytes() == original


@pytest.mark.parametrize(
    "defect",
    ["face", "size", "colour", "tracking", "indent", "leading", "split", "start", "end", "skip"],
)
def test_decline_misaligned_mixed_or_incomplete_rows(tmp_path, defect):
    source = tmp_path / "source.pdf"
    original = proof(defect=defect)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        before = session.state()
        boxes = selection(session)
        if defect == "start":
            boxes = boxes[1:]
        elif defect == "end":
            boxes = boxes[:-1]
        elif defect == "skip":
            boxes = boxes[: len(ORIGINAL[0].split())] + boxes[-len(ORIGINAL[2].split()) :]
        with pytest.raises(ValueError):
            session.text_info(0, boxes, Event())
        with pytest.raises(ValueError):
            edit(session, rects=boxes, value=SHORT[0])
        assert session.state() == before and not session.journal.scan()
        selection(session)
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    ("defect", "value"),
    [
        ("obstacle", " ".join(EXPANDED)),
        (None, " ".join((*EXPANDED, "Tomorrow is another day."))),
        (None, "A" * 24),
        (None, "Very  uneven spacing."),
        (None, "Hard\nbreak."),
    ],
)
def test_refused_preview_and_edit_preserve_page_and_history(tmp_path, defect, value):
    source, saved = tmp_path / "source.pdf", tmp_path / "unchanged.pdf"
    original = proof(defect=defect)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        before = session.state()
        boxes = selection(session)
        with pytest.raises(ValueError):
            session.text_preview(0, boxes, value, Event())
        with pytest.raises(ValueError):
            edit(session, rects=boxes, value=value)
        assert session.state() == before and not session.journal.scan()
        session.save(saved, Event())
    compare(original, saved.read_bytes())
    assert source.read_bytes() == original


def test_stale_boxes_and_failed_replacement_do_not_consume_redo(tmp_path):
    source, saved = tmp_path / "source.pdf", tmp_path / "redone.pdf"
    original = proof()
    source.write_bytes(original)
    with closing(Session(source)) as session:
        boxes = selection(session)
        edit(session, rects=boxes, value=" ".join(EXPANDED))
        changed = session.state()
        with pytest.raises(ValueError):
            edit(session, rects=boxes, value=SHORT[0])
        assert session.state() == changed
        selection(session, EXPANDED)
        undone = edit(session, "undo")
        assert undone["redo"] and not undone["dirty"]
        with pytest.raises(ValueError):
            edit(
                session,
                rects=selection(session),
                value="This paragraph will not fit. " * 5 + "End.",
            )
        assert session.state() == undone
        assert not edit(session, "redo")["redo"]
        session.save(saved, Event())
    compare(proof(EXPANDED), saved.read_bytes())
    assert source.read_bytes() == original


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("alignment", ["center", "right"])
@pytest.mark.parametrize("lines", [ORIGINAL, SHORT, EXPANDED])
@pytest.mark.parametrize("face", ["Courier", "Helvetica"])
def test_alignment_against_absolute_origins(tmp_path, angle, alignment, lines, face):
    source = tmp_path / "source.pdf"
    saved = tmp_path / "saved.pdf"
    original = proof(angle=angle, face=face)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        boxes = selection(session)
        options = dict(rects=boxes, value=" ".join(lines), alignment=alignment)
        meta, _ = session.text_preview(0, cancel=Event(), **options)
        assert meta["alignment"] == alignment and meta["lines"] == len(lines)
        assert selection(session) == boxes and not session.journal.scan()
        state = edit(session, **options)
        selection(session, lines, state)
        edit(session, "undo")
        assert selection(session) == boxes
        edit(session, "redo")
        session.save(saved, Event())
    assert source.read_bytes() == original
    compare(proof(lines, angle=angle, align=alignment, face=face), saved.read_bytes())


@pytest.mark.parametrize("alignment", ["justify", 1, "right"])
def test_invalid_or_ineffective_alignment_preserves_document(tmp_path, alignment):
    lines = ("First row", "Other row")
    source = tmp_path / "original.pdf"
    original = proof(lines)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        options = dict(rects=selection(session, lines), value=" ".join(lines), alignment=alignment)
        before = session.state()
        message = "already fill" if alignment == "right" else "alignment"
        with pytest.raises(ValueError, match=message):
            session.text_preview(0, cancel=Event(), **options)
        with pytest.raises(ValueError, match=message):
            edit(session, **options)
        assert session.state() == before and not session.journal.scan()
    assert source.read_bytes() == original


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("face", ["Courier", "Helvetica"])
@pytest.mark.parametrize("initial,other", [("center", "right"), ("right", "center")])
def test_realignment_and_reopen(tmp_path, angle, face, initial, other):
    def layout(lines, align):
        return proof(lines, angle=angle, face=face, align=align)

    source = tmp_path / "source.pdf"
    original = layout(ORIGINAL, initial)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        boxes = selection(session)
        assert session.text_info(0, boxes, Event())["alignment"] == initial
        value = " ".join(ORIGINAL)
        edit(session, rects=boxes, value=value, alignment=other)
        first = tmp_path / "first.pdf"
        session.save(first, Event())
    compare(layout(ORIGINAL, other), first.read_bytes())
    with closing(Session(first)) as session:
        boxes = selection(session)
        assert session.text_info(0, boxes, Event())["alignment"] == other
        edit(session, rects=boxes, value=value, alignment="left")
        assert session.text_info(0, selection(session), Event())["alignment"] == "left"
        second = tmp_path / "second.pdf"
        session.save(second, Event())
    compare(layout(ORIGINAL, "left"), second.read_bytes())
    with closing(Session(source)) as session:
        options = dict(rects=selection(session), value=" ".join(EXPANDED))
        meta, _ = session.text_preview(0, cancel=Event(), **options)
        assert meta["alignment"] == initial
        edit(session, **options)
        third = tmp_path / "third.pdf"
        session.save(third, Event())
    compare(layout(EXPANDED, initial), third.read_bytes())
    assert source.read_bytes() == original


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("leading", [18, 26.5, 31])
@pytest.mark.parametrize("face", ["Helvetica", "Courier"])
def test_leading_and_replay(tmp_path, angle, leading, face):
    source = tmp_path / "source.pdf"
    original = proof(angle=angle, face=face)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        boxes = selection(session)
        assert session.text_info(0, boxes, Event())["leading"] == pytest.approx(24)
        options = dict(rects=boxes, value=" ".join(ORIGINAL), leading=leading)
        preview, _ = session.text_preview(0, cancel=Event(), **options)
        assert preview["leading"] == leading and not session.journal.scan()
        state = edit(session, **options)
        boxes = selection(session, ORIGINAL, state)
        assert session.text_info(0, boxes, Event())["leading"] == pytest.approx(leading)
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], Event())
        edit(session, "undo")
        selection(session)
        edit(session, "redo")
        output = tmp_path / "result.pdf"
        session.save(output, Event())
    compare(proof(angle=angle, face=face, leading=leading), output.read_bytes())
    assert source.read_bytes() == original


@pytest.mark.parametrize("leading", [14, 32, True, "19", float("nan"), float("inf"), 31])
def test_bad_height_or_artwork_collision(tmp_path, leading):
    source = tmp_path / "source.pdf"
    original = proof(defect="below")
    source.write_bytes(original)
    with closing(Session(source)) as session:
        options = dict(rects=selection(session), value=" ".join(ORIGINAL), leading=leading)
        message = "artwork" if leading == 31 else "line height"
        with pytest.raises(ValueError, match=message):
            session.text_preview(0, cancel=Event(), **options)
        with pytest.raises(ValueError, match=message):
            edit(session, **options)
        assert not session.state()["dirty"] and not session.journal.scan()
    assert source.read_bytes() == original


def test_taller_two_line_replacement_can_use_previous_third_row(tmp_path):
    source = tmp_path / "original.pdf"
    source.write_bytes(proof(leading=16))
    lines = (ORIGINAL[1], "Keep a copy.")
    with closing(Session(source)) as session:
        boxes = selection(session)
        options = dict(rects=boxes, leading=31, alignment="right")
        with pytest.raises(ValueError, match="two output lines"):
            session.text_preview(0, value=SHORT[0], cancel=Event(), **options)
        edit(session, value=" ".join(lines), **options)
        saved = tmp_path / "two-lines.pdf"
        session.save(saved, Event())
    compare(proof(lines, leading=31, align="right"), saved.read_bytes())


def test_packaged_alignment_reference(tmp_path):
    from benchmarks.reflow import REVISED, sheet

    source = tmp_path / "Packet.pdf"
    saved = tmp_path / "Combined.pdf"
    source.write_bytes(sheet())
    with closing(Session(source)) as session:
        words = session.render(0, 1)[0]["words"]
        start = next(i for i, w in enumerate(words) if w[4] == "Check")
        boxes = [w[:4] for w in words[start : start + len(" ".join(ORIGINAL).split())]]
        assert session.text_info(0, boxes, Event())["leading"] == 24
        state = edit(session, rects=boxes, value=" ".join(REVISED), alignment="center", leading=27)
        info = session.text_info(0, [w[:4] for w in state["selection"]], Event())
        assert (info["alignment"], info["leading"]) == ("center", 27)
        session.save(saved, Event())
    compare(sheet(revised=True, centered=True, leading=27), saved.read_bytes())


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("align", ["left", "center", "right"])
def test_embedded_paragraph(tmp_path, angle, align):
    from tests.test_text_edge import subset, vera

    vera(tmp_path / "register.pdf", "Register")
    src, out = tmp_path / "vera.pdf", tmp_path / "revised.pdf"
    face = "TextEdgeVera"
    src.write_bytes(proof(face=face, angle=angle))
    revised = ("Check the tide before", "sunrise.")
    value = " ".join(revised)
    with closing(Session(src)) as s:
        font = s.doc.extract_font(subset(s.doc[0]))[3]
        boxes = selection(s)
        assert "embedded" in s.text_info(0, boxes, Event())["note"]
        with pytest.raises(ValueError, match="missing"):
            edit(s, rects=boxes, value="Check the café")
        assert not s.state()["dirty"]
        meta, _ = s.text_preview(0, boxes, value, Event(), alignment=align, leading=26)
        assert meta["lines"] == 2 and not s.state()["dirty"]
        edit(s, rects=boxes, value=value, alignment=align, leading=26)
    with closing(Session(src)) as s:
        (record,) = s.journal.scan()
        s.recover(record["id"], Event())
        edit(s, "undo")
        selection(s)
        edit(s, "redo")
        s.save(out, Event())
    with closing(Session(out)) as s:
        selection(s, revised)
        assert s.doc.extract_font(subset(s.doc[0]))[3] == font
    compare(proof(revised, face=face, angle=angle, align=align, leading=26), out.read_bytes())


def test_embedded_accent_moves_between_lines(tmp_path):
    from tests.test_text_edge import vera

    vera(tmp_path / "register.pdf", "Register")
    face = "TextEdgeVera"
    src, out = tmp_path / "accent.pdf", tmp_path / "saved.pdf"
    original = ("Check the café.", ORIGINAL[1], ORIGINAL[2])
    revised = ("Record the tide at the", "café.")
    width = max(stringWidth(row, face, SIZE) for row in original)
    assert stringWidth(revised[0], face, SIZE) <= width < stringWidth(" ".join(revised), face, SIZE)
    src.write_bytes(proof(original, face=face))
    with closing(Session(src)) as s:
        edit(s, rects=selection(s, original), value=" ".join(revised))
        s.save(out, Event())
    compare(proof(revised, face=face), out.read_bytes())
