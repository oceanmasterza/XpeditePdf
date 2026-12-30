"""Windowed continuous reading. Only the active sheet owns detail tiles and edits."""

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import QAbstractScrollArea

from .bridge import VisibleFrame
from .flow_layout import FlowLayout
from .navigation import CACHE_BYTES, CACHE_PAGES, reading_options
from .view import Canvas

LIMIT = 2_000_000_000


def switch(win, *, initial=False):
    old = win.paper
    previous = win.canvas
    win.navigation.pause()
    # Preserve the page location, selection and search even at a page boundary.
    origin = previous.mapTo(old.viewport(), QPoint())
    previous.tiles.clear()
    old.hide()
    if win.flow is None:
        area = win.flow = Flow(win)
        win.body.insertWidget(2, area, 1)
        win.canvas = area.new_canvas(win.index)
        area.zoom.connect(win.scale)
        area.resized.connect(win.navigation.scrolled)
        win.paper = area
    else:
        win.flow = None
        win.paper = win.single
        win.canvas = win.single.canvas
        win.body.removeWidget(old)
        old.deleteLater()
    win.canvas.selected = previous.selected
    win.canvas.hits = previous.hits
    previous.selected = []
    previous.hits = []
    previous.data = None
    win.scroll_mode.setChecked(win.flow is not None)
    win.paper.show()
    win.body.activate()
    if initial:
        return
    win.render()
    if win.flow is not None and win.ready:
        area.arrange(area.geometry_map.top(win.index) - origin.y(), -origin.x())
    elif win.ready:
        win.paper.verticalScrollBar().setValue(-origin.y())
        win.paper.horizontalScrollBar().setValue(-origin.x())


