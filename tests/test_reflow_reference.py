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


def proof(lines=ORIGINAL, *, face="Courier", angle=0, defect=None):
    """Absolute origins, independent text objects and an unchanged footer."""
    buffer = BytesIO()
    dimensions = (290, 420) if angle % 180 else (420, 290)
    c = Canvas(buffer, pagesize=dimensions, invariant=True)
    c.setPageRotation(angle)
    for i, text in enumerate(lines):
        problem = defect if i == 1 else None
        x = LEFT + (9 if problem == "indent" else 0)
        y = BASELINES[i] - (6 if problem == "leading" else 0)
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


def test_recovered_reflow_is_one_undo_step_and_restores_all_rows(tmp_path):
    source = tmp_path / "source.pdf"
    original = proof(angle=90)
    source.write_bytes(original)
    replacement = proof(SHORT, angle=90)
    with closing(Session(source)) as session:
        edit(session, rects=selection(session), value=SHORT[0])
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
