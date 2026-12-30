"""Document-wide counts, sliced page search and bounded skipping."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core.engine import Session
from core.search import PageIndex, token
from tests.test_search_review import fixture, ignore, oracle


def collect(session, query, *, offset=0, slice_ms=1, cancel=None):
    pages = []
    cancel = cancel or Event()
    while True:
        part = session.find(
            0, query, 1, cancel, ignore, offset=offset, slice_ms=slice_ms, all_pages=True
        )
        assert part["total"] == len(session.doc)
        assert len(part["pages"]) <= 2048
        limit = part.get("resume", len(session.doc))
        assert offset < limit <= len(session.doc)
        assert all(offset <= i < limit for i in part["pages"])
        pages.extend(part["pages"])
        if "resume" not in part:
            return pages
        offset = part["resume"]


def test_matching_pages_use_native_geometry_and_counts(tmp_path):
    path = fixture(tmp_path / "matches.pdf")
    before = path.read_bytes()
    with closing(Session(path)) as session:
        for query in (
            "absent",
            "echo",
            "Echo",
            "[pump]",
            "non breaking",
            "Éclair",
            "東京",
            "GhostLayer",
            "hyphenated",
            "next",
            "word. next",
        ):
            expected = [i for i, p in enumerate(session.doc) if p.search_for(query)]
            assert collect(session, query, slice_ms=0.000001) == expected
            for i in expected:
                hit = session.find(i, query, 1, Event(), ignore)
                assert hit == oracle(session.doc, i, query, 1)
    assert path.read_bytes() == before


def test_many_pages_wrap_slice_and_cancel(tmp_path):
    path = tmp_path / "frequent.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), "Recurring recurring")
        for _ in range(2080):
            doc.fullcopy_page(0)
        doc[333].insert_text((72, 134), "Rare")
        doc[1782].insert_text((72, 134), "Rare")
        doc.save(path)
    with closing(Session(path)) as session:
        assert collect(session, "none", slice_ms=None) == []
        partial = session.find(0, "recurring", 1, Event(), ignore, all_pages=True)
        assert partial == dict(pages=list(range(2048)), resume=2048, total=2081)
        assert collect(session, "recurring", offset=partial["resume"]) == list(range(2048, 2081))
        assert collect(session, "rare") == [333, 1782]
        for start, direction, offset in [
            (1, -1, 0),
            (502, -1, 300),
            (1980, 1, 10),
            (51, 1, 730),
            (333, 1, 1),
        ]:
            assert session.find(start, "rare", direction, Event(), ignore, offset=offset) == oracle(
                session.doc, start, "rare", direction, offset
            )
        signal = Event()
        with pytest.raises(InterruptedError):
            session.find(0, "none", 1, signal, lambda *_: signal.set(), all_pages=True)
        assert collect(session, "none") == []


def test_pages_track_content_and_order(session):
    assert collect(session, "Report 3") == [2]
    for action, kwargs, index, expected in [
        ("duplicate", {}, 2, [2, 3]),
        ("move", dict(target=0), 2, [0, 3]),
        ("undo", {}, 0, [2, 3]),
        ("redo", {}, 0, [0, 3]),
    ]:
        session.edit(action, index, Event(), ignore, **kwargs)
        assert collect(session, "Report 3") == expected


def test_native_fallback_on_unavailable_device(session, monkeypatch):
    expected = oracle(session.doc, 0, "Report 3", 1)

    def unavailable(*args):
        raise AttributeError("device unavailable")

    monkeypatch.setattr(PageIndex, "_extract", unavailable)
    assert session.find(0, "Report 3", 1, Event(), ignore) == expected
    assert collect(session, "Report 3") == [2]


def test_incomplete_block_cannot_exclude_unvisited_or_ambiguous_pages():
    idx = PageIndex(300)
    for i in reversed(range(128)):
        if i != 41:
            idx._record(i, b"other")
    assert not idx.excludes_block(0, token("secret"))
    idx._record(41, b"secret")
    assert not idx.excludes_block(0, token("secret"))
    assert idx.excludes_block(0, token("missing"))
    for i in range(128, 256):
        idx._record(i, b"\\u123" if i == 201 else b"other")
    assert not idx.excludes_block(128, token("never"))


def test_complete_unicode_escape_can_be_indexed_without_losing_hits():
    idx = PageIndex(128)
    for i in range(128):
        idx._record(i, b"\\u1234" if i == 41 else b"other")
    assert not idx.excludes_block(0, token("\u1234"))
    assert not idx.excludes(41, token("\u1234"))
    assert idx.excludes_block(0, token("missing"))


def test_interleaved_blocks_do_not_rescan_the_combined_buffer():
    idx = PageIndex(256)
    for page in range(128):
        for target in (page, page + 128):
            idx._record(target, b"secret" if target in (17, 255) else b"other")
    for start, match in [(0, 17), (128, 255)]:
        assert not idx.excludes_block(start, token("absent"))
        assert idx.excludes(start, token("secret"))
        assert not idx.excludes(match, token("secret"))
        assert not idx.excludes_block(start, token("secret"))


def test_invalid_search_offsets_rejected(session):
    for offset in (-1, len(session.doc) + 1, 1.5, True):
        with pytest.raises(ValueError, match="offset"):
            session.find(0, "secret", 1, Event(), ignore, offset=offset, all_pages=True)
    count = len(session.doc)
    assert session.find(0, "secret", 1, Event(), ignore, offset=count, all_pages=True) == dict(
        pages=[], total=count
    )