class Flow(QAbstractScrollArea):
    zoom = Signal(int, object)
    resized = Signal()

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.pages = {}
        self.geometry_map = None
        self.context = None
        self.y = self.maximum = 0
        self.arranging = self.following = False
        self.motion = 0
        self.failed = set()
        self.zoom_preview = self.presented = None
        win.bridge.fatal.connect(self.clear_preview)
        self.refill = QTimer(self)
        self.refill.setSingleShot(True)
        self.refill.timeout.connect(self.fill)
        self.setAccessibleName("Continuous document")
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setObjectName("paper")
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.horizontalScrollBar().setSingleStep(50)
        self.horizontalScrollBar().valueChanged.connect(win.navigation.scrolled)
        self.verticalScrollBar().valueChanged.connect(win.navigation.scrolled)

    def new_canvas(self, index):
        page = Canvas()
        page.setParent(self.viewport())
        page.pan.connect(self.pan)
        page.selection.connect(self.win.controls)
        page.activated.connect(lambda: self.activate(index))
        page.note_requested.connect(self.win.open_note)
        page.link_requested.connect(self.win.page_links)
        self.pages[index] = page
        return page

    def remove(self, index):
        page = self.pages.pop(index, None)
        if page is not None:
            page.hide()
            page.data = None
            page.tiles.clear()
            page.deleteLater()

    def neighbour_bytes(self):
        return sum(
            page.data["image"].sizeInBytes()
            for i, page in self.pages.items()
            if i != self.win.index and page.data
        )

    def activate(self, index):
        win = self.win
        if self is not win.flow or win.index == index or (win.busy and not win.searching):
            return
        self.following = True
        try:
            win.goto(index)
        finally:
            self.following = False

    def pan(self, dx, dy):
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + dx)
        self.scroll_by(dy)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and delta:
            point = event.position().toPoint()
            for i, page in tuple(self.pages.items()):
                if page.data and page.geometry().contains(point):
                    self.activate(i)
                    break
            self.zoom.emit(1 if delta > 0 else -1, event.position().toPoint())
        elif event.pixelDelta().y():
            self.scroll_by(-event.pixelDelta().y())
        elif delta and self.maximum > LIMIT and not event.modifiers():
            self.scroll_by(-round(165 * delta / 120))
        else:
            super().wheelEvent(event)

    def scroll_by(self, dy):
        if self.geometry_map is not None and self.win.flow is self:
            self.move_to(max(0, min(self.maximum, self.y + dy)))
            self.win.navigation.scrolled()

    def encode(self, y):
        return round(y * LIMIT / self.maximum) if self.maximum > LIMIT else y

    def scrollContentsBy(self, dx, dy):
        if self.arranging or self.geometry_map is None or self.win.flow is not self:
            return
        if dy:
            target = self.verticalScrollBar().value()
            if self.maximum > LIMIT:
                target = round(target * self.maximum / LIMIT)
            self.move_to(target)
            return
        if dx:
            self.manual_motion()
        self.arrange(self.y)

    def manual_motion(self):
        self.motion += 1
        # A scroll while a saved view is being drawn supersedes its anchor.
        self.win.saved_position = self.win.pending_history = None

    def move_to(self, y):
        win = self.win
        if win.busy and not win.searching:
            self.arrange(self.y)
            return
        self.manual_motion()
        self.y = y
        target = self.geometry_map.locate(y + self.viewport().height() // 2)
        if y == 0:
            target = 0
        elif y == self.maximum:
            target = self.geometry_map.count - 1
        if target != win.index:
            self.activate(target)
            return
        self.arrange(self.y)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.win.flow is self and self.geometry_map is not None and not self.arranging:
            active = self.win.index
            y = self.y
            top = self.geometry_map.top(active)
            height = self.viewport().height()
            if self.win.ready and top >= y + height:
                # A short preceding sheet can leave the active edit target
                # below a newly opened toolbar or a smaller window.
                canvas = self.win.canvas
                focus = canvas.selected or canvas.hits
                offset = 0
                if focus:
                    offset = round((focus[0][1] + focus[0][3]) * self.win.zoom / 2)
                y = top + offset - height // 2
            self.arrange(y)
            self.resized.emit()

    def key_for(self, index):
        rev, _, scale, ratio = self.win.key
        return rev, index, scale, ratio

    def request(self, key, epoch, keep, bottom, cursor, focus=None, after_draw=None):
        win = self.win
        generation = win.navigation.generation
        _, index, scale, ratio = key
        night = win.night
        previous = win.canvas
        selected, hits = previous.selected, previous.hits
        context = (epoch, scale, ratio)
        # Enabling night increments epoch. Turning it off removes masks in
        # place when ready, so that canvas is still a valid zoom origin.
        identity = epoch, key[0], index
        can_hold = keep and self.presented == identity and focus is None
        if not can_hold:
            self.clear_preview()
        origin = self.zoom_preview or previous
        anchor = None
        if keep and origin.data is not None:
            if cursor is None or not origin.rect().contains(
                origin.mapFrom(self.viewport(), cursor)
            ):
                cursor = self.viewport().rect().intersected(origin.geometry()).center()
            local = origin.mapFrom(self.viewport(), cursor)
            anchor = (local.x() / origin.width(), local.y() / origin.height())
        if (
            can_hold
            and previous.data
            and previous.data["index"] == index
            and context != self.context
            and self.pages.get(index) is previous
        ):
            # The old page is a disabled visual only. All selection, page data
            # and edit state belong to the fresh canvas, guarded by win.ready.
            self.zoom_preview = self.pages.pop(index)
            self.zoom_preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.zoom_preview.setEnabled(False)
        if context != self.context:
            self.context = context
            self.geometry_map = None
            self.failed.clear()
            for i in tuple(self.pages):
                self.remove(i)
        win.canvas = page = self.pages.get(index) or self.new_canvas(index)
        if previous is not page:
            # Window.goto supplies the new hit list on the current canvas.
            # Only the target sheet may retain those page-local rectangles.
            previous.selected = []
            previous.hits = []
            previous.update()
        page.selected, page.hits = selected, hits
        following = self.following
        history = win.pending_history
        rollback = win.jump_rollback
        motion = self.motion
        if self.geometry_map is not None and not keep:
            # Move the scroll thumb and any cached sheets immediately while the
            # actual target is being rendered, including during a rapid drag.
            if not following:
                self.y = self.geometry_map.top(index)
            self.arrange(self.y)

        def drawn(data):
            if (
                win.flow is not self
                or win.canvas is not page
                or key != win.key
                or epoch != win.model.epoch
                or night != win.night
            ):
                return
            self.clear_preview()
            if data is None:
                win.failed_visit(history, rollback)
                return
            win.jump_rollback = None
            self.presented = identity
            if self.geometry_map is None:
                self.geometry_map = FlowLayout(win.state["count"], data["size"], scale)
            geom = self.geometry_map
            offset = self.y - geom.top(index)
            estimate = geom.size(index)[1]
            geom.learn(index, data["size"])
            page.show_page(data, scale)
            win.navigation.remember(key, data)
            win.minimum_zoom = min(0.25, scale, 200 / max(data["size"]))
            win.ready = True
            # Let a page-specific notice resize the viewport before anchoring.
            at_end = index == geom.count - 1 and self.y == self.maximum and self.maximum > 0
            win.controls()
            h = self.viewport().height()
            left, top = 0, geom.top(index)
            if following or motion != self.motion:
                # Keep the same relative position when the actual page is
                # much shorter or taller than the first estimate.
                if at_end:
                    offset = page.height() - h
                elif index == 0 and self.y == 0:
                    offset = 0
                elif estimate != page.height():
                    centre = max(0, min(estimate, offset + h // 2))
                    offset = round(centre * page.height() / estimate) - h // 2
                left, top = None, top + offset
            elif focus is not None:
                left = round(focus[0] * scale - self.viewport().width() / 2)
                top += round(focus[1] * scale - h / 2)
            elif anchor is not None:
                left = round(page.width() * anchor[0]) - cursor.x()
                top += round(page.height() * anchor[1]) - cursor.y()
            elif page.hits and not keep:
                x0, y0, x1, y1 = page.hits[0]
                left = round((x0 + x1) * scale / 2) - self.viewport().width() // 2
                top += round((y0 + y1) * scale / 2) - h // 2
            elif bottom and page.height() > h:
                top += page.height() - h
            top = min(geom.top(index) + page.height() - 1, max(geom.top(index) - h + 1, top))
            self.arrange(top, left)
            if focus is not None and not following and motion == self.motion:
                from .zoom import finish_centring

                finish_centring(win, focus)
            win.navigation.resume()
            if after_draw and generation == win.navigation.generation:
                after_draw()

        if key in win.cache:
            drawn(win.cache[key])
        elif page.data is not None:
            drawn(page.data)
        else:
            win.ready = False
            win.controls()
            win.bridge.submit(
                "render",
                VisibleFrame(drawn),
                index=index,
                zoom=scale * ratio,
                preview=True,
                **reading_options(win),
            )

    def clear_preview(self):
        if self.zoom_preview is not None:
            page, self.zoom_preview = self.zoom_preview, None
            page.hide()
            page.data = None
            page.deleteLater()

    def wanted(self):
        height = self.viewport().height()
        rows = self.geometry_map.visible(self.y, self.y + height)
        return sorted(rows, key=lambda i: abs(i - self.win.index))

    def arrange(self, y, x=None):
        if self.arranging or self.geometry_map is None:
            return
        self.arranging = True
        try:
            geom = self.geometry_map
            index = self.win.index
            view = self.viewport()
            horizontal = self.horizontalScrollBar()
            horizontal.setRange(0, max(0, geom.size(index)[0] - view.width()))
            horizontal.setPageStep(view.width())
            if x is not None:
                horizontal.setValue(x)
            height = view.height()
            self.maximum = max(0, geom.total - height)
            self.y = max(0, min(self.maximum, y))
            vertical = self.verticalScrollBar()
            vertical.setRange(0, min(LIMIT, self.maximum))
            vertical.setPageStep(max(1, self.encode(height)))
            vertical.setSingleStep(max(1, self.encode(55)))
            vertical.setValue(self.encode(self.y))
            wanted = set(self.wanted())
            self.failed.intersection_update(wanted)
            for i, page in tuple(self.pages.items()):
                if i != index and i not in wanted:
                    self.remove(i)
                    continue
                if not page.data:
                    continue
                left = max(0, (view.width() - page.width()) // 2)
                if page.width() > view.width():
                    left = -min(horizontal.value(), page.width() - view.width())
                page.move(left, geom.top(i) - self.y)
                page.show()
        finally:
            self.arranging = False
        self.schedule()

    def schedule(self):
        if self.win.navigation.active() and not self.refill.isActive():
            self.refill.start(0)

    def fill(self, idle=False):
        win = self.win
        if (
            self is not win.flow
            or not win.ready
            or (win.busy and not win.searching)
            or win.bridge.dead
            or win.bridge.stopping
            or self.geometry_map is None
            or not win.navigation.active()
        ):
            return
        generation = win.navigation.generation
        candidates = self.wanted()
        missing = next(
            (
                i
                for i in candidates
                if i not in self.failed and (i not in self.pages or self.pages[i].data is None)
            ),
            None,
        )
        if missing is None:
            if idle and candidates and len(candidates) < CACHE_PAGES:
                direction = win.navigation.direction
                target = max(candidates) + 1 if direction > 0 else min(candidates) - 1
                if 0 <= target < self.geometry_map.count:
                    win.navigation.preload(target)
            return
        key = self.key_for(missing)

        def received(data):
            if (
                self is not win.flow
                or generation != win.navigation.generation
                or (win.busy and not win.searching)
                or not win.ready
                or missing not in self.wanted()
            ):
                return
            if data is None:
                self.failed.add(missing)
                win.notify(f"Page {missing + 1:,} preview unavailable. Go to that page to retry.")
                self.schedule()
                return
            geom = self.geometry_map
            offset = self.y - geom.top(win.index)
            cost = self.neighbour_bytes() + win.canvas.data["image"].sizeInBytes()
            if cost + data["image"].sizeInBytes() > CACHE_BYTES:
                self.failed.add(missing)
                self.schedule()
                return
            geom.learn(missing, data["size"])
            page = self.pages.get(missing) or self.new_canvas(missing)
            page.show_page(data, win.zoom)
            if win.canvas.tiles:
                win.canvas.tiles.clear()
                win.canvas.update()
                win.navigation.scrolled()
            win.navigation.remember(key, data)
            self.arrange(geom.top(win.index) + offset)

        if key in win.cache:
            received(win.cache[key])
        else:
            win.bridge.submit(
                "prefetch",
                VisibleFrame(received),
                index=missing,
                zoom=key[2] * key[3],
                preview=True,
                **reading_options(win),
            )
