"""Ink overhang and stream ownership checks for both kinds of direct editing."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session


def slanted(kind, lines=("Ship proo.", "today.")):
    buffer = BytesIO()
    face, size = "Helvetica-Oblique", 24
    # Final period and f advance equally. Only the f overhangs the margin.
    x = 36 + stringWidth(lines[0], face, size) + 0.45
    c = Canvas(buffer, pagesize=(x if kind == "edge" else 252, 180), invariant=True)
    c.setFont(face, size)
    for y, line in zip((121, 82), lines, strict=True):
        c.drawString(36, y, line)
    if kind == "label":
        c.setFillColorRGB(0.8, 0, 0)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(x, 132, "H")
    if kind == "badge":
        c.setFillColorRGB(1, 0, 0)
        c.rect(x, 116, 16, 29, stroke=0, fill=1)
    c.showPage()
    c.save()
    if kind != "metadata":
        return buffer.getvalue()
    with pdf.open(stream=buffer.getvalue()) as doc:
        stream = doc[0].get_contents()[0]
        md = doc.get_new_xref()
        doc.update_object(md, "<< /Type /Metadata /Subtype /XML >>")
        doc.update_stream(md, b"<metadata>Artwork attribution</metadata>")
        doc.xref_set_key(stream, "Metadata", f"{md} 0 R")
        return doc.tobytes()


@pytest.mark.parametrize("lines", [1, 2])
@pytest.mark.parametrize("kind", ["edge", "badge", "label", "metadata", "plain"])
def test_glyph_overhang_and_stream_metadata(tmp_path, kind, lines):
    original = slanted(kind)
    source = tmp_path / "original.pdf"
    source.write_bytes(original)
    with closing(Session(source)) as session:
        words = session.render(0, 1)[0]["words"]
        rects = [word[:4] for word in [w for w in words if w[4] != "H"][: 1 + lines]]
        value = "Ship proof" if lines == 1 else "Ship proof today."
        if kind == "plain":
            session.text_preview(0, rects, value, Event())
            session.edit("replace", 0, Event(), lambda *_: None, rects=rects, value=value)
            assert "Ship proof today." == " ".join(w[4] for w in session.render(0, 1)[0]["words"])
        else:
            state = session.state()
            with pytest.raises(ValueError, match="metadata|crop|artwork|overlap"):
                session.text_preview(0, rects, value, Event())
            with pytest.raises(ValueError, match="metadata|crop|artwork|overlap"):
                session.edit("replace", 0, Event(), lambda *_: None, rects=rects, value=value)
            assert session.state() == state and not session.journal.scan()
    assert source.read_bytes() == original


def test_accent_is_above_central_ink_strip(tmp_path):
    source = tmp_path / "accent.pdf"
    original = slanted("plain", lines=("COTE", "due."))
    source.write_bytes(original)
    with closing(Session(source)) as session:
        boxes = [w[:4] for w in session.render(0, 1)[0]["words"]]
        value = "CÔTE due."
        session.text_preview(0, boxes, value, Event())
        session.edit("replace", 0, Event(), lambda *_: None, rects=boxes, value=value)
        assert [w[4] for w in session.render(0, 1)[0]["words"]] == value.split()
    assert source.read_bytes() == original


def test_neighbour_italic_ink_crosses_incoming_paragraph(tmp_path):
    data = BytesIO()
    c = Canvas(data, pagesize=(252, 180), invariant=True)
    c.setFont("Helvetica", 24)
    c.drawString(36, 121, "7 logs.")
    c.drawString(36, 82, "Wastewater.")
    # The advance falls short of the paragraph, but f's ink crosses its edge.
    face = "Helvetica-Oblique"
    c.setFont(face, 24)
    c.setFillColorRGB(0.8, 0, 0)
    c.drawString(36 - 0.45 - stringWidth("f", face, 24), 116, "f")
    c.showPage()
    c.save()
    source = tmp_path / "side.pdf"
    source.write_bytes(data.getvalue())
    with closing(Session(source)) as session:
        boxes = [w[:4] for w in session.render(0, 1)[0]["words"] if w[4] != "f"]
        state = session.state()
        with pytest.raises(ValueError, match="text|overlap"):
            session.text_preview(0, boxes, "M logs. Wastewater.", Event())
        with pytest.raises(ValueError, match="text|overlap"):
            session.edit(
                "replace", 0, Event(), lambda *_: None, rects=boxes, value="M logs. Wastewater."
            )
        assert session.state() == state and not session.journal.scan()
    assert source.read_bytes() == data.getvalue()


def test_reject_collision_between_tightly_spaced_lines(tmp_path):
    data = BytesIO()
    c = Canvas(data, pagesize=(210, 120), invariant=True)
    c.setFont("Helvetica-Bold", 24)
    c.drawString(20, 64, "Sample")
    c.drawString(20, 38.5, "Field")
    c.showPage()
    c.save()
    source = tmp_path / "tight.pdf"
    source.write_bytes(data.getvalue())
    with closing(Session(source)) as session:
        boxes = [w[:4] for w in session.render(0, 1)[0]["words"]]
        state = session.state()
        with pytest.raises(ValueError, match="overlap"):
            session.text_preview(0, boxes, "garde Été", Event())
        with pytest.raises(ValueError, match="overlap"):
            session.edit("replace", 0, Event(), lambda *_: None, rects=boxes, value="garde Été")
        assert session.state() == state and not session.journal.scan()
    assert source.read_bytes() == data.getvalue()


def test_cancel_after_candidate_restores_prior_history_and_source(tmp_path, monkeypatch):
    source = tmp_path / "cancelled.pdf"
    original = slanted("plain")
    source.write_bytes(original)
    with closing(Session(source)) as session:
        selected = [w[:4] for w in session.render(0, 1)[0]["words"]]
        value = "Ship proof today."
        session.edit("replace", 0, Event(), lambda *_: None, rects=selected, value=value)
        state = session.edit("undo", 0, Event(), lambda *_: None)
        assert state["redo"]
        apply = session._apply

        def after_apply(document, operation, signal):
            apply(document, operation, signal)
            assert "proof" in document[0].get_text()
            signal.set()

        with monkeypatch.context() as controller:
            controller.setattr(session, "_apply", after_apply)
            with pytest.raises(InterruptedError):
                session.text_preview(0, selected, value, Event())
            with pytest.raises(InterruptedError):
                session.edit("replace", 0, Event(), lambda *_: None, rects=selected, value=value)
        assert session.state() == state and not session.journal.scan()
        assert session.edit("redo", 0, Event(), lambda *_: None)["dirty"]
        assert [w[4] for w in session.render(0, 1)[0]["words"]] == value.split()
    assert source.read_bytes() == original


@pytest.mark.parametrize("count", [1, 3, 20])
def test_dense_middle_rows_preserve_exact_glyph_ranges(count):
    from benchmarks.paragraph_selection import fixture
    from core import reflow, typography

    data, lines = fixture()
    with pdf.open(stream=data) as doc:
        page = doc[0]
        groups = reflow.rows([word[:4] for word in page.get_text("words")])
        selected = typography.select_lines(page, groups[15 : 15 + count], Event())
        assert [line.text for line in selected] == lines[15 : 15 + count]
        start = sum(map(len, lines[:15]))
        assert selected[0].first == start
        assert selected[-1].last == start + sum(map(len, lines[15 : 15 + count]))


@pytest.mark.parametrize("kind", ["annotation", "field"])
@pytest.mark.parametrize("overlap", [True, False])
def test_direct_edit_near_opaque_object(tmp_path, kind, overlap):
    source = tmp_path / "covered.pdf"
    with pdf.open(stream=slanted("plain"), filetype="pdf") as doc:
        page = doc[0]
        x = 42 if overlap else 180
        area = pdf.Rect(x, 38, x + 50, 66)
        if kind == "annotation":
            mark = page.add_rect_annot(area)
            mark.set_colors(fill=(1, 1, 1))
            mark.update()
        else:
            widget = pdf.Widget()
            widget.field_type = pdf.PDF_WIDGET_TYPE_TEXT
            widget.field_name = "Destination"
            widget.rect = area
            widget.fill_color = (1, 1, 1)
            page.add_widget(widget)
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        boxes = [w[:4] for w in session.render(0, 1)[0]["words"][:2]]
        value = "Ship plan."
        if overlap or kind == "field":
            reason = "Forms or signature" if kind == "field" else "covered"
            before = session.state()
            with pytest.raises(ValueError, match=reason):
                session.text_preview(0, boxes, value, Event())
            with pytest.raises(ValueError, match=reason):
                session.edit("replace", 0, Event(), lambda *_: None, rects=boxes, value=value)
            assert session.state() == before and not session.journal.scan()
        else:
            session.text_preview(0, boxes, value, Event())
            session.edit("replace", 0, Event(), lambda *_: None, rects=boxes, value=value)
            assert "plan." in [w[4] for w in session.render(0, 1)[0]["words"]]
    assert source.read_bytes() == original


@pytest.mark.parametrize("failure", ["crop", "collision"])
def test_line_height_refuses_clipping_and_ink_collisions(tmp_path, failure):
    buffer = BytesIO()
    c = Canvas(buffer, pagesize=(210, 120), invariant=True)
    c.setFont("Helvetica-Bold", 24)
    c.drawString(20, 56, "Sample")
    c.drawString(20, 25, "Field")
    c.showPage()
    c.save()
    source = tmp_path / "source.pdf"
    source.write_bytes(buffer.getvalue())
    with closing(Session(source)) as session:
        boxes = [w[:4] for w in session.render(0, 1)[0]["words"]]
        options = dict(rects=boxes, value="garde Été")
        session.text_preview(0, cancel=Event(), **options)
        state = session.state()
        if failure == "crop":
            options.update(leading=54, value="Sample Field")
            message = "beyond the page"
        else:
            options.update(leading=25.5)
            message = "overlap"
        with pytest.raises(ValueError, match=message):
            session.text_preview(0, cancel=Event(), **options)
        with pytest.raises(ValueError, match=message):
            session.edit("replace", 0, Event(), lambda *_: None, **options)
        assert session.state() == state and not session.journal.scan()
    assert source.read_bytes() == buffer.getvalue()
