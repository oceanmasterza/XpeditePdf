"""Non-ASCII and punctuation searches must keep native image safeguards."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core import search_images
from core.engine import Session


@pytest.fixture
def sheets(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr("core.search.IMAGE_PAGE_BYTES", 0)
    path = tmp_path / "images.pdf"
    with pdf.open() as doc:
        pixels = pdf.Pixmap(pdf.csRGB, 8, 8, b"\x01\x02\x03" * 64, False)
        for i in range(3):
            page = doc.new_page(width=480, height=360)
            page.insert_image(pdf.Rect(45, 70, 260, 210), pixmap=pixels)
            if i == 1:
                [ref] = page.get_contents()
                tag = "Actualité".encode("utf-16-be").hex()
                doc.update_stream(
                    ref,
                    f"/Span << /ActualText <feff{tag}> >>BDC\n".encode()
                    + doc.xref_stream(ref)
                    + b"\nEMC\n",
                )
            page.insert_text((30, 50), "café ++", render_mode=3)
            if i == 2:
                page.insert_text((30, 104), "東京", fontname="china-s")
                page.set_rotation(90)
        doc.save(path)
    before = path.read_bytes()
    with pdf.open(path) as reference, closing(Session(path)) as session:
        yield session, reference
    assert path.read_bytes() == before


@pytest.mark.parametrize("query", ["Actualité", "++", "café", "東京", "不存在"])
def test_unicode_and_unkeyed_queries_keep_guard_and_native_rectangles(sheets, query, monkeypatch):
    session, reference = sheets
    calls = []
    native = search_images.text_only

    def trace(*args):
        text = native(*args)
        calls.append(text is not None)
        return text

    monkeypatch.setattr(search_images, "text_only", trace)
    matches = {}
    for i, page in enumerate(reference):
        if hits := page.search_for(query):
            matches[i] = [list(rect * page.rotation_matrix) for rect in hits]
    assert bool(matches) == (query != "不存在")
    result = session.find(0, query, 1, Event(), lambda *_: None, all_pages=True)
    assert result == dict(pages=list(matches), total=3)
    assert calls == [True, False]  # Plain image, marked image, then native rotated fallback.
    assert (session._index is None) == (query == "++")
    for i, rects in matches.items():
        assert session.find(i, query, 1, Event(), lambda *_: None) == dict(index=i, hits=rects)


def test_unkeyed_cancel_does_not_modify_index(sheets, monkeypatch):
    session, _ = sheets
    assert not session.find(0, "missing", 1, Event(), lambda *_: None)["hits"]
    index = session._index
    before = bytes(index.spans), bytes(index.data)
    native = search_images.text_only
    cancel = Event()

    def stop(*args):
        text = native(*args)
        cancel.set()
        return text

    with monkeypatch.context() as m:
        m.setattr(search_images, "text_only", stop)
        with pytest.raises(InterruptedError):
            session.find(0, "café", 1, cancel, lambda *_: None, all_pages=True)
    assert session.find(0, "東京", 1, Event(), lambda *_: None)["index"] == 2
    assert session._index is index
    assert (bytes(index.spans), bytes(index.data)) == before
