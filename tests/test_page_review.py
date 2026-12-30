"""Read-only review on small generated PDFs, including real working edits."""

import json
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw
from reportlab.pdfgen.canvas import Canvas

from core import page_review
from core.creation import create
from core.engine import Session
from core.page_review import review


def _read(session):
    result = review(session, Event(), None, revision=session.revision)
    assert json.loads(json.dumps(result)) == result
    assert result["total"] == len(session.doc) and result["revision"] == session.revision
    return result


def _page(doc, text=None):
    page = doc.new_page(width=320, height=440)
    if text:
        page.insert_text((42, 65), text, fontsize=16)
    return page


def _stream(doc, contents):
    ref = doc.get_new_xref()
    doc.update_object(ref, "<<>>")
    doc.update_stream(ref, contents)
    return ref


def test_reportlab_middle_sheet_with_text_setup_but_no_marks(tmp_path):
    path = tmp_path / "section break.pdf"
    canvas = Canvas(str(path), pagesize=(240, 300), invariant=True, pageCompression=1)
    for name in ("Opening", None, "Final"):
        if name:
            canvas.drawString(20, 250, name)
        canvas.showPage()
    canvas.save()
    with closing(Session(path)) as session:
        assert b"BT /F1 12 Tf" in session.doc[1].read_contents()
        assert _read(session) == dict(
            total=3, revision=0, rows=[[1, "empty", -1]], skipped=0, extra=0
        )
        assert not session.doc.is_dirty
    with closing(pdfium.PdfDocument(path)) as doc, closing(doc[1]) as sheet:
        with closing(sheet.get_textpage()) as text, closing(sheet.render()) as image:
            assert not text.count_chars()
            assert all(channel == (255, 255) for channel in image.to_pil().getextrema())


def test_short_empty_programs_require_balanced_nonpainting_commands(tmp_path):
    path = tmp_path / "programs.pdf"
    empty = [
        b"",
        b"   \r\n",
        b"% (Tj) inside a comment\n",
        b"q Q",
        b"q 1 0 0 1 0 0 cm Q",
        b"BT /helv 12 Tf 14.4 TL ET",
        b"q BT 0 Tc 12 Tw 20 40 Td T* ET Q",
    ]
    other = [
        b"q",
        b"Q",
        b"BT",
        b"ET",
        b"1 0 cm",
        b"BT /helv Tf ET",
        b"BT 3 4 Tr ET",
        b"BT /helv 12 Tf () Tj ET",
        b"BT 3 Tr /helv 12 Tf (Hidden) Tj ET",
        b"BT 7 Tr /helv 12 Tf (Clip) Tj ET",
        b"0 0 12 6 re W n",
        b"1 g 0 0 12 6 re f",
        b"BI /W 1 /H 1 /CS /G /BPC 8 ID \xff EI",
        b"q Q " * 52,
        b" " * 4097,
    ]
    with pdf.open() as doc:
        for program in empty + other:
            page = _page(doc)
            page.insert_font(fontname="helv")
            doc.xref_set_key(page.xref, "Contents", f"{_stream(doc, program)} 0 R")
        # A comment at the end of a stream cannot hide the next stream's mark.
        page = _page(doc)
        refs = [_stream(doc, b"% trailing comment"), _stream(doc, b"0 0 12 6 re f")]
        doc.xref_set_key(page.xref, "Contents", f"[{refs[0]} 0 R {refs[1]} 0 R]")
        doc.save(path)
    with closing(Session(path)) as session:
        assert _read(session)["rows"] == [[i, "empty", -1] for i in range(len(empty))]


