"""Accessible labels can live outside the immediate marked-content sequence."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from PIL import Image
from pypdf import PdfReader

from core.engine import Session

ERROR = r"(?i)label|accessib|description|tagged|structure"


def _source(path, route, attr):
    with pdf.open() as doc:
        page = doc.new_page(width=240, height=180)
        pixels = pdf.Pixmap(pdf.csRGB, 8, 8, bytes((207, 28, 51)) * 64, False)
        image = page.insert_image(pdf.Rect(18, 26, 159, 138), pixmap=pixels)
        (body,) = page.get_contents()
        root, figure, tree = [doc.get_new_xref() for _ in range(3)]
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
        doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
        doc.update_object(
            root,
            f"<< /Type /StructTreeRoot /K [{figure} 0 R] /ParentTree {tree} 0 R "
            "/ParentTreeNextKey 1 >>",
        )
        if route == "object":
            # The image itself has a structural parent. No BDC in the stream.
            doc.xref_set_key(image, "StructParent", "0")
            doc.update_object(tree, f"<< /Nums [0 {figure} 0 R] >>")
            child = f"<< /Type /OBJR /Pg {page.xref} 0 R /Obj {image} 0 R >>"
        else:
            # An MCID maps to the child. Its parent Figure carries the description.
            doc.xref_set_key(page.xref, "StructParents", "0")
            doc.update_stream(body, b"/Span << /MCID 0 >> BDC\n" + doc.xref_stream(body) + b"\nEMC")
            span = doc.get_new_xref()
            doc.update_object(
                span,
                f"<< /Type /StructElem /S /Span /P {figure} 0 R /Pg {page.xref} 0 R /K 0 >>",
            )
            doc.update_object(tree, f"<< /Nums [0 [{span} 0 R]] >>")
            child = f"{span} 0 R"
        doc.update_object(
            figure,
            f"<< /Type /StructElem /S /Figure /P {root} 0 R /Pg {page.xref} 0 R "
            f"/K {child} /{attr} (Previous scan 315) >>",
        )
        doc.save(path)
    with closing(PdfReader(path, strict=True)) as reader:
        element = reader.root_object["/StructTreeRoot"]["/K"][0].get_object()
        assert element[f"/{attr}"] == "Previous scan 315"
        if route == "object":
            assert element["/K"].raw_get("/Obj").idnum == image
            assert element["/K"]["/Obj"]["/StructParent"] == 0
        else:
            assert element["/K"]["/K"] == 0
            assert reader.pages[0]["/StructParents"] == 0
    return image


@pytest.mark.parametrize("route", ["object", "ancestor"])
@pytest.mark.parametrize("attr", ["Alt", "ActualText"])
@pytest.mark.parametrize("single", [False, True])
def test_image_association_survives_refused_edit_and_recovery(
    tmp_path, monkeypatch, route, attr, single
):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path, replacement = tmp_path / "tagged.pdf", tmp_path / "replace.png"
    image = _source(path, route, attr)
    original = path.read_bytes()
    Image.new("RGB", (12, 12), (10, 33, 218)).save(replacement)
    opts = dict(xref=image)
    if single:
        opts["occurrence"] = 0
    with closing(Session(path)) as s:
        state = s.state()
        with pytest.raises(ValueError, match=ERROR):
            s.edit("image", 0, Event(), lambda *_: None, path=str(replacement), **opts)
        assert state == s.state() and not s.past and not s.future
        assert not list(tmp_path.rglob("*.dpapi"))
        assert s.doc[0].get_pixmap().pixel(70, 70) == (207, 28, 51)
        s.journal.write([dict(kind="image", page=0, image=replacement.read_bytes(), **opts)])
    (journal,) = tmp_path.rglob("*.dpapi")
    saved = journal.read_bytes()
    with closing(Session(path)) as s:
        (entry,) = s.journal.scan()
        with pytest.raises(ValueError, match=ERROR):
            s.recover(entry["id"], Event())
        assert saved == journal.read_bytes()
        assert s.doc[0].get_pixmap().pixel(70, 70) == (207, 28, 51)
        assert not s.past and not s.future
    assert original == path.read_bytes()
