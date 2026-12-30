"""All-or-nothing batch transport for large field lists."""

import gc
import json
import weakref
from threading import Event
from types import SimpleNamespace

import pytest

from apps.bridge import Bridge, Receiver
from apps.field_rows import FieldBatches, Prepared, verified
from core.worker import FIELD_BATCH, send_form_rows


def row(i):
    return dict(
        index=i,
        rect=[2, 4, 30, 18],
        name=f"Record {i}",
        kind="Text box",
        label="",
        read_only=False,
        required=False,
    )


def run(*messages):
    replies = iter(messages)

    def receive(limit):
        value = next(replies, None)
        if value is None:
            raise EOFError
        wire = json.dumps(value).encode("utf8")
        assert len(wire) <= limit
        return wire

    receiver = Receiver(SimpleNamespace(recv_bytes=receive))
    output = []
    receiver.response.connect(output.append)
    receiver.lost.connect(lambda: output.append("disconnected"))
    receiver.run()
    assert output.pop() == "disconnected"
    return output


def response(data):
    return dict(data=data, pixels=False)


@pytest.mark.parametrize("count", [0, 1, FIELD_BATCH, FIELD_BATCH + 1, 2 * FIELD_BATCH, 4097])
def test_chunked_roundtrip_identical_to_direct_validation(count):
    data = dict(fields=[row(i) for i in range(count)], warnings=["Check fields."])
    messages = []
    checked = []
    session = SimpleNamespace(unchanged=lambda: checked.append(True))
    reply = send_form_rows(messages.append, session, data, Event())
    assert bool(checked) == (count > FIELD_BATCH) == bool(messages)
    assert all(0 < len(batch["form_rows"]) <= FIELD_BATCH for batch in messages)
    (result,) = run(*messages, response(reply))
    assert verified(result["data"], count) == verified(data, count)
    assert isinstance(result["data"], Prepared) == (count > FIELD_BATCH)
    if count:
        with pytest.raises(ValueError):
            verified(result["data"], count - 1)


def test_idle_receiver_releases_completed_inventory_before_waiting_for_more_bytes():
    # A real pipe may stay blocked indefinitely after the user closes the dialog.
    frames = iter(
        [
            {"form_rows": [row(0)] * FIELD_BATCH},
            {"form_rows": [row(1)]},
            response(dict(field_count=FIELD_BATCH + 1, warnings=[])),
        ]
    )
    markers, released = [], []

    class TrackedName(str):
        pass

    def consume(packet):
        fields = packet["data"].fields
        name = TrackedName(fields[0].name)
        fields[0] = fields[0]._replace(name=name)
        markers.append(weakref.ref(name))

    def receive(limit):
        frame = next(frames, None)
        if frame is not None:
            return json.dumps(frame).encode()
        gc.collect()
        released.append(len(markers) == 1 and markers[0]() is None)
        raise EOFError

    receiver = Receiver(SimpleNamespace(recv_bytes=receive))
    receiver.response.connect(consume)
    receiver.run()
    assert released == [True]


def test_interrupted_partial_list_must_not_survive_or_leak_into_next_callback():
    messages = []
    stop = Event()

    def send(batch):
        messages.append(batch)
        stop.set()

    session = SimpleNamespace(unchanged=lambda: pytest.fail("cancelled transfer"))
    with pytest.raises(InterruptedError):
        send_form_rows(send, session, dict(fields=[row(0)] * 2000, warnings=[]), stop)
    assert len(messages) == 1 and not run(*messages)
    error = {"error": "Field search cancelled."}
    following = response({"revision": 1})
    assert run(*messages, error, following) == [error, following]


@pytest.mark.parametrize(
    "tail",
    [
        {"form_rows": []},
        {"form_rows": [row(1)] * 513},
        {"form_rows": [row(0)]},
        {"form_rows": [dict(row(3), value="private")]},
        response({"field_count": 512, "warnings": []}),
        response({"field_count": 514, "warnings": []}),
        response({"field_count": True, "warnings": []}),
        {"data": {"field_count": 513, "warnings": []}, "pixels": True},
        {"progress": [1, 3]},
    ],
)
def test_incomplete_out_of_order_or_malformed_batches_are_discarded(tail):
    batch = {"form_rows": [row(1)] * FIELD_BATCH}
    final = response({"field_count": 513, "warnings": []})
    assert run(batch, tail, final) == []


def test_budget_spans_the_whole_inventory():
    pending = FieldBatches()
    pending.extend([row(1)] * FIELD_BATCH)
    pending.remaining = 1
    with pytest.raises(ValueError):
        pending.extend([row(2)])


def test_response_cannot_be_delivered_as_a_render_job():
    bridge = Bridge()
    notices = []
    bridge.active = "render"
    bridge.current = lambda _: pytest.fail("misrouted batch")
    bridge.fatal.connect(notices.append)
    bridge.receive(response(Prepared([row(0)], [], 0)))
    assert notices and bridge.dead
