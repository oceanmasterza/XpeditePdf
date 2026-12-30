"""An image can acquire ActualText solely via the structure parent tree."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core import search_images
from core.engine import Session
from core.search import FLAGS


def tagged_sheet(path, indirect):
    with pdf.open() as doc:
        page = doc.new_page(width=140, height=120)
        pixels = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 30, 30), 0)
        pixels.clear_with(64)
        page.insert_image(pdf.Rect(20, 25, 120, 105), pixmap=pixels)
        [content] = page.get_contents()
        doc.update_stream(
            content,
            b"/Figure << /MCID 0 >> BDC\n" + doc.xref_stream(content) + b"\nEMC\n",
        )
        page.insert_text((15, 18), "Body")
        root, figure = doc.get_new_xref(), doc.get_new_xref()
        parents = f"<< /Nums [0 [{figure} 0 R]] >>"
        if indirect:
            ref = doc.get_new_xref()
            doc.update_object(ref, parents)
            parents = f"{ref} 0 R"
        doc.update_object(
            root, f"<< /Type /StructTreeRoot /K [{figure} 0 R] /ParentTree {parents} >>"
        )
        doc.update_object(
            figure,
            f"<< /Type /StructElem /S /Figure /P {root} 0 R /Pg {page.xref} 0 R "
            "/K 0 /ActualText (FromMCID) >>",
        )
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
        doc.xref_set_key(page.xref, "StructParents", "0")
        doc.save(path)


@pytest.mark.parametrize("indirect", [False, True])
def test_image_replacement_from_structure_tree(tmp_path, monkeypatch, indirect):
    path = tmp_path / "structure.pdf"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    tagged_sheet(path, indirect)
    before = path.read_bytes()
    with pdf.open(stream=before, filetype="pdf") as doc:
        page = doc[0]
        assert b"ActualText" not in page.read_contents()
        expected = {term: [list(r) for r in page.search_for(term)] for term in ("Body", "FromMCID")}
        assert len(expected["Body"]) == len(expected["FromMCID"]) == 1
        source = doc.this.fz_load_page(0)
        native = source.pdf_page_from_fz_page()
        assert search_images._plain_images(native)
        # A forced hint silently drops the image replacement while retaining body text.
        m = pdf.mupdf
        text = m.FzStextPage(m.fz_bound_page(source))
        device = m.fz_new_stext_device(text, m.FzStextOptions(FLAGS))
        assert search_images._run(source, device)
        unguarded = pdf.TextPage(text)
        assert [list(r) for r in unguarded.search("Body", quads=False)] == expected["Body"]
        assert not unguarded.search("FromMCID", quads=False)
        assert search_images.text_only(source, native, FLAGS) is None

    for threshold in (0, 2**30):
        monkeypatch.setattr("core.search.IMAGE_PAGE_BYTES", threshold)
        with closing(Session(path)) as session:
            for term in ("FromMCID", "Body", "FromMCID"):
                result = session.find(0, term, 1, Event(), lambda *_: None)
                assert result == dict(index=0, hits=expected[term])
                assert session._index.image_heavy == (threshold == 0)
            pages = session.find(0, "FromMCID", 1, Event(), lambda *_: None, all_pages=True)
            assert pages == dict(pages=[0], total=1)
    assert path.read_bytes() == before
    path.unlink()
