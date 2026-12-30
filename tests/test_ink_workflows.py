"""The same nonmarking PDF digits must stop all three visibility-sensitive jobs."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from reportlab.lib.colors import CMYKColorSep
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session
from core.read_aloud import read
from tests.test_docx_export import convert, paragraphs
from tests.test_table_export import choose, look, read_grid


def receipt(spot, angle):
    raw = BytesIO()
    c = Canvas(raw, pagesize=(260, 130), invariant=True)
    c.setLineWidth(0.6)
    c.grid([20, 130, 240], [110, 70, 30])
    c.setFont("Helvetica", 12)
    c.drawString(35, 84, "Ticket")
    c.drawString(145, 84, "Quantity")
    c.drawString(145, 42, "42")
    c.drawString(35, 42, "1234")
    if spot:
        c.setFillColor(CMYKColorSep(0, 0, 0, 1, spotName="None"))
    c.drawString(62, 42, "5678")
    c.showPage()
    c.save()
    with pdf.open(stream=raw.getvalue()) as doc:
        doc[0].set_rotation(angle)
        return doc.tobytes()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_nonprinting_digits_never_reach_outputs_or_voice(tmp_path, angle):
    path = tmp_path / "Receipt.pdf"
    book = tmp_path / "Receipt.xlsx"
    word = tmp_path / "Receipt.docx"
    data = receipt(True, angle)
    path.write_bytes(data)
    with closing(Session(path)) as session:
        with pytest.raises(ValueError, match="visible text"):
            look(session)
        with pytest.raises(ValueError, match="visible text"):
            choose(session, book, "0" * 64)
        with pytest.raises(ValueError, match="visibility"):
            read(session, Event(), index=0, revision=0)
        assert not session.state()["dirty"]
    with pytest.raises(ValueError, match="ink"):
        convert((path, word))
    assert path.read_bytes() == data
    assert not book.exists() and not word.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_identical_layout_with_visible_black_digits_stays_usable(tmp_path):
    path = tmp_path / "Receipt.pdf"
    book = tmp_path / "Receipt.xlsx"
    word = tmp_path / "Receipt.docx"
    data = receipt(False, 0)
    path.write_bytes(data)
    with closing(Session(path)) as session:
        preview, _ = look(session)
        choose(session, book, preview["tables"][0]["token"])
        assert read_grid(book)[1] == ["12345678", "42"]
        assert "12345678" in "".join(read(session, Event(), index=0, revision=0)["chunks"])
    convert((path, word))
    assert any("12345678" in value for value, _ in paragraphs(word))
    assert path.read_bytes() == data


@pytest.mark.parametrize("spot", [False, True])
def test_translation_keeps_source_with_page_specific_ink_warning(tmp_path, monkeypatch, spot):
    from contextlib import nullcontext

    from core import translation
    from core.export import execute
    from core.translation import report
    from core.translation.client import Translation

    class Echo:
        @staticmethod
        def translate(source, *, cancel):
            return Translation(source, ("Check translation.",))

    def echo(source, pair, *, cancel):
        return Echo.translate(source, cancel=cancel)

    monkeypatch.setattr(translation, "translate_checked", echo)
    monkeypatch.setattr(report, "TranslationSession", lambda _: nullcontext(Echo()))
    path = tmp_path / "Review.pdf"
    html = tmp_path / "Review.html"
    data = receipt(spot, 0)
    path.write_bytes(data)
    warning = "Page colours could hide text."
    with closing(Session(path)) as session:
        for selection in ("", "12345678"):
            answer = execute(
                "translate", session, Event(), None, index=0, text=selection, pair="en-es"
            )
            assert "12345678" in answer["source"]
            assert answer["warnings"][-1] == "Check translation."
            assert (warning in " ".join(answer["warnings"])) == spot
        execute("bilingual", session, Event(), None, first=0, last=1, path=html, pair="en-es")
    body = html.read_text(encoding="utf8")
    assert (warning in body) == spot
    assert "12345678" in body and "Check translation." in body
    assert path.read_bytes() == data


@pytest.mark.parametrize("fmt", ["jpeg", "png", "tiff"])
def test_detected_nonprinting_ink_does_not_become_raster_ink(tmp_path, fmt):
    from core.export import execute
    from core.translation.illustration import render

    data = receipt(True, 90)
    path = tmp_path / "Ticket.pdf"
    path.write_bytes(data)
    target = path.with_suffix("." + fmt)
    with closing(Session(path)) as session:
        meta, raw = session.render(0, 1)
        assert meta["ink_warning"] and raw
        assert "ink_warning" not in session.render(0, 1, thumbnail=True)[0]
        with pytest.raises(ValueError, match="nonprinting"):
            execute("export", session, Event(), None, fmt=fmt, first=0, last=1, path=target)
        with pytest.raises(ValueError, match="nonprinting"):
            render(session.doc[0], Event())
        with pytest.raises(ValueError, match="nonprinting"):
            session.render(0, 1, printing=True, preview=True)
    assert path.read_bytes() == data and not target.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("reverse", [False, True])
def test_detect_ink_on_later_sheet_before_first_frame(tmp_path, reverse):
    path = tmp_path / "Batch.pdf"
    with pdf.open() as mixed:
        for ink in (False, True, False):
            with pdf.open(stream=receipt(ink, 0)) as other:
                mixed.insert_pdf(other)
        mixed.save(path)
    with closing(Session(path)) as session:
        start, end = (2, 0) if reverse else (0, 2)
        assert "ink_warning" not in session.render(start, 1)[0]
        with pytest.raises(ValueError, match="Page 2 uses nonprinting"):
            session.render(start, 1, printing=True, print_through=end)
        assert session.render(start, 1, printing=True)[1]


def test_large_print_range_cancels_during_preflight():
    from core.ink import preflight_print

    cancel = Event()
    updates = []

    def stop(done, total):
        updates.append((done, total))
        cancel.set()

    with pdf.open() as doc:
        for _ in range(35):
            doc.new_page()
        with pytest.raises(InterruptedError):
            preflight_print(doc, 0, 34, cancel, stop)
    assert updates == [(1, 35)]
