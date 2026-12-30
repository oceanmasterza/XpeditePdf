"""Indexed and exact hit comparisons on a mix of page dictionaries."""

import random
from contextlib import closing
from threading import Event

import pymupdf as pdf

from core.engine import Session


def test_page_number_extraction_matches_native_clipping(tmp_path):
    randomizer = random.Random(75342)
    path = tmp_path / "Survey labels.pdf"
    with pdf.open() as doc:
        hidden = doc.add_ocg("Hidden", on=False)
        for i in range(144):
            sheet = doc.new_page(width=590.25, height=815.5)
            x = randomizer.uniform(20.0, 35.0)
            sheet.insert_text((x, 175.55), f"Ridge labels  Echo  ID{i:04d}", fontname="cour")
            sheet.insert_text((100, 270), "Hidden", oc=hidden)
            sheet.insert_text((104, 185), "Roof", rotate=90, render_mode=3)
            sheet.insert_text((300, 203), "外 公園", fontname="china-s")
            if i % 4 == 0:
                sheet.add_freetext_annot((130, 300, 265, 360), "CheckPoint")
            elif i % 4 == 1:
                value = doc.get_new_xref()
                doc.update_object(value, "[]")
                doc.xref_set_key(sheet.xref, "Annots", f"{value} 0 R")
            if i % 7 == 0:
                doc.xref_set_key(sheet.xref, "MediaBox", "[-5 -17 640 840]")
            if i % 3:
                unit = randomizer.choice((1.0, 0.8, 1.333, 15))
                doc.xref_set_key(sheet.xref, "UserUnit", str(unit))
            clip = randomizer.uniform(21.5, 44.3)
            doc.xref_set_key(sheet.xref, "CropBox", f"[{clip:.7f} 7 580.75 802]")
            if i % 9 == 0:
                sheet.set_rotation(90)
        doc.save(path, garbage=3, deflate=True, use_objstms=1)
    before = path.read_bytes()
    with pdf.open(path) as reference, closing(Session(path)) as session:
        for term in ("Ridge", "Echo", "Hidden", "Roof", "公園", "CheckPoint", "ID0143"):
            expected = {}
            for n, page in enumerate(reference):
                hits = [list(rect * page.rotation_matrix) for rect in page.search_for(term)]
                if hits:
                    expected[n] = hits
            result = session.find(0, term, 1, Event(), print, all_pages=True)
            assert result == dict(pages=list(expected), total=len(reference)), term
            for index, boxes in expected.items():
                found = session.find(index, term, 1, Event(), print)
                assert found == dict(index=index, hits=boxes), (term, index)
    assert before == path.read_bytes()
