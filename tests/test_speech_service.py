"""Local narration transport using synthetic voices and no audio endpoints."""

import json
import time
from functools import partial
from threading import Event

import pytest

from core.speech_service import WIRE_LIMIT, Playback, encode, profiles, serve, valid_text
from core.worker import DocumentWorker

AVAILABLE = [dict(id="local-one", name="Local test voice", language="en-US")]


def start(seq=1, text="The library opens today.", **changes):
    result = dict(action="speak", voice="local-one", seq=seq, text=text, rate=0)
    result.update(changes)
    return result


class Simulated:
    def __init__(self):
        self.current = "idle"
        self.closes = 0
        self.until = None

    def voices(self):
        return AVAILABLE

    def start(self, voice, text, rate, *, output):
        assert output == "memory" and self.current == "idle"
        assert voice == "local-one"
        self.current = "speaking"
        self.until = None
        if text == "quick":
            self.until = time.monotonic() + 0.05
        if text == "block":
            time.sleep(20)
        if text == "fault":
            raise RuntimeError("Do not echo this string.")

    def status(self):
        if self.until and self.current == "speaking" and time.monotonic() >= self.until:
            self.current = "completed"
        return self.current

    def pause(self):
        self.current = "paused"

    def resume(self):
        self.current = "speaking"

    def stop(self):
        self.current = "interrupted"

    def close(self):
        if self.current != "idle":
            self.closes += 1
            self.current = "idle"


def fake_process(pipe, cancel, discarded):
    serve(pipe, cancel, factory=Simulated, output="memory")


def memory_process(pipe, cancel, discarded):
    from core.speech_native import Voice

    serve(pipe, cancel, factory=Voice, output="memory")


@pytest.mark.parametrize(
    "bad",
    [None, "", " ", False, "\x00", "a" * 257, "\ud800", "a" * 255 + "🌊", "\u202ehello", "\t"],
)
def test_invalid_text_is_never_spoken(bad):
    assert not valid_text(bad)
    player = Playback(Simulated(), "memory")
    with pytest.raises(ValueError):
        player.handle(start(text=bad))
    assert player.voice.current == "idle"


def test_literal_text_and_utf16_boundaries():
    for value in ["<test>Hello</test>", "<speak>\nRead literally", "🌊" * 128, "a" * 256]:
        assert valid_text(value)
    with pytest.raises(ValueError):
        encode("a" * WIRE_LIMIT)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        [{}],
        AVAILABLE * 2,
        [dict(AVAILABLE[0], extra=1)],
        [dict(AVAILABLE[0], name="\x00")],
    ],
)
def test_voice_registry_bounds(bad):
    if bad == []:
        assert profiles(bad) == []
    else:
        with pytest.raises(ValueError):
            profiles(bad)


@pytest.mark.parametrize(
    "changes",
    [
        dict(seq=True),
        dict(seq=0),
        dict(seq=2**63),
        dict(voice="absent"),
        dict(rate=False),
        dict(rate=4),
        dict(output="speaker"),
        dict(action="pause"),
        dict(command="speak"),
    ],
)
def test_malformed_start_is_refused_without_activation(changes):
    player = Playback(Simulated(), "memory")
    with pytest.raises(ValueError):
        player.handle(start(**changes))
    assert player.voice.current == "idle"


def test_one_shot_state_and_late_controls_never_redirect():
    player = Playback(Simulated(), "memory")
    assert player.handle(dict(action="voices")) == dict(voices=AVAILABLE)
    assert player.handle(start()) == dict(seq=1, state="speaking")
    with pytest.raises(ValueError):
        player.handle(start(2))
    for action, state in [
        ("pause", "paused"),
        ("resume", "speaking"),
        ("interrupt", "interrupted"),
        ("resume", "interrupted"),
    ]:
        assert player.handle(dict(action=action, seq=1)) == dict(seq=1, state=state)
    assert player.voice.closes == 1
    with pytest.raises(ValueError):
        player.handle(start())
    player.handle(start(2))
    with pytest.raises(ValueError):
        player.handle(dict(action="interrupt", seq=1))
    assert player.voice.current == "speaking"
    player.voice.current = "completed"
    assert player.handle(dict(action="status", seq=2)) == dict(seq=2, state="completed")
    assert player.voice.closes == 2


class Messages:
    def __init__(self, *commands):
        self.items = iter(map(encode, commands))
        self.output = []
        self.closed = False

    def recv_bytes(self, limit):
        assert limit == WIRE_LIMIT
        return next(self.items)

    def send_bytes(self, data):
        self.output.append(data)

    def close(self):
        self.closed = True


def test_errors_omit_text_and_stop_owner():
    voice = Simulated()
    pipe = Messages(dict(action="voices"), start(text="fault"))
    serve(pipe, Event(), factory=lambda: voice, output="memory")
    assert [json.loads(m) for m in pipe.output] == [dict(voices=AVAILABLE), dict(problem="failed")]
    assert pipe.closed and voice.closes == 1


def exchange(proc, message):
    proc.pipe.send_bytes(encode(message))
    assert proc.pipe.poll(10)
    return json.loads(proc.pipe.recv_bytes(WIRE_LIMIT))


def test_real_spawn_isolates_speech_and_releases_job():
    worker = DocumentWorker(target=fake_process)
    try:
        call = partial(exchange, worker)
        assert call(dict(action="voices")) == dict(voices=AVAILABLE)
        assert call(start()) == dict(seq=1, state="speaking")
        assert call(dict(action="pause", seq=1)) == dict(seq=1, state="paused")
        assert call(dict(action="resume", seq=1)) == dict(seq=1, state="speaking")
        assert call(dict(action="interrupt", seq=1)) == dict(seq=1, state="interrupted")
    finally:
        worker.close()
    assert worker.closed


def test_real_local_voice_never_uses_speaker():
    import sys

    if sys.platform != "win32":
        pytest.skip("Windows SAPI only")
    proc = DocumentWorker(target=memory_process)
    try:
        reply = exchange(proc, dict(action="voices"))
        assert set(reply) == {"voices"}
        available = profiles(reply["voices"])
        if not available:
            pytest.skip("No supported local voice is installed")
        for n, voice in enumerate(available, 1):
            state = exchange(proc, start(n, voice=voice["id"]))
            deadline = time.monotonic() + 10
            while state.get("state") == "speaking":
                assert time.monotonic() < deadline
                time.sleep(0.02)
                state = exchange(proc, dict(action="status", seq=n))
            assert state == dict(seq=n, state="completed")
    finally:
        proc.close()
