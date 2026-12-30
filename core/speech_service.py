"""One serial local voice owner in an on-demand child. All messages are bounded JSON."""

import json

WIRE_LIMIT = 8192
ERRORS = frozenset(("unavailable", "voice", "endpoint", "invalid", "state", "timeout", "failed"))
STATES = frozenset(("speaking", "paused", "interrupted", "completed"))


def encode(message):
    raw = json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf8")
    if len(raw) > WIRE_LIMIT:
        raise ValueError
    return raw


def valid_text(text):
    return (
        type(text) is str
        and 0 < len(text) <= 256
        and bool(text.strip())
        and all(c.isprintable() or c == "\n" for c in text)
        and len(text.encode("utf-16-le")) <= 512
    )


def profiles(items):
    if type(items) is not list or len(items) > 16:
        raise ValueError
    names = set()
    for item in items:
        if (
            type(item) is not dict
            or set(item) != {"id", "name", "language"}
            or any(
                type(v) is not str or not 0 < len(v) <= 128 or not v.isprintable()
                for v in item.values()
            )
            or item["id"] in names
        ):
            raise ValueError
        names.add(item["id"])
    return items


class Playback:
    """Require increasing utterance IDs. Never route a control to a later chunk."""

    def __init__(self, voice, output):
        self.voice = voice
        self.output = output
        self.last = 0
        self.state = "ready"
        self.available = profiles(voice.voices())

    def handle(self, request):
        if type(request) is not dict:
            raise ValueError
        if request == {"action": "voices"} and self.last == 0:
            return dict(voices=self.available)
        seq = request.get("seq")
        if type(seq) is not int or not 0 < seq < 2**63:
            raise ValueError
        action = request.get("action")
        active = self.state in ("speaking", "paused")
        if action == "speak":
            if (
                active
                or seq <= self.last
                or set(request) != {"action", "seq", "voice", "rate", "text"}
            ):
                raise ValueError
            if (
                type(request["rate"]) is not int
                or not -3 <= request["rate"] <= 3
                or request["voice"] not in [v["id"] for v in self.available]
                or not valid_text(request["text"])
            ):
                raise ValueError
            self.voice.start(request["voice"], request["text"], request["rate"], output=self.output)
            self.last = seq
        else:
            if (
                seq != self.last
                or set(request) != {"action", "seq"}
                or action not in ("pause", "resume", "interrupt", "status")
            ):
                raise ValueError
            if not active:
                return dict(seq=seq, state=self.state)
            if action == "interrupt":
                self.voice.stop()
            elif action == "pause" and self.state == "speaking":
                self.voice.pause()
            elif action == "resume" and self.state == "paused":
                self.voice.resume()
        # A pause can race natural completion. Use the engine's observed state.
        self.state = self.voice.status()
        if self.state not in STATES:
            raise ValueError
        if self.state in ("completed", "interrupted"):
            self.voice.close()
        return dict(seq=self.last, state=self.state)


def serve(pipe, cancel, *, factory, output):
    """Keep the output route fixed for the child lifetime. Never echo input or exceptions."""
    voice = None
    try:
        while not cancel.is_set():
            request = json.loads(pipe.recv_bytes(WIRE_LIMIT))
            if cancel.is_set() or (type(request) is dict and request.get("action") == "stop"):
                return
            if voice is None:
                if request != {"action": "voices"}:
                    raise ValueError
                voice = factory()
                player = Playback(voice, output)
            result = player.handle(request)
            del request
            pipe.send_bytes(encode(result))
    except (EOFError, BrokenPipeError):
        pass
    except Exception as exc:
        reason = getattr(exc, "code", None)
        if not isinstance(reason, str) or reason not in ERRORS:
            reason = "failed"
        try:
            pipe.send_bytes(encode(dict(problem=reason)))
        except OSError:
            pass
    finally:
        try:
            if voice is not None:
                voice.close()
        finally:
            pipe.close()


def run(pipe, cancel, discarded):
    def local_voice():
        from .speech_native import Voice

        return Voice()

    serve(pipe, cancel, factory=local_voice, output="speaker")
