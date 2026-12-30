"""Only deliver complete, checked worker reports to the active page review."""

import json
from base64 import b64encode
from types import SimpleNamespace

import pytest

from apps.bridge import Bridge, Receiver
from apps.review_rows import PreparedReview, ReviewBatches
from core.review_rows import BATCH, EMPTY, PAIR, WHITE
from tests.test_field_rows import response, row, run


def frame(raw, offset=0):
    return dict(offset=offset, review_rows=b64encode(raw).decode("ascii"))


def finish(count, **options):
    data = dict(total=max(10, count), revision=0, skipped=0, extra=0, review_count=count)
    data.update(options)
    return response(data)


def block(start, count):
    return b"".join(PAIR.pack(i, EMPTY if i % 2 else WHITE) for i in range(start, start + count))


@pytest.mark.parametrize("amount", [0, 1, BATCH - 1, BATCH, BATCH + 1, 100_000])
def test_batched_count_and_last_row(amount):
    data = block(0, amount)
    chunks = [frame(data[i * 8 : (i + BATCH) * 8], i) for i in range(0, amount, BATCH)]
    (reply,) = run(*chunks, finish(amount))
    value = reply["data"]
    assert isinstance(value, PreparedReview) and len(value.rows) == amount
    assert isinstance(value.rows.content, bytes) and value.rows.content == data
    with pytest.raises(IndexError):
        _ = value.rows[amount]
    if amount:
        assert value.rows[0] == (0, "white", -1)
        assert value.rows[amount - 1] == (amount - 1, "white" if amount % 2 else "empty", -1)


@pytest.mark.parametrize(
    "item",
    [
        frame(b""),
        frame(b"1"),
        frame(block(0, BATCH + 1)),
        frame(block(0, 1), False),
        frame(block(0, 1), 1),
        frame(block(0, 1), BATCH),
        frame(PAIR.pack(2**31 - 1, EMPTY)),
        frame(PAIR.pack(1, -3)),
        frame(PAIR.pack(3, 3)),
        frame(PAIR.pack(1, 2)),
        frame(block(4, 1) + block(3, 1)),
        frame(block(0, 1) * 2),
        dict(review_rows="...", offset=0),
        dict(review_rows=3, offset=0),
        dict(review_rows="AA==", offset=0, extra=True),
    ],
)
def test_invalid_frame_never_emitted(item):
    assert run(item, finish(1)) == []


@pytest.mark.parametrize(
    "item",
    [
        {"form_rows": [row(0)]},
        frame(block(1, 1), 1),
        frame(block(1, 1)),
        {"progress": [1, 3]},
        dict(data=finish(1)["data"], pixels=True),
        finish(0),
        finish(True),
        finish(1, revision=False),
        finish(1, skipped=-1),
        finish(1, extra=1),
        finish(1, skipped=10),
        finish(1, total=0),
        finish(1, total=2**31),
        finish(1, unexpected=True),
        response({"rows": []}),
    ],
)
def test_reject_interleaved_or_missing_end(item):
    assert run(frame(block(0, 1)), item, finish(1)) == []


def test_abort_and_start_again():
    error = {"error": "Cancelled"}
    failure, reply = run(frame(block(0, 2)), error, frame(PAIR.pack(7, 2)), finish(1))
    assert failure == error and list(reply["data"].rows) == [(7, "repeat", 2)]
    assert run({"form_rows": [row(0)]}, frame(block(0, 1)), finish(1)) == []


def test_fatal_source_error_stops_without_a_second_disconnect():
    events = []
    frames = iter((frame(block(0, 1)), {"source_failed": True}))
    receiver = Receiver(SimpleNamespace(recv_bytes=lambda _: json.dumps(next(frames)).encode()))
    receiver.response.connect(events.append)
    receiver.lost.connect(lambda: events.append("disconnected"))
    receiver.run()
    assert events == [{"source_failed": True}]


def test_invalid_indices_across_chunks():
    prefix = frame(block(0, BATCH))
    assert run(prefix, frame(block(BATCH - 1, 1), BATCH), finish(BATCH + 1)) == []
    assert run(prefix, frame(block(BATCH + 1, 1), BATCH), finish(BATCH + 1)) == []


def test_count_overflow(monkeypatch):
    monkeypatch.setattr("apps.review_rows.MAX_ROWS", 3)
    (msg,) = run(frame(block(0, 3)), finish(3, extra=5, skipped=2))
    assert msg["data"].extra == 5
    assert run(frame(block(0, 4)), finish(4)) == []
    with pytest.raises(ValueError):
        ReviewBatches().finish(dict(total=3, extra=1, skipped=2, revision=0, review_count=0))


@pytest.mark.parametrize("action", ["render", "form_fields", "page_review"])
def test_wrong_operation_does_not_receive_report(action):
    bridge = Bridge()
    bridge.active = action
    bridge.current = lambda *_: pytest.fail("Cross-operation result")
    notices = []
    bridge.fatal.connect(notices.append)
    if action == "page_review":
        bridge.receive(response(dict(rows=[])))
    else:
        (reply,) = run(finish(0))
        bridge.receive(reply)
    assert notices and bridge.dead


@pytest.mark.parametrize("last", [finish(0), {"error": "Cancelled"}])
def test_duplicate_terminal_cannot_call_a_missing_callback(last):
    bridge = Bridge()
    bridge.active = "page_review"
    received = []
    bridge.current = received.append
    for reply in run(finish(0), last):
        bridge.receive(reply)
    assert bridge.dead and len(received) == 1