def test_equal_programs_and_paint_keep_distinct_invisible_unicode_values(tmp_path, monkeypatch):
    path = tmp_path / "different text mappings.pdf"
    digits = "1991"
    with pdf.open() as doc:
        for digit in digits:
            page = _page(doc, "Payment")
            (ref,) = page.get_contents()
            doc.update_stream(
                ref, doc.xref_stream(ref) + b"BT 3 Tr /Number 12 Tf 20 120 Td (X) Tj ET"
            )
            cmap = (
                "/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
                "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def "
                "/CMapName /Adobe-Identity-UCS def /CMapType 2 def "
                "1 begincodespacerange <00> <FF> endcodespacerange "
                f"1 beginbfchar <58> <{ord(digit):04x}> endbfchar "
                "endcmap CMapName currentdict /CMap defineresource pop end end"
            )
            mapping = _stream(doc, cmap.encode("ascii"))
            font = doc.get_new_xref()
            doc.update_object(
                font,
                "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                f"/Encoding /WinAnsiEncoding /ToUnicode {mapping} 0 R >>",
            )
            resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
            doc.xref_set_key(resources, "Font/Number", f"{font} 0 R")
        doc.save(path)
    pixels = set()
    with closing(pdfium.PdfDocument(path)) as doc:
        for i, digit in enumerate(digits):
            with closing(doc[i]) as sheet, closing(sheet.get_textpage()) as text:
                assert digit in text.get_text_range()
                with closing(sheet.render()) as image:
                    pixels.add(sha256(image.buffer).digest())
    assert len(pixels) == 1
    with closing(Session(path)) as session:
        assert len({page.read_contents() for page in session.doc}) == 1
        assert _read(session) == dict(
            total=4, revision=0, rows=[[2, "repeat", 1], [3, "repeat", 0]], skipped=0, extra=0
        )
        monkeypatch.setattr(page_review, "_MAP_BYTES", 8)
        assert _read(session) == dict(total=4, revision=0, rows=[], skipped=4, extra=0)


def test_empty_and_rotated_crop_suggestions_keep_hidden_differences(tmp_path):
    path = tmp_path / "mixed.pdf"
    with pdf.open() as doc:
        _page(doc)
        _page(doc).set_rotation(90)
        _page(doc, "ID 1001")
        _page(doc, "ID 1002")
        doc.fullcopy_page(2)
        _page(doc, "ID 1001").insert_text((220, 99), "X", fontsize=0.04)
        _page(doc, "ID 1001").insert_text((100, 329), "Invisible OCR", render_mode=3)
        _page(doc, "ID 1001").set_rotation(90)
        _page(doc, "ID 1001").set_rotation(270)
        doc.fullcopy_page(7)
        _page(doc, "ID 1001").set_cropbox((12, 12, 300, 350))
        doc.fullcopy_page(10)
        page = _page(doc, "ID 1001")
        page.insert_text((41, 404), "Off-crop footer")
        page.set_cropbox((12, 12, 300, 350))
        _page(doc).draw_rect((66, 92, 66.09, 92.09), color=None, fill=(0.997,) * 3)
        _page(doc).insert_text((100, 129), "Hidden", render_mode=3)
        _page(doc, "Footer").set_cropbox((12, 100, 300, 350))
        doc.save(path, deflate=True)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        count = session.doc.xref_length()
        assert _read(session) == dict(
            total=16,
            revision=0,
            rows=[
                [0, "empty", -1],
                [1, "empty", -1],
                [4, "repeat", 2],
                [9, "repeat", 7],
                [11, "repeat", 10],
            ],
            skipped=0,
            extra=0,
        )
        assert not session.doc.is_dirty and session.doc.xref_length() == count
        assert not session.past and not session.future
    assert path.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))


def test_notes_links_optional_layers_and_complex_forms_are_skipped(tmp_path):
    path = tmp_path / "annotations.pdf"
    with pdf.open() as doc, pdf.open() as child:
        _page(doc).add_text_annot((120, 80), "Visible")
        p = _page(doc)
        annotation = p.add_text_annot((90, 40), "Hidden")
        annotation.set_flags(pdf.PDF_ANNOT_IS_HIDDEN)
        _page(doc).insert_link(
            {"kind": pdf.LINK_GOTO, "from": pdf.Rect(40, 51, 130, 80), "page": 0}
        )
        layer = doc.add_ocg("Optional", on=False)
        _page(doc).insert_text((41, 84), "New value", oc=layer)
        _page(child, "Inside a Form")
        p = _page(doc)
        p.show_pdf_page(p.rect, child)
        _page(doc)
        doc.save(path)
    with closing(Session(path)) as session:
        assert _read(session) == dict(
            total=6, revision=0, rows=[[5, "empty", -1]], skipped=5, extra=0
        )


