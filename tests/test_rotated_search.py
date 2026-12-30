"""Upright search coordinates without rewriting a rotated page during indexing."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core.engine import Session
from core.page_objects import view_rotation
from core.search import FLAGS, PageIndex


def example(path, angle, *, unit=1, store="direct", mark=False):
    with pdf.open() as doc:
        page = doc.new_page(width=612, height=792)
        for point, label in [
            ((56, 96), "Northern edge"),
            ((410, 689), "Southern edge"),
            ((35, 441), "Azimuth 204"),
            ((7, 20), "Hidden"),
            ((22, 664), "Clip boundary"),
        ]:
            page.insert_text(point, label)
        if mark:
            annot = page.add_freetext_annot((65, 122, 165, 158), "Note label", fontsize=10)
            annot.set_flags(pdf.PDF_ANNOT_IS_NO_ROTATE)
            annot.update()
        page.set_cropbox((27, 35, 604, 735))
        ref = page.xref
        if store == "inherited":
            ref = int(doc.xref_get_key(ref, "Parent")[1].split()[0])
            pdf.mupdf.pdf_dict_dels(page.this.pdf_page_from_fz_page().obj(), "Rotate")
        doc.xref_set_key(page.xref, "UserUnit", str(unit))
        if store == "indirect":
            item = doc.get_new_xref()
            doc.update_object(item, str(angle))
            doc.xref_set_key(ref, "Rotate", f"{item} 0 R")
        else:
            doc.xref_set_key(ref, "Rotate", str(angle))
        doc.save(path)


def indexed(session, query, pages=False):
    return session.find(0, query, 1, Event(), lambda *_: None, all_pages=pages)


@pytest.mark.parametrize("angle", [90, 180, 270])
@pytest.mark.parametrize("store", ["direct", "inherited", "indirect"])
def test_rotated_text_does_not_dirty_the_page(tmp_path, angle, store, monkeypatch):
    path = tmp_path / "Compass.pdf"
    example(path, angle, store=store)
    before = path.read_bytes()
    with closing(Session(path)) as session, pdf.open(path) as reference:
        page = reference[0]
        matrix = view_rotation(page)
        value = session.doc.xref_object(session.doc.page_xref(0))
        assert not session.doc.is_dirty

        def never(*args, **kwargs):
            pytest.fail("Indexing used the page-rotation setter")

        with monkeypatch.context() as patch:
            patch.setattr(pdf.Page, "set_rotation", never)
            assert indexed(session, "Not here") == {"hits": []}
        assert not session.doc.is_dirty
        assert session.doc.xref_object(session.doc.page_xref(0)) == value
        for term in ("Azimuth", "Northern", "Southern", "Hidden", "boundary"):
            expected = [list(r * matrix) for r in page.search_for(term)]
            for all_pages in (False, True):
                session._index = None
                result = indexed(session, term, all_pages)
                if all_pages:
                    assert result["pages"] == ([0] if expected else [])
                else:
                    assert result["hits"] == expected
        assert not session.doc.is_dirty
        assert session.doc.xref_object(session.doc.page_xref(0)) == value
    assert path.read_bytes() == before


@pytest.mark.parametrize("angle", [90, 180, 270])
@pytest.mark.parametrize("unit, mark", [(1, True), (2, False), (1.3, True)])
def test_rotated_appearances_and_nonstandard_units_use_original_path(tmp_path, angle, unit, mark):
    path = tmp_path / "Other.pdf"
    example(path, angle, unit=unit, mark=mark)
    with closing(Session(path)) as session, pdf.open(path) as reference:
        page = reference[0]
        assert PageIndex(1)._device(session.doc, 0) is None
        for term in ("Northern", "Southern", "Note", "Hidden"):
            expected = [list(r * view_rotation(page)) for r in page.search_for(term)]
            assert indexed(session, term)["hits"] == expected


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_native_device_uses_original_clip_and_handles_extraction_failure(
    tmp_path, angle, monkeypatch
):
    path = tmp_path / "Device.pdf"
    example(path, angle)
    with closing(Session(path)) as session, pdf.open(path) as reference:
        device = PageIndex(1)
        before = session.doc.xref_object(session.doc.page_xref(0))
        text = device._device(session.doc, 0)
        assert text is not None
        expected = reference[0].get_textpage(flags=FLAGS)
        assert pdf.TextPage(text).extractWORDS() == expected.extractWORDS()
        with monkeypatch.context() as patch:

            def fail(*args):
                raise RuntimeError("Device failed")

            patch.setattr(pdf.extra, "page_get_textpage", fail)
            with pytest.raises(RuntimeError, match="Device failed"):
                device._device(session.doc, 0)
        assert not session.doc.is_dirty
        assert session.doc.xref_object(session.doc.page_xref(0)) == before
        assert indexed(session, "Northern")["hits"]


@pytest.mark.parametrize("store", ["direct", "inherited", "indirect"])
def test_repeat_hit_never_needs_to_set_rotation(tmp_path, store):
    source = tmp_path / "Repeated.pdf"
    example(source, 270, store=store)
    with closing(Session(source)) as session:
        assert indexed(session, "Azimuth")["hits"]
        assert not session.doc.is_dirty
        for _ in range(3):
            assert indexed(session, "Northern")["hits"]
            assert indexed(session, "Southern", True)["pages"] == [0]
            assert not indexed(session, "Southern+")["hits"]
            assert not session.doc.is_dirty
