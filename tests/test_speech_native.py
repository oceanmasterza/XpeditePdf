"""Small synthetic, memory-only smoke checks. Never invoke a playback endpoint."""

import ctypes as c
import io
import sys
import threading
import time
import wave
from array import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import pytest

from core import speech_native as speech

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or c.sizeof(c.c_void_p) != 8,
    reason="Requires Windows x64 SAPI desktop voices",
)
TEXT = "The green lighthouse welcomed a small boat at dusk."
LONG = ("The quiet harbour opened after the storm. " * 6).strip()


@pytest.fixture(autouse=True)
def no_device_call(monkeypatch):
    # No test in this module may invoke the real playback export.
    loader = speech._bind

    def silent(path):
        dll = loader(path)
        dll.speech_start_speaker = lambda *args: pytest.fail("Unexpected device request")
        return dll

    monkeypatch.setattr(speech, "_bind", silent)


def test_endpoint_failure_uses_only_a_stub(monkeypatch):
    # No DLL is loaded. The stub deliberately lacks the ordinary memory path.
    def unavailable(*args):
        return c.c_int32(0x80045078).value

    fake = SimpleNamespace(speech_start_speaker=unavailable)
    monkeypatch.setattr(speech, "_bind", lambda path: fake)
    instance = speech.Voice()
    with pytest.raises(speech.SpeechError) as caught:
        instance.start(next(iter(speech._PROFILES)), TEXT, output="speaker")
    assert caught.value.code == "endpoint"
    assert caught.value.operation == "start_speaker"
    assert caught.value.hresult == 0x80045078
    instance.close()


@pytest.fixture
def voice():
    instance = speech.Voice()
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture(params=tuple(speech._PROFILES))
def key(voice, request):
    if request.param not in {item["id"] for item in voice.voices()}:
        pytest.skip("This desktop voice is not installed")
    return request.param


def owner_thread(test):
    """Simulate the dedicated speech worker even in a Qt-initialized test process."""

    def run(key):
        def exercise():
            with closing(speech.Voice()) as instance:
                test(instance, key)

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(exercise).result(timeout=12)

    run.__name__ = test.__name__
    return run


def complete(voice):
    deadline = time.monotonic() + 5
    while voice.status() == "speaking":
        assert time.monotonic() < deadline
        time.sleep(0.010)
    assert voice.status() == "completed"
    assert not voice.pause() and not voice.resume() and not voice.stop()
    assert voice.status() == "completed"


def test_adapter_origin():
    from tools.build_speech import SPEECH, digest, inspect_dll

    path = speech.runtime_path()
    assert path == SPEECH / "pdfspeech.dll"
    assert digest(path) == speech.ADAPTER
    inspect_dll(path)


