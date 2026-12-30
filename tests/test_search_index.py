"""Bounds, cancellation and lifetime tests for native search acceleration."""

import json
import sys
from collections import deque
from threading import Event

import pymupdf as pdf

from core import worker
from core.search import PageIndex, token


def test_repeated_miss_skips_parsing_and_match_still_uses_native(session, monkeypatch):
    called = []
    # Count both native routes, including the public page wrapper.
    original = pdf.extra.page_get_textpage
    content = PageIndex._content

    def trace_content(self, doc, index):
        called.append(index)
        return content(self, doc, index)

    def trace(page, *args, **kwargs):
        called.append(page.m_internal.number)
        return original(page, *args, **kwargs)

    monkeypatch.setattr(pdf.extra, "page_get_textpage", trace)
    monkeypatch.setattr(PageIndex, "_content", trace_content)

    def find(query):
        return session.find(0, query, 1, Event(), lambda *_: None)

    assert not find("missing")["hits"] and called == [0, 1, 2]
    called.clear()
    assert not find("absent")["hits"] and not called
    assert find("field report 3")["index"] == 2 and called == [2]
    called.clear()
    assert not find("report 3.")["hits"] and called == [2]
    called.clear()
    assert not find("École")["hits"] and not called
    session.edit("rotate", 0, Event(), lambda *_: None, angle=90)
    assert session._index is None


def test_budget_exhaustion_falls_back_without_dropping_hits():
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((20, 40), "0123456789" * 8)
        index = PageIndex(2000000, budget=8192)
        first = page.search_for("0123")
        assert first
        for number in range(1200):
            assert index.search(page, number, "0123") == first
            assert not index.excludes(number, token("0123"))
        assert index.excludes(0, token("Missing"))
        assert not index.excludes(1199, token("Missing"))
        assert sum(sys.getsizeof(x) for x in (index.data, index.spans, index.blocks)) <= 8192
        assert not index.excludes(0, token("###"))


def test_large_background_header_keeps_worker_alive(source, monkeypatch):
    # Bound the frame far below production size to exercise overflow with
    # the same page and confirm later jobs still receive valid replies.
    monkeypatch.setattr(worker, "MAX_HEADER_BYTES", 320)
    requests = deque(
        [
            dict(action="open", path=str(source)),
            dict(action="prefetch", index=0, zoom=1, preview=True),
            dict(action="find", index=0, query="report", direction=1),
            dict(action="stop"),
        ]
    )

    class Pipe:
        messages = []

        def recv_bytes(self):
            return json.dumps(requests.popleft()).encode()

        def send_bytes(self, value):
            self.messages.append(json.loads(value))

        def close(self):
            pass

    pipe = Pipe()
    worker.run(pipe, Event())
    opened, missed, found = pipe.messages
    assert opened["data"]["count"] == 3
    assert "too much" in missed["error"].lower()
    assert found["data"]["hits"]
