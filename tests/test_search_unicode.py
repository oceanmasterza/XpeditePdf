"""Native oracle for escaped Unicode, compact collisions and exact re-search."""

import sys
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core.engine import Session
from core.search import PageIndex, token


def marked(path, texts):
    with pdf.open() as doc:
        for i, text in enumerate(texts):
            page = doc.new_page(width=360, height=190)
            page.insert_text((24, 60), "abcdefghij")
            (ref,) = page.get_contents()
            tag = text.encode("utf-16-be").hex()
            doc.update_stream(
                ref,
                f"/Span << /ActualText <feff{tag}> >>BDC\n".encode()
                + doc.xref_stream(ref)
                + b"\nEMC\n",
            )
            page.set_rotation(90 * (i % 4))
        doc.save(path, no_new_id=True)


def find(session, query, **options):
    return session.find(0, query, 1, Event(), lambda *_: None, all_pages=True, **options)


def test_mixed_script_candidates_match_original_native_search(tmp_path):
    source = tmp_path / "letters.pdf"
    spacing = ["Start" + ch + "End" for ch in "\xa0\u2028\u2029\t\r\n "]
    cases = spacing + [
        r"Start\u00a0End",
        r"C:\東京\Archive",
        "東京",
        "公園",
        "Café",
        "CAFÉ",
        "Cafe\u0301",
        "\U0001f320",
        "Ελλάδα",
        "Слава",
        "كتب",
        "東京-42",
        "東京42",
        "!",
        "35.2 °C",
    ]
    marked(source, cases)
    before = source.read_bytes()
    with pdf.open(source) as original, closing(Session(source)) as session:
        # The native byte scanner can begin on a continuation byte. A literal
        # replacement character can match even if none occurs in the text.
        assert original[cases.index("東京")].search_for("\ufffd京")
        assert not token("\ufffd京")
        for query in ("missing", *cases, "Start End", "\ufffd京", "é", "É", "京", "東京", "°C"):
            expected = {}
            for i, page in enumerate(original):
                rects = page.search_for(query)
                if rects:
                    expected[i] = [list(rect * page.rotation_matrix) for rect in rects]
            if query == "Start End":
                assert set(expected) == set(range(len(spacing)))
            assert find(session, query) == dict(pages=list(expected), total=len(cases)), query
            for i, hits in expected.items():
                assert session.find(i, query, 1, Event(), lambda *_: None) == dict(
                    index=i, hits=hits
                )
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    "raw", [b"a\\word", b"a\\uA", b"\\U00110000", b"\\ufffd", b"\\u0000", b"\0", b"a\xff"]
)
def test_uncertain_buffer_falls_back(raw):
    index = PageIndex(1)
    index._record(0, raw)
    assert not index.excludes(0, token("missing"))


def test_escaped_matching_pages_skip_complete_blocks_and_revisit_collisions(tmp_path, monkeypatch):
    source = tmp_path / "blocks.pdf"
    marked(source, ["東京-42"] * 128 + ["東京42"])
    called = []
    native = PageIndex.lookup

    def trace(self, doc, index, *args):
        called.append(index)
        return native(self, doc, index, *args)

    monkeypatch.setattr(PageIndex, "lookup", trace)
    with closing(Session(source)) as session:
        assert find(session, "東京42")["pages"] == [128]
        assert len(called) == 129
        called.clear()
        assert not find(session, "京都")["pages"] and not called
        assert find(session, "東京-42")["pages"] == list(range(128))
        assert token("東京42") == token("東京-42")
        assert find(session, "東京42")["pages"] == [128]
        assert session.find(0, "東京42", -1, Event(), lambda *_: None)["index"] == 128


def test_repeat_list_reuses_answers_but_recomputes_rectangles(tmp_path, monkeypatch):
    source = tmp_path / "letters.pdf"
    marked(source, ["東京42", "東京-42", "東京42"])
    calls = []
    original = PageIndex._lookup

    def traced(self, doc, index, *args):
        calls.append(index)
        return original(self, doc, index, *args)

    monkeypatch.setattr(PageIndex, "_lookup", traced)
    with closing(Session(source)) as session:
        assert find(session, "東京42")["pages"] == [0, 2] and calls == [0, 1, 2]
        calls.clear()
        assert find(session, "東京42")["pages"] == [0, 2] and not calls
        assert session.find(0, "東京42", 1, Event(), lambda *_: None)["hits"] and calls == [0]
        calls.clear()
        assert find(session, "東京-42")["pages"] == [1] and calls == [0, 1, 2]
        cancel = Event()
        with pytest.raises(InterruptedError):
            session.find(0, "東京42", 1, cancel, lambda *_: cancel.set(), all_pages=True)
        assert find(session, "東京42")["pages"] == [0, 2]
        session.edit("delete", 0, Event(), lambda *_: None)
        assert find(session, "東京42")["pages"] == [1]
        session.edit("undo", 0, Event(), lambda *_: None)
        assert find(session, "東京42")["pages"] == [0, 2]


def test_query_and_index_stay_bounded(monkeypatch):
    index = PageIndex(2000000, budget=8192)
    monkeypatch.setattr(PageIndex, "_lookup", lambda *_: True)
    for page in range(index.pages):
        index._record(page, b"123" * 10)
        assert index.lookup(None, page, "東京42", token("東京42"), True)
    assert (
        sum(
            sys.getsizeof(x)
            for x in (index.data, index.blocks, index.spans, index.membership, index.last_query)
        )
        <= 8192
    )
    long = "東京" * 1000
    assert index.lookup(None, 0, long, token(long), True)
    assert index.last_query != "東京" * 1000


def test_large_escaped_page_does_not_exhaust_index_for_other_sheets(monkeypatch):
    from core import search

    def unexpected(_):
        pytest.fail("Huge escaped text should bypass decoding")

    idx = PageIndex(2)
    monkeypatch.setattr(search, "_escaped_key", unexpected)
    idx._record(0, b"\\u00e9" * 350000)
    idx._record(1, b"ordinary")
    assert not idx.excludes(0, token("é"))
    assert idx.excludes(1, token("é"))
    assert len(idx.data) < 100


def test_failed_lookup_is_unknown_and_long_query_does_not_replace_short_one(monkeypatch):
    idx = PageIndex(2)
    answers = iter([InterruptedError(), True, False])

    def result(*_):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(PageIndex, "_lookup", result)

    def look(term):
        return idx.lookup(None, 0, term, token(term), True)

    with pytest.raises(InterruptedError):
        look("café")
    assert idx.membership[0] == 0
    assert look("café")
    assert not look("café" * 40)
    assert look("café")
    assert idx.membership[1] == 0