def test_missing_or_corrupt_frozen_dll(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert speech.runtime_path() == tmp_path / "pdfspeech.dll"
    with pytest.raises(speech.SpeechError) as caught:
        speech.Voice()
    assert caught.value.code == "unavailable"
    assert str(tmp_path) not in str(caught.value)
    speech.runtime_path().write_bytes(b"unavailable")
    with pytest.raises(speech.SpeechError) as caught:
        speech.Voice()
    assert (caught.value.code, caught.value.operation) == ("unavailable", "integrity")


def test_missing_optional_voice(voice, monkeypatch):
    omitted = "TTS_MS_EN-US_MISSING_11.0"
    monkeypatch.setattr(speech, "_PROFILES", {omitted: "Synthetic omission"})
    assert voice.voices() == []
    with pytest.raises(speech.SpeechError) as caught:
        voice.start(omitted, TEXT)
    assert caught.value.code == "voice" and caught.value.hresult == 0x80070490
    assert omitted not in str(caught.value) and TEXT not in str(caught.value)


@pytest.mark.parametrize(
    "text", ["", " ", "\x00", "hello\x00there", "x" * 257, "\ud800", "\udfff", "🔷" * 129]
)
def test_plain_text_input_limits(voice, text):
    with pytest.raises(speech.SpeechError) as caught:
        voice.start(next(iter(speech._PROFILES)), text)
    assert caught.value.code == "invalid"


@pytest.mark.parametrize(
    "params",
    [dict(rate=True), dict(rate=4), dict(paused=1), dict(output=None), dict(output="file")],
)
def test_bad_controls(voice, params):
    with pytest.raises(speech.SpeechError) as caught:
        voice.start(next(iter(speech._PROFILES)), TEXT, **params)
    assert caught.value.code == "invalid"


@pytest.mark.parametrize(
    "raw,reason",
    [
        (0x80045006, "endpoint"),
        (0x80045078, "endpoint"),
        (0x88890004, "endpoint"),
        (0x80045093, "voice"),
        (0x800705B4, "timeout"),
        (0x80010106, "unavailable"),
        (0x80004005, "failed"),
    ],
)
def test_native_error_mapping_without_endpoint(voice, monkeypatch, raw, reason):
    monkeypatch.setattr(voice._dll, "speech_start", lambda *args: c.c_int32(raw).value)
    with pytest.raises(speech.SpeechError) as caught:
        voice.start(next(iter(speech._PROFILES)), TEXT, output="memory")
    err = caught.value
    assert (err.code, err.operation, err.hresult) == (reason, "start", raw)
    assert TEXT not in str(err)


@owner_thread
def test_natural_completion_in_private_pcm(voice, key):
    voice.start(key, TEXT, paused=True, output="memory")
    time.sleep(0.040)
    assert voice._info() == ("paused", 0)
    assert not voice.pause()
    with pytest.raises(speech.SpeechError):
        voice.pcm()
    assert voice.resume()
    complete(voice)
    pcm = voice.pcm()
    samples = array("h", pcm)
    assert 22050 < len(samples) < 22050 * 20
    assert min(samples) < -64 and max(samples) > 64
    memory = io.BytesIO()
    with wave.open(memory, "wb") as out:
        out.setnchannels(1)
        out.setframerate(speech.SAMPLE_RATE)
        out.setsampwidth(2)
        out.writeframes(pcm)
    memory.seek(0)
    with wave.open(memory, "rb") as stored:
        assert stored.getparams()[:4] == (1, 2, 22050, len(samples))
        assert stored.readframes(len(samples)) == pcm
    voice.close()
    voice.close()
    with pytest.raises(speech.SpeechError):
        voice.status()


@owner_thread
def test_pause_resume_natural_race(voice, key):
    voice.start(key, LONG, -3, paused=True)
    assert voice.resume()
    if voice.pause():
        assert not voice.pause()
        time.sleep(0.050)
    if voice.status() == "paused":
        assert voice.resume()
    else:
        # Pause takes effect at an alert boundary. A fast memory sink can
        # already have consumed the final word while the request was pending.
        assert voice.status() == "completed"
    complete(voice)
    assert len(voice.pcm()) > 44100 * 10


@owner_thread
def test_purge_and_reuse(voice, key):
    voice.start(key, LONG, paused=True)
    assert voice.stop() and voice._info() == ("interrupted", 0)
    assert not voice.stop() and not voice.resume() and not voice.pause()
    with pytest.raises(speech.SpeechError):
        voice.pcm()
    with pytest.raises(speech.SpeechError):
        voice.start(key, TEXT)
    voice.close()
    voice.start(key, TEXT)
    complete(voice)
    assert len(voice.pcm()) > 22050


@owner_thread
def test_owner_only_and_pending_close(voice, key):
    voice.start(key, TEXT, paused=True)
    other = speech.Voice()
    with pytest.raises(speech.SpeechError) as caught:
        other.start(key, TEXT)
    assert caught.value.code == "state"
    other.close()

    def foreign():
        assert threading.current_thread() is not voice._owner
        for operation in (
            voice.voices,
            voice.pause,
            voice.resume,
            voice.status,
            voice.stop,
            voice.close,
        ):
            with pytest.raises(speech.SpeechError) as caught:
                operation()
            assert caught.value.code == "state"
        assert voice._dll.speech_stop() & 0xFFFFFFFF == 0x8007139F

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(foreign).result(timeout=5)
    assert voice.status() == "paused"
    voice.close()  # Explicit shutdown purges a pending utterance.


def test_conflicting_com_apartment(voice, key):
    def incompatible():
        api = c.WinDLL("ole32")
        api.CoInitializeEx.argtypes = (c.c_void_p, c.c_uint32)
        api.CoInitializeEx.restype = c.c_int32
        assert api.CoInitializeEx(None, 2) in (0, 1)
        try:
            current = speech.Voice()
            with pytest.raises(speech.SpeechError) as caught:
                current.start(key, TEXT)
            assert caught.value.hresult == 0x80010106
            current.close()
        finally:
            api.CoUninitialize()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(incompatible).result(timeout=5)
