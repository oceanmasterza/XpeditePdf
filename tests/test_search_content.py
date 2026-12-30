"""Content-only extraction must retain native page geometry and text semantics."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core.engine import Session
from core.search import PageIndex
from tests.test_search_images import CASES, create


def test_content_keeps_replacement_text_and_defers_appearances(tmp_path, monkeypatch):
    path = tmp_path / "tagged.pdf"
    create(path, CASES)
    before = path.read_bytes()
    original = PageIndex._content
    seen = []

    def trace(self, document, index):
        seen.append(index)
        return original(self, document, index)

    monkeypatch.setattr(PageIndex, "_content", trace)
    with pdf.open(path) as reference, closing(Session(path)) as session:
        for query in ("TargetOne", "InvisibleLayer", "OriginalText", "Field report"):
            expected = {}
            for i, page in enumerate(reference):
                if hits := page.search_for(query):
                    expected[i] = [list(r * page.rotation_matrix) for r in hits]
            result = session.find(0, query, 1, Event(), lambda *_: None, all_pages=True)
            assert result == dict(pages=list(expected), total=len(reference))
            if query == "TargetOne":
                assert len(expected) == len(CASES) - 1
                assert seen == [
                    i for i, mode in enumerate(CASES) if mode not in {"annotation", "widget"}
                ]
            for i, hits in expected.items():
                assert session.find(i, query, 1, Event(), lambda *_: None) == dict(
                    index=i, hits=hits
                )
    assert path.read_bytes() == before


def test_inherited_rotation_skips_content_and_direct_zero_overrides(tmp_path, monkeypatch):
    path = tmp_path / "rotations.pdf"
    with pdf.open() as doc:
        for i in range(2):
            page = doc.new_page()
            page.insert_text((35, 80), "公園", fontname="china-s")
            if i == 0:
                parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
                doc.xref_set_key(parent, "Rotate", "90")
                doc.update_object(page.xref, doc.xref_object(page.xref).replace("/Rotate 0", ""))
            else:
                doc.xref_set_key(page.xref, "Rotate", "0")
        doc.save(path)
    called = []
    cancel = Event()
    native = PageIndex._content

    def interrupt(self, document, index):
        called.append(index)
        text = native(self, document, index)
        if len(called) == 1:
            cancel.set()
        return text

    monkeypatch.setattr(PageIndex, "_content", interrupt)
    with pdf.open(path) as reference, closing(Session(path)) as session:
        assert [p.rotation for p in reference] == [90, 0]
        with pytest.raises(InterruptedError):
            session.find(0, "公園", 1, cancel, lambda *_: None, all_pages=True)
        assert called == [1]
        for i, page in enumerate(reference):
            hits = [list(r * page.rotation_matrix) for r in page.search_for("公園")]
            assert hits
            assert session.find(i, "公園", 1, Event(), lambda *_: None) == dict(index=i, hits=hits)
        # The completed entry survives cancellation. Positive geometry is
        # still recomputed with the standard native search.
        assert called == [1]