def test_bad_metadata_and_failed_confirmations_count_each_page_once(tmp_path):
    path = tmp_path / "unsupported.pdf"
    with pdf.open() as doc:
        doc.xref_set_key(_page(doc).xref, "Contents", "<<>>")
        doc.xref_set_key(_page(doc).xref, "Rotate", "45")
        p = _page(doc, "Excess streams")
        (ref,) = p.get_contents()
        doc.xref_set_key(p.xref, "Contents", "[" + f"{ref} 0 R " * 257 + "]")
        for _ in range(3):
            _page(doc).insert_text((80, 170), "Only invisible text", render_mode=3)
        _page(doc, "Ready")
        _page(doc, "Ready")
        doc.save(path)
    with closing(Session(path)) as session:
        assert _read(session) == dict(
            total=8, revision=0, rows=[[7, "repeat", 6]], skipped=6, extra=0
        )


def test_imported_white_scans_one_faint_pixel_and_repeats(tmp_path):
    source = tmp_path / "scans.pdf"
    white = Image.new("L", (1536, 2048), 255)
    dot = white.copy()
    dot.putpixel((871, 1597), 254)
    for name, image in [("white", white), ("dot", dot)]:
        image.save(tmp_path / f"{name}.tiff", dpi=(192, 192), compression="tiff_adobe_deflate")
    white.save(tmp_path / "white.jpg", dpi=(192, 192))
    fax = Image.new("1", (384, 512), 1)
    fax.save(tmp_path / "fax.tif", dpi=(144, 144), compression="group4")
    ImageDraw.Draw(fax).rectangle((64, 45, 185, 106), fill=0)
    fax.save(tmp_path / "marked.tif", dpi=(144, 144), compression="group4")
    fax.convert("RGB").save(tmp_path / "marked.jpg", dpi=(144, 144))
    names = [
        "white.tiff",
        "white.jpg",
        "fax.tif",
        "dot.tiff",
        "marked.jpg",
        "marked.tif",
        "marked.jpg",
        "marked.tif",
    ]
    create(source, Event(), lambda *_: None, images=[str(tmp_path / n) for n in names])
    with closing(pdfium.PdfDocument(source)) as doc, closing(doc[3]) as sheet:
        with closing(sheet.render(scale=3)) as image:
            assert image.to_pil().getextrema()[0] == (254, 255)
    with closing(Session(source)) as session:
        assert _read(session) == dict(
            total=8,
            revision=0,
            rows=[
                [0, "white", -1],
                [1, "white", -1],
                [2, "white", -1],
                [6, "repeat", 4],
                [7, "repeat", 5],
            ],
            skipped=1,
            extra=0,
        )


def test_matching_pixels_with_different_ocr_split_into_correct_groups(tmp_path):
    source = tmp_path / "layers.pdf"
    filled = BytesIO()
    Image.new("RGB", (128, 90), "navy").save(filled, format="PNG")
    with pdf.open() as doc:
        for name in ("One", "Two", "Two", "One"):
            page = _page(doc)
            page.insert_image(page.rect, stream=filled.getvalue())
            page.insert_text((65, 92), name, render_mode=3)
        doc.save(source)
    with closing(Session(source)) as session:
        assert _read(session)["rows"] == [[2, "repeat", 1], [3, "repeat", 0]]


