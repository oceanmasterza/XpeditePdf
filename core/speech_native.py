"""Thread-affine local SAPI speech for the separate Windows speech process.

Load only the pinned application DLL. Each Voice.start queues one short plain
text utterance. The caller must poll status and call close on the same thread
before starting the next utterance, including on exceptions. No audio device
is selected unless the caller explicitly requests output="speaker".
"""

import ctypes as c
import hashlib
import os
import sys
from pathlib import Path
from threading import current_thread

from .storage import lock_source

ABI = 2
ADAPTER = "5c906395734489d4e748536a212d525228db0f4b26944fead0bde580997a4fb2"
MAX_UNITS = 256
SAMPLE_RATE = 22050
_MAX_BYTES = 8 << 20
_STATES = {1: "speaking", 2: "paused", 3: "completed", 4: "interrupted"}
_PROFILES = {
    "TTS_MS_EN-US_DAVID_11.0": "Microsoft David Desktop",
    "TTS_MS_EN-US_ZIRA_11.0": "Microsoft Zira Desktop",
}
_MESSAGES = {
    "unavailable": "The Windows speech component is unavailable.",
    "voice": "That local Microsoft desktop voice is unavailable.",
    "endpoint": "The audio device is unavailable.",
    "invalid": "Check the speech text, rate or output mode.",
    "state": "The speech request is no longer active on this thread.",
    "timeout": "The speech engine did not respond in time.",
    "failed": "Windows could not complete the speech request.",
}
_CODES = {
    0x80040154: "unavailable",  # class not registered
    0x80010106: "unavailable",  # wrong COM apartment
    0x80070057: "invalid",
    0x80070490: "voice",
    0x80045093: "voice",
    0x8007139F: "state",
    0x800705B4: "timeout",
    **{0x80045000 | n: "endpoint" for n in (6, 7, 8, 9, 0x0F, 0x2F, 0x30, 0x5B, 0x5C, 0x78)},
    0x88890004: "endpoint",  # AUDCLNT_E_DEVICE_INVALIDATED
    0x8889000A: "endpoint",  # AUDCLNT_E_DEVICE_IN_USE
    0x88890010: "endpoint",  # AUDCLNT_E_SERVICE_NOT_RUNNING
}


class SpeechError(RuntimeError):
    """Only fixed user-facing diagnostics. Never include text, a voice ID or a path."""

    def __init__(self, code, operation, hresult=0):
        self.code = code
        self.operation = operation
        self.hresult = hresult & 0xFFFFFFFF
        super().__init__(_MESSAGES[code])


