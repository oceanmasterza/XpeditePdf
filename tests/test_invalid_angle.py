"""The scan preview and a saved page must use the same quarter-turn geometry."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.engine import Session
from core.page_objects import check_rotation, page_search, page_text, page_textpage
from core.search import FLAGS
from tests.test_trace_rotation import fixture as text_sheet


def sheet(path, angle, *, inherited, indirect):
    with pdf.open() as doc:
        page = doc.new_page(width=320, height=210)
        page.draw_rect((16, 27, 60, 154), color=None, fill=(0, 0.35, 0.55))
        page.draw_rect((135, 55, 287, 107), color=None, fill=(0.9, 0.6, 0.2))
        ref = page.xref
        if inherited or angle is None:
            doc.update_object(ref, doc.xref_object(ref).replace("/Rotate 0", ""))
            assert "Rotate" not in doc.xref_get_keys(ref)
        if inherited:
            ref = int(doc.xref_get_key(ref, "Parent")[1].split()[0])
        if angle is not None:
            if indirect:
                obj = doc.get_new_xref()
                doc.update_object(obj, angle)
                angle = f"{obj} 0 R"
            doc.xref_set_key(ref, "Rotate", angle)
        doc.save(path)


@pytest.mark.parametrize(
    ("angle", "inherited", "indirect"),
    [
        ("45", False, False),
        ("89", True, False),
        ("135", False, True),
        ("-135", True, True),
        ("89.95", True, False),  # pdf_to_int alone rounds this value to 90
        ("(90)", False, True),
        ("true", True, True),
        ("2147483700", False, False),  # a multiple of 90 outside signed int range
        ("-2147483700", True, True),
        ("null", True, True),
    ],
)
def test_invalid_rotation_stops_inspection_edit_and_save(tmp_path, angle, inherited, indirect):
    path, dest = tmp_path / "scan.pdf", tmp_path / "copy.pdf"
    sheet(path, angle, inherited=inherited, indirect=indirect)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        state = session.state()
        with pytest.raises(ValueError, match="rotation|null"):
            check_rotation(session.doc[0])
        with pytest.raises(ValueError, match="rotation|null"):
            session.edit("rotate", 0, Event(), print, angle=90)
        with pytest.raises(ValueError, match="rotation|null"):
            session.save(dest, Event())
        assert session.state() == state and not session.doc.is_dirty
    assert not dest.exists() and not list(tmp_path.rglob("*.dpapi"))
    assert path.read_bytes() == original


def pixels(path, angle):
    with (
        pdfium.PdfDocument(path) as doc,
        closing(doc[0]) as page,
        closing(page.render(scale=2, rotation=angle)) as raster,
    ):
        image = raster.to_pil().convert("RGB")
        return image.size, image.tobytes()


@pytest.mark.parametrize(
    ("angle", "inherited", "indirect", "correction"),
    [
        (None, False, False, 90),
        ("0", True, True, 270),
        ("90", True, False, 270),
        ("180", False, True, 180),
        ("-90", True, True, 90),
        ("450", True, True, 270),
    ],
)
def test_quarter_turns_preserve_indirect_and_inherited_values(
    tmp_path, angle, inherited, indirect, correction
):
    path, dest = tmp_path / "scan.pdf", tmp_path / "copy.pdf"
    sheet(path, angle, inherited=inherited, indirect=indirect)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        page = session.doc[0]
        ref = page.xref
        parent = int(session.doc.xref_get_key(ref, "Parent")[1].split()[0])
        before = [session.doc.xref_object(i) for i in (ref, parent)]
        check_rotation(page)
        assert not session.doc.is_dirty
        assert [session.doc.xref_object(i) for i in (ref, parent)] == before
        session.edit("rotate", 0, Event(), print, angle=correction)
        session.edit("undo", 0, Event(), print)
        assert [session.doc.xref_object(i) for i in (ref, parent)] == before
        session.edit("redo", 0, Event(), print)
        session.save(dest, Event())
    expected = (int(angle or "0") + correction) % 360
    assert PdfReader(dest, strict=True).pages[0].rotation == expected
    assert pixels(path, correction) == pixels(dest, 0)
    assert path.read_bytes() == original


@pytest.mark.parametrize("mode", ["inherited", "indirect", "negative"])
@pytest.mark.parametrize("read", ["words", "textpage", "search"])
def test_text_read_restores_exact_rotation_after_native_success_and_failure(
    tmp_path, monkeypatch, mode, read
):
    path = tmp_path / "printed.pdf"
    text_sheet(path, mode)
    if mode == "negative":
        with pdf.open(path) as doc:
            doc.xref_set_key(doc.page_xref(0), "Rotate", "-90")
            data = doc.tobytes()
        path.write_bytes(data)
    original = path.read_bytes()
    with pdf.open(path) as doc, pdf.open(path) as control:
        page, reference = doc[0], control[0]
        angle = page.rotation
        raw = doc.xref_get_key(page.xref, "Rotate")
        assert angle in (90, 270)

        def inspect():
            if read == "words":
                return page_text(page, "words", sort=True)
            if read == "textpage":
                return page_textpage(page, flags=FLAGS).extractText()
            return page_search(page, "safety")

        def interrupt(*args, **kwargs):
            assert page.rotation == 0
            raise RuntimeError("Native extraction interrupted")

        expected = {
            "words": reference.get_text("words", sort=True),
            "textpage": reference.get_textpage(flags=FLAGS).extractText(),
            "search": reference.search_for("safety"),
        }[read]
        assert expected and inspect() == expected
        assert doc.xref_get_key(page.xref, "Rotate") == raw
        with monkeypatch.context() as patch:
            patch.setattr(pdf.Page, "_get_textpage", interrupt)
            with pytest.raises(RuntimeError, match="extraction interrupted"):
                inspect()
        assert page.rotation == angle and doc.xref_get_key(page.xref, "Rotate") == raw
        assert inspect() == expected and doc.xref_get_key(page.xref, "Rotate") == raw
    assert path.read_bytes() == original
