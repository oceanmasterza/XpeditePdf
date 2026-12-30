"""Markdown is generated from the visible layout, never from hidden PDF payloads."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from core.creation import create
from core.engine import Session
from core.export import execute
from core.markdown_export import write_markdown
from tests.test_table_cells import invoice
from tests.test_word_grid import _objects, _sheet


def render(doc, first=0, last=None):
    last = len(doc) if last is None else last
    output = BytesIO()
    progress = []
    write_markdown(doc, output, first, last, Event(), lambda *args: progress.append(args))
    assert progress == sorted(set(progress))
    assert progress[-1] == (last - first, last - first)
    return output.getvalue().decode("utf-8")


def _brief():
    stream = BytesIO()
    page = Canvas(stream, invariant=True)
    page.setAuthor("Private metadata")
    page.setFont("Helvetica-Bold", 24)
    page.drawString(40, 730, "Café inspection")
    page.setFont("Helvetica-Bold", 16)
    page.drawString(40, 690, "Repairs")
    page.setFont("Helvetica", 11)
    page.drawString(40, 660, "• First")
    page.drawString(40, 635, "• Second")
    text = page.beginText(40, 590)
    for font, phrase in [
        ("Helvetica", "Check "),
        ("Helvetica-Bold", "bolts "),
        ("Helvetica-Oblique", "today"),
        ("Helvetica", "."),
    ]:
        text.setFont(font, 11)
        text.textOut(phrase)
    page.drawText(text)
    page.setFont("Helvetica", 11)
    page.drawString(40, 550, "Visit https://example.org/a?b=1&c=2 now.")
    page.linkURL("https://hidden.invalid/secret", (40, 545, 260, 565))
    page.showPage()
    page.save()
    return stream.getvalue()


def test_visible_text_and_link_only(tmp_path):
    source = tmp_path / "Private source.pdf"
    source.write_bytes(_brief())
    raw = source.read_bytes()
    target = tmp_path / "Review.md"
    with closing(Session(source)) as session:
        state = session.state()
        assert execute(
            "export",
            session,
            Event(),
            lambda *_: None,
            path=target,
            fmt="md",
            first=0,
            last=1,
        ) == {"pages": 1}
        assert session.state() == state and not session.doc.is_dirty
    assert source.read_bytes() == raw
    assert target.read_bytes().decode("utf-8") == (
        "# Café inspection\n\n## Repairs\n\n- First\n- Second\n\n"
        "Check **bolts** *today*.\n\nVisit <https://example.org/a?b=1&c=2> now.\n"
    )


def test_literal_syntax_cannot_create_embedded_assets_or_raw_html():
    with pdf.open() as doc:
        page = doc.new_page()
        for i, text in enumerate(
            [
                "# raw *italic* _extra_",
                "![asset](file:///private)",
                "<img src=x> &lt;tag&gt;",
                "[click](javascript:alert(1))",
                "12. Record",
                "---",
            ]
        ):
            page.insert_text((32, 45 + 24 * i), text)
        result = render(doc)
    assert r"\# raw \*italic\* \_extra\_" in result
    assert r"\!\[asset\](file\:///private)" in result
    assert r"\<img src=x\> \&lt;tag\&gt;" in result
    assert r"\[click\](javascript:alert(1))" in result
    assert r"12\. Record" in result and r"\---" in result


@pytest.mark.parametrize("marker", [".", ")"])
def test_ordered_list_across_baselines_and_blocks(marker):
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 60), f"Tasks\n3{marker} Check\nall bolts\n4{marker} Repair")
        page.insert_text((40, 150), f"5{marker} Return")
        result = render(doc)
    assert result == f"Tasks\n\n3{marker} Check all bolts\n4{marker} Repair\n5{marker} Return\n"


def test_do_not_renumber_unrelated_values():
    with pdf.open() as doc:
        doc.new_page().insert_text((40, 60), "1. Record\n3. Check\n4. Return")
        result = render(doc)
    assert result == "1\\. Record\n\n3\\. Check\n\n4\\. Return\n"


def test_only_whole_unambiguous_addresses_generate_links():
    stream = BytesIO()
    canvas = Canvas(stream, invariant=True)
    text = canvas.beginText(32, 720)
    text.textOut("https://part.example")
    text.setFont("Helvetica-Bold", 12)
    text.textOut(".invalid")
    canvas.drawText(text)
    canvas.drawString(32, 680, "https://one.example@two.example")
    canvas.drawString(32, 640, "http://complete.example/report.pdf.")
    canvas.showPage()
    canvas.save()
    with pdf.open(stream=stream.getvalue()) as doc:
        result = render(doc)
    assert "<https://" not in result
    assert r"http\://complete.example/report.pdf." in result


@pytest.mark.parametrize("suffix", ["", ".", "?q=11.", "?q=11!"])
def test_complete_printed_address_keeps_its_exact_ending(tmp_path, suffix):
    url = "https://example.invalid/report" + suffix
    source = tmp_path / "Reference.md"
    source.write_text(f"[ref]({url}).", encoding="utf8")
    target = source.with_suffix(".pdf")
    create(target, Event(), lambda *_: None, markdown=source)
    with pdf.open(target) as doc:
        assert render(doc) == f"ref <{url}>.\n"


def test_wrapped_address_must_not_link_to_a_prefix(tmp_path):
    url = "https://example.invalid/" + "abcdefghij" * 14
    source = tmp_path / "Reference.md"
    source.write_text(f"[ref]({url})", encoding="utf8")
    target = source.with_suffix(".pdf")
    create(target, Event(), lambda *_: None, markdown=source)
    with pdf.open(target) as doc:
        assert len(doc[0].get_links()) > 1
        result = render(doc)
    assert "<https:" not in result
    assert result.replace(" ", "").replace("\\", "").strip() == "ref" + url


def test_ambiguous_unlinked_endings_are_literal():
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 60), "Visit https://example.org/?q=11. Next")
        page.insert_text((40, 100), "https://example.org/path\ncontinued")
        result = render(doc)
    assert r"https\://example.org/?q=11. Next" in result
    assert r"https\://example.org/path continued" in result


def test_matching_uri_elsewhere_on_page_cannot_vouch_for_printed_prefix():
    url = "https://example.org/path"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 60), url)
        width = pdf.get_text_length(url)
        for y, uri in [(60, url + "/hidden"), (95, url)]:
            page.insert_link(
                {"kind": pdf.LINK_URI, "from": pdf.Rect(40, y - 11, 40 + width, y + 2), "uri": uri}
            )
        with pdf.open(stream=doc.tobytes()) as saved:
            assert render(saved) == "https\\://example.org/path\n"


def test_code_preserves_indentation_and_cannot_end_its_own_fence():
    ticks = chr(96) * 3
    body = f"for item in values:\n    print(item)\n{ticks}\n<img src=x>"
    with pdf.open() as doc:
        doc.new_page().insert_text((40, 60), body, fontname="cour", fontsize=10)
        result = render(doc)
    fence = chr(96) * 4
    assert result == f"{fence}\n{body}\n{fence}\n"


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_table_keeps_order_and_does_not_change_objects(tmp_path, rotation):
    source = tmp_path / "grid.pdf"
    source.write_bytes(_sheet(rotation))
    with closing(Session(source)) as session:
        original = _objects(session.doc)
        before = session.state()
        assert render(session.doc) == (
            "Outside\n\n| R0C0 | R0C1 | R0C2 |\n| --- | --- | --- |\n"
            "| R1C0 | R1C1 | R1C2 |\n| R2C0 | R2C1 | R2C2 |\n"
        )
        # PyMuPDF temporarily writes Rotate while extracting rotated text.
        # Check the restored objects and the application's actual edit state.
        assert _objects(session.doc) == original and session.state() == before


def test_literal_pipe_multiline_and_empty_cell():
    rows = [["Code", "Note", "Amount"], ["X|Y", "Left\nRight", ""], ["004", "<br>", "-2"]]
    with pdf.open(stream=invoice(rows=rows)) as doc:
        result = render(doc)
    assert r"| X\|Y | Left Right |  |" in result
    assert r"| 004 | \<br\> | -2 |" in result


def test_page_range_excludes_unrequested_content_and_marks_pictures():
    data = BytesIO()
    with Image.new("RGB", (15, 15), "red") as red:
        red.save(data, format="PNG")
    with pdf.open() as doc:
        doc.new_page().insert_text((42, 45), "Earlier")
        doc.new_page().insert_text((42, 45), "First")
        doc.new_page().insert_image((40, 50, 110, 120), stream=data.getvalue())
        doc.new_page().insert_text((42, 45), "Final")
        doc.new_page().insert_text((42, 45), "Later")
        assert render(doc, 1, 4) == "First\n\n---\n\n*Image omitted.*\n\n---\n\nFinal\n"
        with pytest.raises(ValueError, match="No visible text"):
            render(doc, 2, 3)


@pytest.mark.parametrize("mode", ["hidden", "white", "covered"])
def test_unsafe_later_page_aborts_the_whole_export(tmp_path, mode):
    path, target = tmp_path / "Source.pdf", tmp_path / "Output.md"
    with pdf.open() as doc:
        doc.new_page().insert_text((40, 45), "First page")
        page = doc.new_page()
        page.insert_text(
            (40, 45),
            "Private",
            render_mode=3 if mode == "hidden" else 0,
            color=(1, 1, 1) if mode == "white" else (0, 0, 0),
        )
        if mode == "covered":
            page.draw_rect((30, 20, 110, 60), fill=(0, 0, 0))
        doc.save(path)
    with closing(Session(path)) as session, pytest.raises(ValueError, match="Page 2") as error:
        execute("export", session, Event(), lambda *_: None, path=target, fmt="md", first=0, last=2)
    assert "Private" not in str(error.value) and "Word" not in str(error.value)
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))


def test_cancellation_verification_and_no_replace(session, tmp_path):
    target = tmp_path / "out.md"
    cancel = Event()
    options = dict(path=target, fmt="md", first=0, last=3)
    with pytest.raises(InterruptedError):
        execute("export", session, cancel, lambda *_: cancel.set(), **options)
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))
    target.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        execute("export", session, Event(), lambda *_: None, **options)
    assert target.read_bytes() == b"existing"

    class Broken(BytesIO):
        def read(self, n):
            return super().read(n).replace(b"report", b"broken")

    with pytest.raises(ValueError, match="verification"):
        write_markdown(session.doc, Broken(), 0, 1, Event(), lambda *_: None)
