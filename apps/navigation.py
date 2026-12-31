"""Schedule only the latest viewport, with one background page and a shared byte budget."""

from math import ceil
from time import monotonic

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, Qt, QTimer

CACHE_BYTES = 48 * 1024**2
CACHE_PAGES = 8
TILE = 768
# Start the adjacent preview within one 8 ms wheel interval. Distant jumps
# still wait for the user to settle before starting speculative work.
FLOW_SETTLE_MS = 2
TURN_DELAY_MS = 0
TURN_SETTLE_MS = 96
TURN_RETRY_MS = 22
TURN_WINDOW_S = 0.25
PARK_DELAY_MS = 1500


def reading_options(win):
    return {"night": True} if getattr(win, "night", False) else {}


def _bytes(items):
    return sum(data["image"].sizeInBytes() for data in items.values())


class Navigation(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.generation = 0
        self.direction = 1
        self.distant = False
        self.last_turn = None
        self.run_length = 0
        self.interruption = None
        self.prediction = None
        self.turn_request = None
        self.caution = None
        self.suppressed = None
        self.turn_timer = QTimer(self)
        self.turn_timer.setSingleShot(True)
        self.turn_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.turn_timer.timeout.connect(self._predict_turn)
        self.park_timer = QTimer(self)
        self.park_timer.setSingleShot(True)
        self.park_timer.timeout.connect(self._release_render_cache)
        self.awaiting_idle = False
        window.bridge.drained.connect(self._parked_idle)
        self.idle = QTimer(self)
        self.idle.setSingleShot(True)
        self.idle.setTimerType(Qt.TimerType.PreciseTimer)
        self.idle.timeout.connect(self.background)
        self.later = QTimer(self)
        self.later.setSingleShot(True)
        self.later.timeout.connect(self.prefetch)
        self.detail = QTimer(self)
        self.detail.setSingleShot(True)
        self.detail.timeout.connect(self.refine)
        window.paper.horizontalScrollBar().valueChanged.connect(self.scrolled)
        window.paper.verticalScrollBar().valueChanged.connect(self.scrolled)
        window.paper.resized.connect(self.scrolled)
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.DevicePixelRatioChange and self.window.ready:
            QTimer.singleShot(0, self.window.sync_scale)
        return False

    def pause(self):
        win = self.window
        self.generation += 1
        self.turn_request = None
        self.turn_timer.stop()
        self.idle.stop()
        self.later.stop()
        self.detail.stop()
        win.model.suspended = True
        for key in tuple(win.bridge.queue):
            if key[0] in ("thumb", "prefetch", "tile"):
                del win.bridge.queue[key]

    def park(self):
        """Keep the displayed canvases and detail tiles ready for the return trip."""
        win = self.window
        keep = {win.key}
        # A tab switch cancels speculation, but a completed adjacent frame
        # can still serve the very next wheel step without another render.
        if (
            win.key
            and self.last_turn
            and self.last_turn[0] == self.generation
            and self.run_length >= 2
        ):
            revision, index, scale, dpr = win.key
            keep.add((revision, index + self.last_turn[1], scale, dpr))
        self.pause()
        if win.flow is not None:
            keep.update(win.flow.key_for(i) for i, page in win.flow.pages.items() if page.data)
        for key in tuple(win.cache):
            if key not in keep:
                del win.cache[key]
        self.awaiting_idle = False
        if win.bridge.proc and not win.bridge.stopping:
            self.park_timer.start(PARK_DELAY_MS)

    def _parked_idle(self):
        if self.awaiting_idle:
            self._release_render_cache()

    def _release_render_cache(self):
        """Discard decoded scans only after the user settles on another tab."""
        win = self.window
        bridge = win.bridge
        self.awaiting_idle = False
        if (
            win.workspace.current() is win
            or win.workspace._closing
            or win.password_path is not None
            or win.print_job
            or bridge.stopping
            or bridge.dead
            or not bridge.proc
        ):
            return
        if bridge.current or bridge.queue:
            # Never insert maintenance into an open, edit or render sequence.
            # The bridge will notify us once the last callback has returned.
            self.awaiting_idle = True
            return
        if not win.ready or win.busy:
            return
        bridge.submit("release_render_cache", lambda _: None)

    def active(self, *, review=None):
        shell = getattr(self.window, "workspace", None)
        return (
            getattr(self.window, "presentation", None) is None
            and getattr(self.window, "review_dialog", None) is review
            and getattr(self.window, "password_path", None) is None
            and (shell is None or shell.current() is self.window)
        )

    def missed_jump(self):
        """An uncached jump interrupted a turn. Learn only from wasted guesses."""
        win = self.window
        last = self.last_turn
        if not last or last[0] != self.generation - 1 or monotonic() - last[2] > TURN_WINDOW_S:
            return
        request = win.bridge.request
        blocked = (
            request
            and request["action"] == "prefetch"
            and request["index"] != win.index
            and self.prediction == (win.model.epoch, last[0], request["index"])
        )
        if blocked or self.suppressed == (win.model.epoch, last[0]):
            # One surprise is not a pattern. Wait for two consecutive
            # interruptions at the same turn before skipping that one guess.
            count = self.run_length
            epoch = win.model.epoch
            prior = (epoch, self.generation - count - 1, count)
            if self.interruption == prior:
                self.caution = (epoch, self.generation + count)
            self.interruption = (epoch, self.generation, count)

    def unpark(self):
        self.awaiting_idle = False
        self.park_timer.stop()

    def resume(self):
        if not self.active():
            return
        win = self.window
        if win.ready and not win.busy and not win.bridge.stopping and not win.bridge.dead:
            if win.key[-1] != win.devicePixelRatioF():
                win.sync_scale()
                return
            if getattr(win, "saved_position", None) is not None:
                from .view_position import restore

                point, win.saved_position = win.saved_position, None
                history, win.pending_history = win.pending_history, None
                if history is not None:
                    source, target, previous = history
                    source.pop()
                    target.append(previous)
                if restore(win, point):
                    win.notify("Restored the saved reading position.")
                else:
                    win.notify("Opened the saved page. Check your scroll position.")
            if win.flow is not None:
                win.flow.schedule()
            self.idle.start(FLOW_SETTLE_MS if win.flow is not None and not self.distant else 42)
            self.scrolled()

    def _can_predict(self, generation):
        win = self.window
        return (
            generation == self.generation
            and self.active()
            and not self.distant
            and win.ready
            and not win.busy
            and not win.searching
            and win.flow is None
            and not win.bridge.dead
            and not win.bridge.stopping
            and not win.canvas.data.get("detail")
            and win.key[-1] == win.devicePixelRatioF()
        )

    def after_turn(self, generation):
        """Predict only on an explicit previous/next page command after drawing."""
        win = self.window
        if not self._can_predict(generation):
            return
        # A render advances generation once. Any intervening pause (jump,
        # zoom, job, tab change) or reversal breaks the consecutive run.
        now = monotonic()
        continued = (
            self.last_turn is not None
            and self.last_turn[:2] == (generation - 1, self.direction)
            and now - self.last_turn[2] <= TURN_WINDOW_S
        )
        self.run_length = self.run_length + 1 if continued else 1
        self.last_turn = generation, self.direction, now
        if not continued:
            return
        target = win.index + self.direction
        if not 0 <= target < win.state["count"]:
            return
        # Coalesce input in this event turn and leave the document worker
        # available for reading before starting the thumbnail rail.
        self.idle.start(TURN_SETTLE_MS)
        self.turn_request = (generation, win.model.epoch, win.key, target)
        self.turn_timer.start(TURN_DELAY_MS)

    def _predict_turn(self):
        request, self.turn_request = self.turn_request, None
        if request is None:
            return
        win = self.window
        generation, epoch, key, target = request
        if epoch == win.model.epoch and key == win.key and self._can_predict(generation):
            origin = (epoch, generation - self.run_length, self.run_length)
            if self.caution == (epoch, generation) and self.interruption == origin:
                # No prediction was lost if the next page is already cached.
                rev, _, scale, dpr = key
                if (rev, target, scale, dpr) not in win.cache:
                    self.suppressed = self.caution
                    # Give a fast jump priority. Reconsider on this same timer
                    # if the reader instead pauses or continues the run.
                    self.turn_request = request
                    self.turn_timer.start(TURN_RETRY_MS)
                self.caution = None
                return
            self.suppressed = None
            self.prediction = epoch, generation, target
            self.preload(target)

    def scrolled(self):
        if not self.active():
            return
        win = self.window
        if win.ready and not win.busy and win.canvas.data and win.canvas.data.get("detail"):
            win.bridge.queue.pop(("tile",), None)
            self.detail.start(12)

    def tile_size(self):
        win = self.window
        viewport = win.paper.viewport()
        ratio = win.key[-1]
        # Smaller cells avoid retaining large off-screen strips on 4K displays.
        nx = ceil(viewport.width() * ratio / TILE) + 1
        ny = ceil(viewport.height() * ratio / TILE) + 1
        needed = nx * ny * (TILE + 8) ** 2 * 3
        return TILE if needed + win.canvas.data["image"].sizeInBytes() <= CACHE_BYTES else TILE // 2

    def visible_tiles(self):
        """Prioritise centre tiles. Bound even a very large virtual desktop."""
        win = self.window
        canvas = win.canvas
        viewport = win.paper.viewport()
        ratio = win.key[-1]
        edge = self.tile_size()
        point = canvas.mapFrom(viewport, QPoint())
        x0, y0 = max(0, point.x()) * ratio, max(0, point.y()) * ratio
        x1 = min(canvas.width(), point.x() + viewport.width()) * ratio
        y1 = min(canvas.height(), point.y() + viewport.height()) * ratio
        # Page points can round up when a logical pixel spans several device
        # pixels. Never request a tile entirely past the native page extent.
        x1 = min(x1, canvas.data["size"][0] * canvas.data["zoom"])
        y1 = min(y1, canvas.data["size"][1] * canvas.data["zoom"])
        cx, cy = (x0 + x1 - edge) / 2, (y0 + y1 - edge) / 2
        free = CACHE_BYTES - canvas.data["image"].sizeInBytes()
        if win.flow is not None:
            free -= win.flow.neighbour_bytes()
        maximum = free // ((edge + 8) ** 2 * 3)
        cells = [
            (x, y)
            for y in range(int(y0) // edge * edge, ceil(y1), edge)
            for x in range(int(x0) // edge * edge, ceil(x1), edge)
        ]
        cells.sort(key=lambda pos: (pos[0] - cx) ** 2 + (pos[1] - cy) ** 2)
        return cells[:maximum]

    def refine(self):
        if not self.active():
            return
        win = self.window
        canvas = win.canvas
        if (
            win.busy
            or not win.ready
            or win.bridge.stopping
            or win.bridge.dead
            or not canvas.data.get("detail")
        ):
            return
        edge = self.tile_size()
        wanted = self.visible_tiles()
        for pos in tuple(canvas.tiles):
            if pos not in wanted or canvas.tiles[pos]["edge"] != edge:
                del canvas.tiles[pos]
        missing = next((pos for pos in wanted if pos not in canvas.tiles), None)
        if missing is None:
            return
        x, y = missing
        generation = self.generation
        ratio = win.key[-1]

        def received(data):
            if generation != self.generation or not win.ready or win.busy:
                return
            if self.tile_size() == edge and missing in self.visible_tiles():
                canvas.tiles[missing] = data
                self.trim()
                canvas.update(
                    QRectF(x / ratio, y / ratio, edge / ratio, edge / ratio).toAlignedRect()
                )
            if not self.detail.isActive():
                self.detail.start(0)

        win.bridge.submit(
            "tile", received, index=win.index, zoom=canvas.data["zoom"], x=x, y=y, edge=edge
        )

    def remember(self, key, data):
        cache = self.window.cache
        cache[key] = data
        cache.move_to_end(key)
        self.trim()

    def trim(self):
        win = self.window
        cache = win.cache
        limit = CACHE_BYTES - _bytes(win.canvas.tiles)
        # A viewport can hold dozens of short labels. Count a visible image
        # once, even if it also has a reference in the eight-page LRU.
        visible = {}
        if win.flow is not None:
            visible = {
                win.flow.key_for(i): page.data
                for i, page in win.flow.pages.items()
                if page.data is not None
            }
        while _bytes(cache | visible) > limit:
            oldest = next((key for key in cache if key != win.key and key not in visible), None)
            if oldest is None:
                oldest = max(
                    (key for key in visible if key != win.key),
                    key=lambda key: abs(key[1] - win.index),
                    default=None,
                )
                if oldest is None:
                    break
                del visible[oldest]
                win.flow.remove(oldest[1])
            cache.pop(oldest, None)
        while len(cache) > CACHE_PAGES:
            del cache[next(key for key in cache if key != win.key)]

    def background(self):
        self.caution = self.suppressed = self.interruption = self.prediction = None
        if not self.active():
            return
        win = self.window
        if win.busy or not win.ready or win.bridge.stopping or win.bridge.dead:
            return
        win.model.suspended = False
        win.side.viewport().update()
        if self.distant:
            self.later.start(210)
        else:
            self.prefetch()

    def prefetch(self):
        if not self.active():
            return
        win = self.window
        if win.busy or not win.ready or win.bridge.stopping or win.bridge.dead:
            return
        if win.flow is not None:
            win.flow.fill(idle=True)
            return
        if win.canvas.data.get("detail"):
            return
        index = win.index
        # Follow the last turn, falling back to the opposite neighbour only
        # at document boundaries. Never displace a hot page to guess two ahead.
        target = index + self.direction
        if not 0 <= target < win.state["count"]:
            target = index - self.direction
        self.preload(target)

    def preload(self, target):
        win = self.window
        rev, _, scale, dpr = win.key
        generation = self.generation
        key = (rev, target, scale, dpr)
        if key in win.cache or not 0 <= target < win.state["count"]:
            return

        def store(data):
            if generation != self.generation or not win.ready:
                return
            if not win.busy or (win.searching and not win.stop_search):
                self.remember(key, data)

        win.bridge.submit(
            "prefetch", store, index=target, zoom=scale * dpr, preview=True, **reading_options(win)
        )