def runtime_path() -> Path:
    """Resolve only the application's own adapter. No environment overrides."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "pdfspeech.dll"
    return Path(__file__).resolve().parents[1] / ".deps/speech/pdfspeech.dll"


def _bind(path):
    if os.name != "nt" or c.sizeof(c.c_void_p) != 8:
        raise SpeechError("unavailable", "load")
    try:
        if path != path.resolve(strict=True):
            raise SpeechError("unavailable", "load")
        # Keep the checked file locked through loading. Search the application
        # DLL directory and System32 only, never the working directory.
        with lock_source(path) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != ADAPTER:
                raise SpeechError("unavailable", "integrity")
            dll = c.WinDLL(str(path), winmode=0x900)
            filename = c.WinDLL("kernel32", use_last_error=True).GetModuleFileNameW
            filename.argtypes = (c.c_void_p, c.c_wchar_p, c.c_uint32)
            filename.restype = c.c_uint32
            buf = c.create_unicode_buffer(32768)
            if not 0 < filename(dll._handle, buf, len(buf)) < len(buf) or Path(buf.value) != path:
                raise SpeechError("unavailable", "load")
        wchar, dword = c.c_wchar_p, c.c_uint32
        out = c.POINTER(dword)
        signatures = {
            "abi": (),
            "probe": (wchar,),
            "start": (wchar, wchar, dword, c.c_int32, c.c_int),
            "start_speaker": (wchar, wchar, dword, c.c_int32, c.c_int),
            "pause": (),
            "resume": (),
            "stop": (),
            "close": (),
            "status": (out, out, out),
            "copy": (c.POINTER(c.c_ubyte), dword),
        }
        for name, args in signatures.items():
            func = getattr(dll, "speech_" + name)
            func.argtypes = args
            func.restype = c.c_int32
        if dll.speech_abi() != ABI:
            raise SpeechError("unavailable", "abi")
        return dll
    except (OSError, AttributeError) as error:
        raise SpeechError(
            "unavailable", "load", 0x80070000 | (getattr(error, "winerror", None) or 0)
        ) from None


class Voice:
    """Single owner thread, one active utterance. Close in finally after each start."""

    def __init__(self):
        self._owner = current_thread()
        self._active = False
        self._dll = _bind(runtime_path())

    def _call(self, operation, *args):
        if current_thread() is not self._owner or (
            operation not in ("probe", "start", "start_speaker") and not self._active
        ):
            raise SpeechError("state", operation)
        hr = getattr(self._dll, "speech_" + operation)(*args)
        if hr < 0:
            raise SpeechError(_CODES.get(hr & 0xFFFFFFFF, "failed"), operation, hr)
        return hr == 0

    def voices(self) -> list[dict]:
        """Discover eligible local desktop voices without creating a voice or endpoint."""
        found = []
        for key, name in _PROFILES.items():
            try:
                if self._call("probe", key):
                    found.append(dict(id=key, name=name, language="en-US"))
            except SpeechError as error:
                if error.code != "voice":
                    raise
        return found

    def start(
        self, voice: str, text: str, rate: int = 0, *, paused: bool = False, output: str = "memory"
    ) -> None:
        """Queue 1–256 UTF-16 units, local voice ID, rate -3..3, no markup.

        'memory' writes only private PCM. 'speaker' is for an explicit user
        playback request. Do not retry one route via the other on failure.
        """
        if self._active:
            raise SpeechError("state", "start")
        if type(voice) is not str or voice not in _PROFILES:
            raise SpeechError("voice", "start", 0x80070490)
        if not (
            type(text) is str
            and 0 < len(text) <= MAX_UNITS
            and text.strip()
            and "\x00" not in text
            and type(rate) is int
            and -3 <= rate <= 3
            and type(paused) is bool
            and type(output) is str
            and output in ("memory", "speaker")
        ):
            raise SpeechError("invalid", "start")
        try:
            units = len(text.encode("utf-16-le")) // 2
        except UnicodeEncodeError:
            raise SpeechError("invalid", "start") from None
        if units > MAX_UNITS:
            raise SpeechError("invalid", "start")
        op = "start_speaker" if output == "speaker" else "start"
        self._call(op, voice, text, units, rate, int(paused))
        self._active = True

    def pause(self) -> bool:
        """Request pause at the next boundary. Re-read status in case speech finished."""
        return self._call("pause")

    def resume(self) -> bool:
        """Balance a single pending pause. Repeated resumes return False."""
        return self._call("resume")

    def stop(self) -> bool:
        """Purge pending speech. Natural completion is never changed to interruption."""
        return self._call("stop")

    def _info(self):
        state, size, number = c.c_uint32(), c.c_uint32(), c.c_uint32()
        self._call("status", c.byref(state), c.byref(size), c.byref(number))
        if state.value not in _STATES or size.value > _MAX_BYTES or not number.value:
            raise SpeechError("failed", "status")
        return _STATES[state.value], size.value

    def status(self) -> str:
        """Poll without waiting. States are speaking, paused, completed and interrupted."""
        return self._info()[0]

    def pcm(self) -> bytes:
        """Return private mono signed int16 little-endian samples after natural completion."""
        state, size = self._info()
        if state != "completed" or not size or size % 2:
            raise SpeechError("state", "copy")
        data = (c.c_ubyte * size)()
        self._call("copy", data, size)
        return bytes(data)

    def close(self) -> None:
        """Release this utterance and balance COM initialization on its owner thread."""
        if self._active:
            if current_thread() is not self._owner:
                raise SpeechError("state", "close")
            try:
                self._call("close")
            finally:
                self._active = False
