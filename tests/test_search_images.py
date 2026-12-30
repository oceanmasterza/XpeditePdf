"""Search must preserve ActualText from every rendered layer of a PDF."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core.engine import Session

CASES = (
    "direct",
    "escaped",
    "property",
    "stream_array",
    "mixed",
    "ocr",
    "nested_form",
    "outer_form",
    "annotation",
    "widget",
    "structure",
    "text",
    "inline",
    "unmarked",
)


def make_sheet(doc, mode):
    page = doc.new_page(width=400, height=300)
    pixels = pdf.Pixmap(pdf.csRGB, 8, 8, b"\x88\x77\xff" * 64, False)
    image = page.insert_image(pdf.Rect(40, 80, 180, 220), pixmap=pixels)
    xref = page.get_contents()[-1]
    draw = doc.xref_stream(xref)
    resources = doc.xref_get_key(page.xref, "Resources")[1]
    tag = b"/Span << /ActualText (TargetOne) >>BDC\n"
    if mode == "property":
        doc.xref_set_key(
            int(resources.split()[0]), "Properties", "<< /M1 << /ActualText (TargetOne) >> >>"
        )
        tag = b"/Span /M1 BDC\n"
    if mode == "escaped":
        tag = tag.replace(b"Text", b"#54ext")
    if mode == "structure":
        # The image is labelled solely through the parent tree. Neither the
        # replacement nor its property name occurs in the page byte stream.
        root, tree, elem = [doc.get_new_xref() for _ in range(3)]
        doc.update_object(
            root,
            f"<< /Type /StructTreeRoot /K [{elem} 0 R] /ParentTree {tree} 0 R "
            "/ParentTreeNextKey 1 >>",
        )
        doc.update_object(tree, f"<< /Nums [0 [{elem} 0 R]] >>")
        doc.update_object(
            elem,
            f"<< /Type /StructElem /S /Figure /P {root} 0 R /Pg {page.xref} 0 R "
            "/K 0 /ActualText (TargetOne) >>",
        )
        doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
        doc.xref_set_key(page.xref, "StructParents", "0")
        tag = b"/Figure << /MCID 0 >> BDC\n"
    if mode == "text":
        page.insert_text((60, 55), "OriginalText")
        xref = page.get_contents()[-1]
        draw = doc.xref_stream(xref)
    if mode == "inline":
        draw = b"q 140 0 0 140 40 80 cm BI /W 1 /H 1 /CS /RGB /BPC 8 ID \x77\x66\x88 EI Q\n"
    record = tag + draw + b"\nEMC\n"
    if mode in ("annotation", "widget"):
        ap = doc.get_new_xref()
        doc.update_object(
            ap, f"<< /Type /XObject /Subtype /Form /BBox [0 0 400 300] /Resources {resources} >>"
        )
        doc.update_stream(ap, record)
        doc.update_stream(xref, b"q Q")
        bounds = pdf.Rect(2, 2, 398, 298)
        if mode == "annotation":
            annot = page.add_rect_annot(bounds)
        else:
            widget = pdf.Widget()
            widget.field_name = "ApTag"
            widget.field_type = pdf.PDF_WIDGET_TYPE_TEXT
            widget.field_value = "FieldVisible"
            widget.rect = bounds
            annot = page.add_widget(widget)
        doc.xref_set_key(annot.xref, "AP", f"<< /N {ap} 0 R >>")
    elif mode == "stream_array":
        extra = doc.get_new_xref()
        doc.update_object(extra, "<<>>")
        doc.update_stream(xref, tag)
        doc.update_stream(extra, draw + b"\nEMC\n")
        doc.xref_set_key(page.xref, "Contents", f"[{xref} 0 R {extra} 0 R]")
    elif mode not in ("unmarked", "outer_form"):
        doc.update_stream(xref, record)
    if mode == "mixed":
        page.insert_image(pdf.Rect(204, 80, 344, 220), xref=image)
    if mode in ("nested_form", "outer_form"):
        with pdf.open() as child:
            child.insert_pdf(doc, from_page=page.number, to_page=page.number)
            doc.delete_page(-1)
            page = doc.new_page(width=400, height=300)
            page.show_pdf_page(page.rect, child, 0)
            if mode == "outer_form":
                ref = page.get_contents()[-1]
                doc.update_stream(ref, tag + doc.xref_stream(ref) + b"\nEMC\n")
    if mode in ("ocr", "unmarked"):
        page.insert_text((60, 115), "InvisibleLayer", render_mode=3)
    page.insert_text((32, 270), "Field report ID000001")


def create(path, cases):
    with pdf.open() as doc:
        for mode in cases:
            make_sheet(doc, mode)
        doc.save(path, deflate=True)


def search(session, query, **options):
    return session.find(0, query, 1, Event(), lambda *_: None, **options)


@pytest.fixture(autouse=True)
def image_page_search(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr("core.search.IMAGE_PAGE_BYTES", 0)


@pytest.mark.parametrize("mode", CASES)
def test_image_search_cold_and_warm(tmp_path, mode):
    path = tmp_path / f"{mode}.pdf"
    create(path, [mode])
    with pdf.open(path) as doc, closing(Session(path)) as session:
        page = doc[0]
        assert bool(page.search_for("TargetOne")) == (mode != "unmarked")
        for term in (
            "TargetOne",
            "Missing",
            "InvisibleLayer",
            "ID000001",
            "OriginalText",
            "TargetOne",
        ):
            hits = [list(rect) for rect in page.search_for(term)]
            expected = dict(index=0, hits=hits) if hits else dict(hits=[])
            assert search(session, term) == expected


def test_image_search_all_pages_after_indexing_miss(tmp_path):
    path = tmp_path / "dossier.pdf"
    create(path, CASES)
    before = path.read_bytes()
    with pdf.open(path) as doc, closing(Session(path)) as session:
        for term in ("Absent", "TargetOne", "InvisibleLayer", "Field report", "TargetOne"):
            expected = [page.number for page in doc if page.search_for(term)]
            pages = []
            offset = 0
            while offset < len(doc):
                part = search(session, term, all_pages=True, offset=offset, slice_ms=0.0001)
                pages.extend(part["pages"])
                end = part.get("resume", len(doc))
                assert offset < end <= part["total"] == len(doc)
                offset = end
            assert pages == expected
    assert path.read_bytes() == before
