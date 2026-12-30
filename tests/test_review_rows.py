"""Compact worker review batches, including cancellation after a partial send."""

import base64
import json
import struct
from contextlib import closing
from threading import Event
from types import SimpleNamespace

import pymupdf as pdf
import pytest

from core import page_review
from core import review_rows as wire
from core.engine import Session


def _read(frames):
    rows = []
    for i, frame in enumerate(frames):
        assert set(frame) == {"review_rows", "offset"}
        assert frame["offset"] == len(rows) == i * 4096
        message = json.loads(json.dumps(frame))
        data = base64.b64decode(message["review_rows"], validate=True)
        assert 0 < len(data) <= 4096 * 8
        rows.extend(struct.iter_unpack("<Ii", data))
    return rows


def test_real_detector_edits_scans_skipped_and_repeats(tmp_path):
    source = tmp_path / "mixed sheets.pdf"
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page()
        white = pdf.Pixmap(pdf.csGRAY, pdf.IRect(0, 0, 64, 90), False)
        white.clear_with(255)
        page.insert_image(page.rect, pixmap=white, keep_proportion=False)
        doc.new_page().insert_text((50, 70), "Meeting room")
        doc.new_page().add_text_annot((80, 100), "Note")
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        session.edit("duplicate", 2, Event(), lambda *_: None)
        previous = session.past[:]
        revision = session.revision
        direct = page_review.review(session, Event(), None, revision=revision)
        assert direct["rows"] == [[0, "empty", -1], [1, "white", -1], [3, "repeat", 2]]
        frames = []
        terminal = wire.collect(frames.append, session, Event(), None, revision=revision)
        assert _read(frames) == [(0, -1), (1, -2), (3, 2)]
        assert terminal == dict(total=5, skipped=1, extra=0, revision=revision, review_count=3)
        assert session.revision == revision and session.past == previous
    assert source.read_bytes() == original


def test_no_suggestions_need_only_terminal(session):
    frames = []
    terminal = wire.collect(frames.append, session, Event(), None, revision=0)
    assert not frames
    assert terminal == dict(total=3, skipped=0, extra=0, revision=0, review_count=0)


def test_packed_batches_beyond_list_limit_and_counting_overflow(monkeypatch):
    assert wire.PAIR.size == 8 and wire.BATCH == 4096
    assert wire.MAX_ROWS == 1_000_000 and page_review.MAX_ROWS == 20_000
    assert len(wire._Packed(1_000_001).data) == 8_000_000
    # Exercise real batch boundaries and overflow with a short simulated scan.
    limit = 5 * wire.BATCH + 1
    monkeypatch.setattr(wire, "MAX_ROWS", limit)

    class Sheets:
        permissions = pdf.PDF_PERM_COPY

        def __len__(self):
            return limit + 4

    def suggestion(self, doc, index, cancel):
        if index == len(doc) - 1:
            raise ValueError
        if index:
            return [index, "repeat", 0]

    monkeypatch.setattr(page_review._Index, "check", suggestion)
    session = SimpleNamespace(
        doc=Sheets(), revision=4, reason="", authenticated=False, unchanged=lambda: None
    )
    direct = page_review.review(session, Event(), None, revision=4)
    assert len(direct["rows"]) == 20_000 and direct["extra"] == limit + 2 - 20_000
    del direct
    frames = []
    result = wire.collect(frames.append, session, Event(), None, revision=4)
    assert result == dict(total=limit + 4, skipped=1, extra=2, revision=4, review_count=limit)
    assert len(frames) == 6 and _read(frames) == [(i, 0) for i in range(1, limit + 1)]


@pytest.mark.parametrize(
    "change,error",
    [
        ("first", InterruptedError),
        ("last", InterruptedError),
        ("revision", ValueError),
        ("copy", ValueError),
        ("stamp", RuntimeError),
        ("pipe", BrokenPipeError),
    ],
)
def test_invalidated_send_cannot_commit(tmp_path, monkeypatch, change, error):
    monkeypatch.setattr(wire, "BATCH", 2)
    path = tmp_path / "blank.pdf"
    with pdf.open() as doc:
        for _ in range(3):
            doc.new_page()
        doc.save(path)
    offsets, cancel = [], Event()

    def send(frame):
        offsets.append(frame["offset"])
        if change == "first":
            cancel.set()
        elif change == "pipe":
            raise BrokenPipeError
        elif len(offsets) == 2:
            if change == "last":
                cancel.set()
            elif change == "revision":
                session.revision += 1
            elif change == "copy":
                session.authenticated = True
            elif change == "stamp":
                session.stamp = ()

    with closing(Session(path)) as session:
        with pytest.raises(error):
            wire.collect(send, session, cancel, None, revision=0)
        assert offsets == ([0] if change in ("first", "pipe") else [0, 2])
        assert not session.past and not session.doc.is_dirty
