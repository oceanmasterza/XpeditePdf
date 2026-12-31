"""One active request, foreground actions before visible page before thumbnails."""

from collections import OrderedDict

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtGui import QImage

from core.password_open import OPEN_ERROR, valid
from core.worker import MAX_HEADER_BYTES, strip_height

DISPLAY = {"thumb", "render", "prefetch", "tile", "slide", "compare_preview"}


class VisibleFrame:
    """Notify a visible-page consumer on failure as well as success.

    Keep the flag on the callback. A queued prefetch can be promoted or
    replaced, and only the last consumer owns the response.
    """

    def __init__(self, callback):
        self.callback = callback

    def __call__(self, data):
        self.callback(data)


def receive_image(pipe, width, height):
    """Copy only validated strips into one Qt-owned RGB image."""
    rows = strip_height(width, height)
    image = QImage(width, height, QImage.Format.Format_RGB888)
    if image.isNull():
        raise ValueError("Cannot allocate display image")
    stride = image.bytesPerLine()
    packed = width * 3
    dest = image.bits()
    # RGB888 scan lines in a Qt allocation can end with 1–3 padding bytes.
    for offset in range(packed, stride):
        dest[offset::stride] = bytes(height)
    for first in range(0, height, rows):
        count = min(rows, height - first)
        expected = count * packed
        block = memoryview(pipe.recv_bytes(expected))
        if len(block) != expected:
            raise ValueError("Incomplete RGB strip")
        if packed == stride:
            dest[first * stride : (first + count) * stride] = block
        else:
            for row in range(count):
                out = (first + row) * stride
                dest[out : out + packed] = block[row * packed : (row + 1) * packed]
        del block
    return image


def _activity(values):
    """Validate counts before passing 64-bit byte totals across Qt."""
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError("Bad PDF progress")
    phase, amount, pages = values
    if type(amount) is int and type(pages) is int:
        if phase == "write" and 0 < amount < 2**63 and pages == 0:
            return phase, amount, pages
        if phase == "check" and 0 <= amount <= pages < 2**31 and pages > 0:
            return phase, amount, pages
    raise ValueError("Bad PDF progress")


class Receiver(QThread):
    response = Signal(object)
    pdf_activity = Signal(object)
    progress = Signal(int, int)
    lost = Signal()

    def __init__(self, pipe):
        super().__init__()
        self.pipe = pipe

    def run(self):
        import json

        batches = review = None
        try:
            while True:
                reply = json.loads(self.pipe.recv_bytes(MAX_HEADER_BYTES))
                if not isinstance(reply, dict):
                    raise ValueError("Bad worker message")
                if reply.keys() == {"source_failed"} and reply["source_failed"] is True:
                    self.response.emit(reply)
                    return  # One fatal notification, even during a prefetch.
                if reply.keys() == {"review_rows", "offset"} and batches is None:
                    if review is None:
                        from .review_rows import ReviewBatches

                        review = ReviewBatches()
                    review.extend(reply["offset"], reply["review_rows"])
                    del reply
                    continue
                if reply.keys() == {"form_rows"} and review is None:
                    if batches is None:
                        from .field_rows import FieldBatches

                        batches = FieldBatches()
                    batches.extend(reply["form_rows"])
                    del reply
                    continue
                if reply.keys() == {"error"} and isinstance(reply["error"], str):
                    batches = review = None
                    self.response.emit(reply)
                    continue
                if review is not None or (
                    isinstance(reply.get("data"), dict) and "review_count" in reply["data"]
                ):
                    if (
                        batches is not None
                        or reply.keys() != {"data", "pixels"}
                        or reply["pixels"] is not False
                    ):
                        raise ValueError("Invalid page review response.")
                    if review is None:
                        from .review_rows import ReviewBatches

                        review = ReviewBatches()
                    reply["data"] = review.finish(reply["data"])
                    review = None
                    self.response.emit(reply)
                    del reply
                    continue
                if batches is not None:
                    if set(reply) != {"data", "pixels"} or reply["pixels"] is not False:
                        raise ValueError("Invalid form response.")
                    reply["data"] = batches.finish(reply["data"])
                    batches = None
                    self.response.emit(reply)
                    del reply
                    continue
                if reply.keys() == {"checkpoint"} and reply["checkpoint"] is True:
                    self.response.emit(reply)
                    continue
                if reply.keys() == {"pdf_activity"}:
                    self.pdf_activity.emit(_activity(reply["pdf_activity"]))
                    continue
                if reply.keys() == {"progress"}:
                    counts = reply["progress"]
                    if (
                        not isinstance(counts, list)
                        or len(counts) != 2
                        or not all(type(n) is int and 0 <= n < 2**31 for n in counts)
                    ):
                        raise ValueError("Bad progress counters")
                    self.progress.emit(*counts)
                    continue
                if (
                    reply.keys() != {"data", "pixels"}
                    or type(reply["pixels"]) is not bool
                    or not isinstance(reply["data"], dict)
                ):
                    raise ValueError("Bad worker response")
                if reply["pixels"]:
                    data = reply["data"]
                    data["image"] = receive_image(self.pipe, data["width"], data["height"])
                    del data
                self.response.emit(reply)
                del reply
        except (
            EOFError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            MemoryError,
            OverflowError,
            RecursionError,
        ):
            self.lost.emit()


