"""Keep document, journal and caches isolated across candidate rendering."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core.engine import Session


def test_preview_preserves_live_search_redo_and_checkpoint(session, tmp_path, source, monkeypatch):
    original = source.read_bytes()
    signal = Event()

    def edit(kind, **params):
        return session.edit(kind, 0, signal, lambda *_: None, **params)

    edit("rotate", angle=90)
    edit("rotate", angle=90)
    edit("undo")
    words = session.render(0, 1)[0]["words"]
    rects = [w[:4] for w in words if w[4] in ("library", "is")]
    query = session.find(0, "library", 1, signal, lambda *_: None)
    cache = session._index
    current, state = session.doc, session.state()
    (checkpoint,) = tmp_path.rglob("*.dpapi")
    journal = checkpoint.read_bytes()
    history = list(session.past), list(session.future)
    info = session.text_info(0, rects, signal)
    assert info["text"] == "library is" and "rotated page" in info["note"]
    meta, raster = session.text_preview(0, rects, "club is", signal)
    assert (meta["font"], meta["size"]) == ("Helvetica", 14)
    assert 0 < raster.width <= 2002 and 0 < raster.height <= 702
    assert raster.n == 3 and len(raster.samples) == raster.width * raster.height * 3
    original_apply = session._apply

    def cancel(doc, op, flag):
        original_apply(doc, op, flag)
        if op["kind"] == "replace":
            assert "club is" in doc[0].get_text()
            flag.set()

    with monkeypatch.context() as patch:
        patch.setattr(session, "_apply", cancel)
        with pytest.raises(InterruptedError):
            session.text_preview(0, rects, "club is", signal)
    signal.clear()
    assert current is session.doc and cache is session._index
    assert query == session.find(0, "library", 1, signal, lambda *_: None)
    assert session.doc[0].rotation == 90 and session.state() == state
    assert history == (session.past, session.future)
    assert list(tmp_path.rglob("*.dpapi")) == [checkpoint] and journal == checkpoint.read_bytes()
    output = edit("replace", rects=rects, value="club is")
    words = session.render(0, 1)[0]["words"]
    assert output["selection"] == [w for w in words if w[4] in ("club", "is")]
    assert not session.future and source.read_bytes() == original


@pytest.mark.parametrize("token", [r"[\()]TJ", "(Q)Tj", "%BT", "/F#1", "‘€’"])
def test_literals_cannot_inject_operators(tmp_path, token):
    source = tmp_path / "input.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((50, 100), "Before TARGETWORD After", fontsize=16)
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        word = session.render(0, 1)[0]["words"][1]
        result = session.edit("replace", 0, Event(), lambda *_: None, rects=[word[:4]], value=token)
        assert [item[4] for item in result["selection"]] == [token]
        copy = tmp_path / "result.pdf"
        session.save(copy, Event())
    page = PdfReader(copy, strict=True).pages[0]
    assert page.extract_text().split() == ["Before", token, "After"]
    assert [op for _, op in page.get_contents().operations].count(b"TJ") == 1
    assert source.read_bytes() == original