@pytest.mark.parametrize("multiple", [False, True])
def test_unsaved_recompressed_copy_text_replacement_marks_and_undo(session, tmp_path, multiple):
    def edit(action, **kwargs):
        session.edit(action, 0, Event(), lambda *_: None, **kwargs)

    def first():
        return [list(session.doc[0].get_text("words")[0][:4])]

    if multiple:
        path = tmp_path / "multiple.pdf"
        with pdf.open() as doc:
            _page(doc, "Permit copy").insert_text((45, 122), "Second stream")
            doc.save(path)
        session = Session(path)
    try:
        before = session.path.read_bytes()
        edit("duplicate")
        assert _read(session)["rows"] == [[1, "repeat", 0]]
        edit("replace", rects=first(), value="Pass")
        assert not _read(session)["rows"]
        edit("duplicate")
        assert _read(session)["rows"] == [[1, "repeat", 0]]
        edit("highlight", rects=first())
        saved_history = session.past[:]
        journals = {file: file.read_bytes() for file in tmp_path.rglob("*.dpapi")}
        report = _read(session)
        assert not report["rows"] and report["skipped"] == 1
        assert saved_history == session.past and journals
        assert journals == {file: file.read_bytes() for file in tmp_path.rglob("*.dpapi")}
        edit("undo")
        assert _read(session)["rows"] == [[1, "repeat", 0]] and session.future
        assert session.path.read_bytes() == before
    finally:
        if multiple:
            session.close()


def test_lookup_cap_continues_earlier_matches_and_empty_pages(tmp_path, monkeypatch):
    path = tmp_path / "bounded.pdf"
    with pdf.open() as doc:
        for name in ("A", "B", "A", None, "A", None):
            _page(doc, name)
        doc.save(path)
    monkeypatch.setattr(page_review, "MAX_KEYS", 1)
    with closing(Session(path)) as session:
        report = _read(session)
        assert report["skipped"] == 1 and report["rows"] == [
            [2, "repeat", 0],
            [3, "empty", -1],
            [4, "repeat", 0],
            [5, "empty", -1],
        ]
        monkeypatch.setattr(page_review, "MAX_ROWS", 2)
        limited = _read(session)
        assert limited["rows"] == report["rows"][:2]
        assert limited["skipped"] == 1 and limited["extra"] == 2


@pytest.mark.parametrize("limit", ["_MAX_PIXELS", "_MAX_RAW", "_MAX_DECODED"])
def test_over_budget_streams_do_not_render(session, monkeypatch, limit):
    monkeypatch.setattr(page_review, limit, 1)
    monkeypatch.setattr(pdf.Page, "get_pixmap", lambda *_a, **_kw: pytest.fail("Unexpected render"))
    report = _read(session)
    assert not report["rows"] and report["skipped"] == (1 if limit == "_MAX_PIXELS" else 3)


def test_cancel_and_rate_limit(session, monkeypatch):
    monkeypatch.setattr(page_review, "monotonic", lambda: 0)
    events = []
    review(session, Event(), lambda done, total: events.append((done, total)), revision=0)
    assert events == [(0, 3), (3, 3)]
    cancel = Event()
    original = pdf.Page.get_pixmap

    def interrupted(*a, **kw):
        result = original(*a, **kw)
        cancel.set()
        return result

    monkeypatch.setattr(pdf.Page, "get_pixmap", interrupted)
    with pytest.raises(InterruptedError):
        review(session, cancel, None, revision=0)
    assert cancel.is_set() and not session.past


@pytest.mark.parametrize("change", ["reason", "copy", "revision", "stamp", "cancel"])
def test_check_again_after_last_progress(session, change):
    cancel = Event()

    def progress(done, total):
        if done == total:
            if change == "reason":
                session.reason = "Read only"
            elif change == "copy":
                session.authenticated = True
            elif change == "revision":
                session.revision += 1
            elif change == "stamp":
                session.stamp = ()
            else:
                cancel.set()

    error = {"cancel": InterruptedError, "stamp": RuntimeError}.get(change, ValueError)
    with pytest.raises(error):
        review(session, cancel, progress, revision=0)
    with pytest.raises(error):
        review(session, cancel, None, revision=0)


def test_revision_requires_an_integer(session):
    with pytest.raises(ValueError, match="changed"):
        review(session, Event(), None, revision=False)