class Bridge(QObject):
    drained = Signal()
    checkpoint_wait = Signal()
    pdf_activity = Signal(object)
    progress = Signal(int, int)
    failed = Signal(str)
    fatal = Signal(str)
    paint_error = Signal(str)

    def __init__(self, worker=None):
        super().__init__()
        self.worker = worker
        self.queue = OrderedDict()
        self.current = None
        self.request = None
        self.proc = None
        self.stopping = False
        self.discarded = False
        self.cancel_pending = False
        self.dead = False
        self.deferred = QTimer(self)
        self.deferred.setSingleShot(True)
        self.deferred.timeout.connect(self.pump)
        self.checkpoint_pending = False
        self.checkpoint_timer = QTimer(self)
        self.checkpoint_timer.setSingleShot(True)
        self.checkpoint_timer.timeout.connect(self._checkpoint_wait)

    def _checkpoint_wait(self):
        if not self.dead and not self.stopping and self.current and self.active == "edit":
            self.checkpoint_wait.emit()

    def start(self):
        if self.worker is None:
            from core.worker import DocumentWorker

            self.worker = DocumentWorker()
        self.pipe = self.worker.pipe
        self.cancel = self.worker.cancel
        self.proc = self.worker.proc
        self.thread = Receiver(self.pipe)
        self.thread.response.connect(self.receive)
        self.thread.lost.connect(self.disconnected)
        self.thread.progress.connect(self.progress)
        self.thread.pdf_activity.connect(self.pdf_activity)
        self.thread.start()

    def disconnected(self, *, source_failed=False):
        if not self.stopping and not self.dead:
            self.dead = True
            self.current = None
            self.request = None
            self.queue.clear()
            if self.worker is not None:
                self.worker.disconnected()
            if source_failed:
                self.fatal.emit(
                    "The PDF could not be read reliably. Close this tab and reopen the original."
                )
            else:
                self.fatal.emit(
                    "The document process stopped responding. Check any output before retrying. "
                    "Close this tab and reopen the original to look for recoverable edits."
                )

    def authenticate(self, callback, challenge, password):
        """Answer an open challenge once, without retaining a request or starting a worker."""
        import json

        if self.dead or self.stopping:
            return
        try:
            if (
                self.proc is not None
                and self.current is None
                and self.request is None
                and not self.queue
                and not self.cancel_pending
                and type(challenge) is int
                and 0 < challenge < 2**63
                and callable(callback)
                and valid(password)
                and self.proc.is_alive()
            ):
                self.cancel.clear()
                self.pipe.send_bytes(
                    json.dumps(
                        dict(action="authenticate", challenge=challenge, password=password)
                    ).encode("utf-8")
                )
                self.active = "authenticate"
                self.current = callback
                return
        except Exception:
            # Never propagate serialization or pipe exception details to the UI.
            pass
        finally:
            del password
        self.failed.emit(OPEN_ERROR)

    def submit(self, action, callback, **args):
        if self.dead or self.stopping:
            return
        if action == "authenticate" or "password" in args:
            args.clear()
            self.failed.emit(OPEN_ERROR)
            return
        if not self.proc:
            try:
                self.start()
            except (OSError, RuntimeError) as error:
                self.failed.emit(f"Could not start the document process. {error}")
                return
        request = dict(action=action, **args)
        if action in ("render", "slide", "compare_preview"):
            self.queue.pop((action,), None)
        if self.current and self.request:
            if action in DISPLAY and self.request == request:
                self.current = callback
                return
            # Promote a speculative frame when navigation catches up to it.
            if action == "render" and self.request == dict(action="prefetch", **args):
                self.active = action
                self.request = request
                self.current = callback
                return
        key = ("thumb", args["index"]) if action == "thumb" else (action,)
        self.queue[key] = (request, callback)
        # Finish a pending jump before search or open. A password challenge
        # needs an idle bridge, with no old document render queued behind it.
        if action in ("find", "open") and ("render",) in self.queue:
            self.queue.move_to_end(key, last=False)
            self.queue.move_to_end(("render",), last=False)
        elif (
            action == "find"
            and ("prefetch",) in self.queue
            and isinstance(self.queue[("prefetch",)][1], VisibleFrame)
        ):
            # A continuous viewport can span several sheets. Service one
            # missing visible page between search slices, ahead of the next
            # slice but never ahead of an explicit navigation request.
            self.queue.move_to_end(key, last=False)
            self.queue.move_to_end(("prefetch",), last=False)
        elif action in ("prefetch", "tile"):
            # After foreground work, before speculative thumbnails.
            for queued in tuple(self.queue):
                if queued[0] == "thumb" or (action == "tile" and queued[0] == "prefetch"):
                    self.queue.move_to_end(queued)
        elif action != "thumb":
            self.queue.move_to_end(key, last=False)
        elif len(self.queue) > 32:
            oldest = next((k for k in self.queue if k[0] == "thumb"), None)
            if oldest:
                del self.queue[oldest]
        # Key-repeat, wheel and scrollbar handlers can request several pages
        # before Qt can paint one. Keep the newest target for this event turn.
        if action == "render" and self.current is None:
            if not self.deferred.isActive():
                self.deferred.start(0)
        else:
            self.pump()

    def pump(self):
        import json

        if self.current or self.stopping or self.dead:
            return
        if not self.queue:
            self.drained.emit()
            return
        _, (request, self.current) = self.queue.popitem(last=False)
        self.request = request
        self.active = request["action"]
        if self.cancel_pending and self.active not in DISPLAY:
            self.cancel.set()
            self.cancel_pending = False
        else:
            self.cancel.clear()
        try:
            if self.active == "edit":
                request = dict(request, watch_checkpoint=True)
            self.pipe.send_bytes(json.dumps(request).encode("utf-8"))
        except (BrokenPipeError, OSError):
            self.disconnected()

    def receive(self, reply):
        if self.stopping or self.dead:
            return
        if reply.get("source_failed") is True:
            self.disconnected(source_failed=True)
            return
        if self.current is None:
            self.disconnected()
            return
        if "checkpoint" in reply:
            if self.active != "edit" or self.checkpoint_pending:
                self.disconnected()
                return
            self.checkpoint_pending = True
            self.checkpoint_timer.start(250)
            return
        self.checkpoint_pending = False
        self.checkpoint_timer.stop()
        # Only the receiver constructs prepared tables. Do not deliver one
        # to an unrelated operation, even if its terminal packet looked valid.
        if "data" in reply:
            data = reply["data"]
            if self.active == "page_review":
                from .review_rows import PreparedReview

                valid_reply = isinstance(data, PreparedReview)
            else:
                valid_reply = isinstance(data, dict) or (
                    self.active == "form_fields" and isinstance(data, tuple)
                )
            if not valid_reply:
                self.disconnected()
                return
        callback, self.current = self.current, None
        self.request = None
        if "error" in reply:
            if isinstance(callback, VisibleFrame):
                callback(None)
            if self.active == "prefetch":
                pass  # Foreground visits still retry and report errors.
            elif self.active in ("slide", "compare_preview"):
                callback({"error": reply["error"]})
            elif self.active in DISPLAY:
                self.paint_error.emit(reply["error"])
            elif self.active == "authenticate":
                self.failed.emit(OPEN_ERROR)
            else:
                self.failed.emit(reply["error"])
        else:
            callback(reply["data"])
        QTimer.singleShot(0, self.pump)

    def interrupt(self):
        if any(k[0] not in DISPLAY for k in self.queue):
            self.cancel_pending = True
        else:
            self.cancel.set()

    def stop(self, discard=False):
        if self.stopping:
            return self.discarded
        self.stopping = True
        if self.worker is not None:
            self.discarded = self.worker.close(discard=discard, notify=not self.dead)
        if self.proc:
            self.thread.wait(2000)
        return self.discarded
