"""Repair only explicitly reviewed reconstructed PDFs into a new file."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core import repair
from core.engine import Session
from tests.test_split import _pixels


def damage(path, mode="xref"):
    with pdf.open() as doc:
        for i in range(3):
            page = doc.new_page(width=390, height=580)
            if i != 1:
                page.insert_text((40, 70), f"Survey {i + 1}")
                page.draw_rect((80, 90, 110, 120), fill=(0, 1, 0))
            if i == 2:
                page.set_rotation(90)
        doc[0].insert_link({"kind": pdf.LINK_GOTO, "from": pdf.Rect(40, 50, 120, 90), "page": 2})
        doc.set_metadata({"title": "Synthetic field survey"})
        if mode == "missing":
            doc.xref_set_key(doc.page_xref(1), "Contents", "405 0 R")
        if mode == "orphan":
            n = doc.get_new_xref()
            doc.update_object(n, "<</Type/Page/MediaBox[0 0 400 500]>>")
        if mode == "signed":
            doc.xref_set_key(doc.pdf_catalog(), "Perms", "<<>>")
        original = doc.tobytes()
    if mode == "offset":
        broken = original[: original.rindex(b"startxref")] + b"startxref\n1\n%%EOF\n"
    elif mode == "tail":
        broken = original[:-15]
    else:
        broken = original[: original.index(b"xref")]
    path.write_bytes(broken)
    return original


def inspect(session):
    return repair.inspect(session, Event(), lambda *_: None, revision=session.revision)


def save(session, review, out):
    return repair.save(
        session, Event(), lambda *_: None, revision=session.revision, path=str(out), review=review
    )


@pytest.mark.parametrize("mode", ["xref", "offset", "tail"])
def test_rebuild(tmp_path, mode):
    source = tmp_path / "damaged.pdf"
    result = tmp_path / "verified.pdf"
    original = damage(source, mode)
    before = source.read_bytes()
    with closing(Session(source)) as session:
        state = session.state()
        assert state["can_repair"] and state["reason"]
        review = inspect(session)
        assert review["count"] == 3 and review["empty"] == [2]
        assert review["kept"]["links"] == 1
        assert review["omitted"]["metadata"] == int(mode == "xref")
        with pytest.raises(ValueError):
            session.save(result, Event())
        assert save(session, review, result)["count"] == 3
        assert session.state() == state and session.doc.is_repaired
    with PdfReader(result, strict=True) as reader:
        assert len(reader.pages) == 3
        assert reader.pages[2].extract_text().strip() == "Survey 3"
        assert (
            reader.pages[0]["/Annots"][0].get_object()["/A"]["/D"][0]
            == reader.pages[2].indirect_reference
        )
    with pdfium.PdfDocument(original) as first, pdfium.PdfDocument(result) as after:
        for i in range(3):
            assert _pixels(first, i) == _pixels(after, i)
    with closing(Session(result)) as clean:
        assert not clean.reason and not clean.state()["can_repair"]
        with pytest.raises(ValueError):
            inspect(clean)
    assert source.read_bytes() == before and not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("mode", ["missing", "signed", "orphan"])
def test_refuse(tmp_path, mode):
    source = tmp_path / "broken.pdf"
    damage(source, mode)
    with closing(Session(source)) as session, pytest.raises(ValueError):
        inspect(session)


@pytest.mark.parametrize(
    "change", ["original", "existing", "cancel", "report", "fallback", "revision"]
)
def test_no_overwrite_or_stale_result(tmp_path, monkeypatch, change):
    from core import storage

    source = tmp_path / "broken.pdf"
    damage(source)
    original = source.read_bytes()
    out = source if change == "original" else tmp_path / "candidate.pdf"
    with closing(Session(source)) as session:
        state = session.state()
        review = inspect(session)
        if change == "fallback":
            monkeypatch.setattr(storage, "_protected_staging", lambda *_: False)
            save(session, review, out)
            with PdfReader(out, strict=True) as reader:
                assert len(reader.pages) == 3
        elif change == "cancel":
            cancel = Event()

            def finish(done, total):
                if done == total:
                    cancel.set()

            with pytest.raises(InterruptedError):
                repair.save(session, cancel, finish, revision=0, path=str(out), review=review)
            assert cancel.is_set() and not out.exists()
        elif change == "revision":
            with pytest.raises(ValueError):
                repair.save(session, Event(), print, revision=1, path=str(out), review=review)
            assert not out.exists()
        elif change == "report":
            review["count"] = 42
            with pytest.raises(ValueError, match="review changed"):
                save(session, review, out)
            assert not out.exists()
        else:
            if change == "existing":
                out.write_bytes(b"existing")
            before = out.read_bytes()
            with pytest.raises((ValueError, OSError)):
                save(session, review, out)
            assert out.read_bytes() == before
        assert session.state() == state
    assert source.read_bytes() == original
    assert not list(tmp_path.rglob(".pdf-work-*"))


@pytest.mark.parametrize("change", ["content", "reference", "metadata", "order", "incomplete"])
def test_reject_wrong_stage(tmp_path, monkeypatch, change):
    source = tmp_path / "damaged.pdf"
    damage(source, "offset")
    before = source.read_bytes()
    result = tmp_path / "stage.pdf"
    write = repair._write

    def changed(doc, output, cancel):
        if change == "content":
            doc.update_stream(doc[0].get_contents()[0], b"q Q")
        elif change == "reference":
            doc.xref_set_key(doc[0].annot_xrefs()[0][0], "A/D", f"[{doc.page_xref(1)} 0 R /Fit]")
        elif change == "metadata":
            doc.set_metadata({"title": "Changed"})
        elif change == "order":
            doc.move_page(0, -1)
        write(doc, output, cancel)
        if change == "incomplete":
            output.truncate(100)

    with closing(Session(source)) as session:
        review = inspect(session)
        with monkeypatch.context() as patch:
            patch.setattr(repair, "_write", changed)
            with pytest.raises(ValueError, match="could not be verified"):
                save(session, review, result)
        assert not result.exists() and source.read_bytes() == before
        save(session, review, result)
    assert result.is_file()


@pytest.mark.parametrize("packed", [False, True])
def test_picture_bookmark_highlight_and_properties(tmp_path, packed):
    from io import BytesIO

    from PIL import Image

    path = tmp_path / "manual.pdf"
    out = tmp_path / "recovered.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=340, height=415)
        page.insert_text((35, 58), "Site layout")
        page.add_highlight_annot(page.search_for("layout"))
        picture = BytesIO()
        Image.new("RGB", (180, 98), (16, 128, 164)).save(picture, format="PNG")
        page.insert_image((40, 90, 220, 188), stream=picture.getvalue())
        doc.set_toc([[1, "Start", 1]])
        doc.set_metadata({"title": "Field manual"})
        original = doc.tobytes(deflate=True, use_objstms=int(packed))
    path.write_bytes(original[: original.rindex(b"startxref")])
    before = path.read_bytes()
    with closing(Session(path)) as session:
        report = inspect(session)
        assert report["kept"] == dict(annotations=1, images=1, links=0)
        assert report["restored_info"] == packed
        save(session, report, out)
    with pdfium.PdfDocument(original) as expected, pdfium.PdfDocument(out) as actual:
        assert _pixels(expected, 0) == _pixels(actual, 0)
    with PdfReader(out, strict=True) as reader:
        assert reader.outline[0].title == "Start"
        assert reader.metadata.title == "Field manual"
        assert reader.pages[0]["/Annots"][0].get_object()["/Subtype"] == "/Highlight"
    assert path.read_bytes() == before


def test_valid_unusual_file_never_offers_repair(tmp_path):
    from tests.test_append import branches

    path = tmp_path / "branches.pdf"
    branches(path)
    before = path.read_bytes()
    with closing(Session(path)) as session:
        assert not session.state()["can_repair"] and not session.reason
        with pytest.raises(ValueError):
            save(session, {}, tmp_path / "new.pdf")
    assert path.read_bytes() == before and not (tmp_path / "new.pdf").exists()


def test_ambiguous_trailing_revision_does_not_restore_private_title(tmp_path):
    source = tmp_path / "uncertain.pdf"
    out = tmp_path / "rebuilt.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((50, 55), "Manual")
        doc.set_metadata({"title": "Earlier private title"})
        data = doc.tobytes(deflate=True, use_objstms=1)
    source.write_bytes(data[: data.rindex(b"startxref")] + b"% later record\n")
    with closing(Session(source)) as session:
        report = inspect(session)
        assert not report["restored_info"] and report["omitted"]["metadata"] == 1
        save(session, report, out)
    with PdfReader(out, strict=True) as reader:
        assert reader.metadata is None
