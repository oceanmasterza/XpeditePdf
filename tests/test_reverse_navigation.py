"""A page reversal must retain both kinds of named destination and unrelated catalog data."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core import outline
from core.engine import Session
from tests.test_shared_markup import visual

STATIONS = ("Overview", "Site B", "Reports", "Site D")
ATTACHMENT = b"Station register, revision 4\n"
XMP = '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/></x:xmpmeta>'


def register(path, *, legacy, nested):
    """Give each page a link to the following station, wrapping back to A."""
    with pdf.open() as doc:

        def ref(contents):
            number = doc.get_new_xref()
            doc.update_object(number, contents)
            return f"{number} 0 R"

        for name in "ABCD":
            page = doc.new_page(width=300, height=360)
            page.insert_text((40, 80), f"Station {name}", fontsize=26)
            page.insert_text((40, 114), "Go to next", fontsize=12)
        doc.set_metadata(dict(title="Registry", author="Survey team"))
        doc.set_xml_metadata(XMP)
        doc.set_toc([[1 + i % 2, name, i + 1] for i, name in enumerate(STATIONS)])
        ids = [doc.page_xref(i) for i in range(4)]
        a, b, c, d = [f"{n} 0 R" for n in ids]
        cat = doc.pdf_catalog()
        doc.xref_set_key(cat, "Lang", "(en-GB)")
        doc.xref_set_key(cat, "PageLayout", "/TwoColumnLeft")
        doc.xref_set_key(cat, "OpenAction", f"[{c} /Fit]")
        doc.xref_set_key(cat, "ViewerPreferences", "<</PrintScaling/None>>")
        b_target = ref(f"<</D [{b} /FitH 170]>>")
        d_target = ref(f"[{d} /Fit]")
        if legacy:
            doc.xref_set_key(cat, "Dests", ref(f"<</SiteB {b_target} /SiteD {d_target}>>"))
            b_name, d_name = "/SiteB", "/SiteD"
        else:
            tree = ref(f"<</Names [(SiteB) {b_target} (SiteD) {d_target}]>>")
            doc.xref_set_key(cat, "Names", ref(f"<</Dests {tree}>>"))
            doc.embfile_add("notes.txt", ATTACHMENT)
            b_name, d_name = "(SiteB)", "(SiteD)"
        outlines = doc.get_outline_xrefs()
        for i, name in ((1, b_name), (3, d_name)):
            doc.xref_set_key(outlines[i], "A", f"<</S/GoTo /D {name}>>")
        targets = [
            f"/Dest {b_name}",
            f"/A <</S/GoTo /D [{c} /Fit]>>",
            f"/A <</S/GoTo /D {d_name}>>",
            f"/Dest [{a} /Fit]",
        ]
        for number, target in zip(ids, targets, strict=True):
            link = ref(
                f"<</Type/Annot /Subtype/Link /P {number} 0 R /Rect [40 241 149 260] {target}>>"
            )
            doc.xref_set_key(number, "Annots", f"[{link}]")
        if nested:
            root = int(doc.xref_get_key(cat, "Pages")[1].split()[0])
            left = ref(
                f"<</Type/Pages /Parent {root} 0 R /Kids [{a} {b}] /Count 2 /Rotate 90 /CropBox [10 20 280 344]>>"
            )
            right = ref(f"<</Type/Pages /Parent {root} 0 R /Kids [{c} {d}] /Count 2>>")
            for index, number in enumerate(ids):
                node = pdf.mupdf.pdf_load_object(pdf._as_pdf_document(doc), number)
                pdf.mupdf.pdf_dict_dels(node, "Rotate")
                doc.xref_set_key(number, "Parent", left if index < 2 else right)
            doc.xref_set_key(root, "Kids", f"[{left} {right}]")
        doc.save(path)


def live(session, order):
    destinations = [order.index(i) for i in range(4)]
    tree = outline.read(session, Event(), lambda *_: None)
    assert not tree["warnings"]
    assert tree["items"] == [[i % 2, name, destinations[i]] for i, name in enumerate(STATIONS)]
    for page, station in zip(session.doc, order, strict=True):
        (link,) = page.get_links()
        assert link["page"] == destinations[(station + 1) % 4]


def independent(path, order, legacy):
    with closing(PdfReader(path, strict=True)) as reader:
        root = reader.trailer["/Root"]
        assert reader.metadata.title == "Registry" and reader.metadata.author == "Survey team"
        assert root["/Metadata"].get_data() == XMP.encode()
        assert root["/Lang"] == "en-GB" and root["/PageLayout"] == "/TwoColumnLeft"
        assert root["/ViewerPreferences"]["/PrintScaling"] == "/None"
        assert root["/OpenAction"][0] == reader.pages[order.index(2)].indirect_reference
        if not legacy:
            assert reader.attachments["notes.txt"] == [ATTACHMENT]
        names = reader.named_destinations
        prefix = "/" if legacy else ""
        assert reader.get_destination_page_number(names[prefix + "SiteB"]) == order.index(1)
        assert reader.get_destination_page_number(names[prefix + "SiteD"]) == order.index(3)
        a, (b,), c, (d,) = reader.outline
        for i, item in enumerate((a, b, c, d)):
            assert (item.title, reader.get_destination_page_number(item)) == (
                STATIONS[i],
                order.index(i),
            )
        for page, i in zip(reader.pages, order, strict=True):
            assert page.extract_text().startswith("Station " + "ABCD"[i])
            (entry,) = page["/Annots"]
            link = entry.get_object()
            assert link["/Subtype"] == "/Link" and link.raw_get("/P") == page.indirect_reference
            dest = link["/Dest"] if "/Dest" in link else link["/A"]["/D"]
            if i in (0, 2):
                assert dest == prefix + ("SiteB" if i == 0 else "SiteD")
            else:
                assert dest[0] == reader.pages[order.index((i + 1) % 4)].indirect_reference


@pytest.mark.parametrize("legacy", [False, True], ids=["name-tree", "catalog-dests"])
@pytest.mark.parametrize("nested", [False, True], ids=["flat", "two-branches"])
def test_reverse_targets_follow_the_same_sheets(tmp_path, monkeypatch, legacy, nested):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source, target = tmp_path / "Register.pdf", tmp_path / "Reversed.pdf"
    register(source, legacy=legacy, nested=nested)
    original = source.read_bytes()
    order = [3, 2, 1, 0]
    independent(source, [0, 1, 2, 3], legacy)
    with closing(Session(source)) as session:
        live(session, [0, 1, 2, 3])
        session.edit("reverse", 1, Event(), None, first=0, last=3)
        live(session, order)
        session.save(target, Event())
    independent(target, order, legacy)
    with (
        closing(pdfium.PdfDocument(source)) as before,
        closing(pdfium.PdfDocument(target)) as after,
    ):
        assert len(before) == len(after) == 4
        for pos, station in enumerate(order):
            with closing(before[station]) as old, closing(after[pos]) as new:
                assert visual(old, True) == visual(new, True)
    assert source.read_bytes() == original


def test_prior_word_change_must_not_freeze_named_link_page_numbers(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source = tmp_path / "Register.pdf"
    register(source, legacy=False, nested=False)
    with closing(Session(source)) as session:
        # Text replacement consults page links on the same working revision.
        first = session.doc[0].get_text("words")[0]
        session.edit("replace", 0, Event(), None, rects=[first[:4]], value="Office")
        session.edit("reverse", 1, Event(), None, first=1, last=3)
        live(session, [0, 3, 2, 1])
