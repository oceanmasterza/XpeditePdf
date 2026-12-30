"""Local speech transport. Only the control thread waits on process launch or COM."""

import json
from queue import Empty, Full, Queue
from threading import Event
from time import monotonic

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QApplication

from core.speech_service import ERRORS, STATES, WIRE_LIMIT, encode, profiles, run
from core.worker import DocumentWorker


class SpeechDriver(QThread):
    ready = Signal(object)
    state = Signal(int, str)
    failed = Signal(str)

    def __init__(self, *, target=run):
        # The application outlives a dialog closed during a voice probe.
        app = QApplication.instance()
        super().__init__(app)
        self.target = target
        self.inbox = Queue(maxsize=4)
        self.stopping = Event()
        # One UI producer. Publish a single immutable snapshot before queuing
        # Stop so even commands waiting in front of it can observe revocation.
        self.revoked = (0, 0.0)
        app.aboutToQuit.connect(self.shutdown)
        self.finished.connect(self.deleteLater)

    def shutdown(self):
        self.finish()
        self.wait()

    def finish(self):
        self.stopping.set()
        try:
            self.inbox.put_nowait(None)
        except Full:
            pass

    def send(self, command):
        if self.stopping.is_set():
            return False
        if command["action"] == "interrupt":
            self.revoked = (command["seq"], monotonic() + 0.25)
        try:
            self.inbox.put_nowait(command)
        except Full:
            self.finish()
            return False
        return True

    def run(self):
        worker = None
        error = None
        try:
            if self.stopping.is_set():
                return
            worker = DocumentWorker(target=self.target)
            self.process(worker.pipe)
        except TimeoutError:
            error = "timeout"
        except (
            ValueError,
            TypeError,
            KeyError,
            OSError,
            EOFError,
            OverflowError,
            RecursionError,
            RuntimeError,
        ):
            error = "unavailable"
        finally:
            if worker is not None:
                worker.close()
            if error and not self.stopping.is_set():
                self.failed.emit(error)

    def process(self, pipe):
        command = {"action": "voices"}
        active = None
        last = skipped = None
        while not self.stopping.is_set():
            if command is None:
                try:
                    command = self.inbox.get(timeout=0.035 if active else 0.25)
                except Empty:
                    if not active:
                        if pipe.poll():
                            raise EOFError
                        continue
                    command = dict(action="status", seq=active)
            if self.stopping.is_set() or command is None:
                return
            data = encode(command)
            seq = command.get("seq")
            action = command["action"]
            command = None
            if seq is not None and seq <= self.revoked[0]:
                if action == "speak":
                    skipped = seq
                if seq == skipped:
                    if action == "interrupt":
                        self.state.emit(seq, "interrupted")
                    continue
                if action != "interrupt":
                    continue
            if self.stopping.is_set():
                return
            pipe.send_bytes(data)
            del data
            deadline = monotonic() + 8
            while not pipe.poll(0.04):
                if self.stopping.is_set():
                    return
                revoked, until = self.revoked
                if seq is not None and seq <= revoked:
                    deadline = min(deadline, until)
                if monotonic() >= deadline:
                    raise TimeoutError
            if self.stopping.is_set():
                return
            reply = json.loads(pipe.recv_bytes(WIRE_LIMIT))
            if not isinstance(reply, dict):
                raise ValueError
            if set(reply) == {"problem"} and reply["problem"] in ERRORS:
                self.failed.emit(reply["problem"])
                return
            if seq is None:
                if set(reply) != {"voices"}:
                    raise ValueError
                self.ready.emit(profiles(reply["voices"]))
            else:
                if (
                    set(reply) != {"seq", "state"}
                    or type(reply["seq"]) is not int
                    or not 0 < seq < 2**31
                    or reply["seq"] != seq
                    or reply["state"] not in STATES
                ):
                    raise ValueError
                state = reply["state"]
                if action == "interrupt" and state not in ("completed", "interrupted"):
                    raise RuntimeError
                current = seq, state
                if current != last:
                    self.state.emit(seq, state)
                    last = current
                active = seq if state == "speaking" else None
