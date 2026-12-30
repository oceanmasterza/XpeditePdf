"""Offline reading of checked, page-sized text. No automatic playback on opening."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)
from shiboken6 import isValid

from core.speech_service import valid_text

from .speech_driver import SpeechDriver
from .text_choice import label

_ERRORS = {
    "unavailable": "The Windows speech component is unavailable.",
    "voice": "This local voice is unavailable.",
    "endpoint": "Windows could not open the audio output device.",
    "timeout": "The speech engine did not respond in time.",
    "invalid": "This text could not be spoken safely.",
    "state": "The voice is no longer ready.",
}
_HINT = "Uses the PDF text layer. Font mappings and reading order can differ from the visible page."


def target(win):
    if (
        not win.ready
        or not win.path
        or not win.state.get("can_copy")
        or win.bridge.dead
        or win.bridge.stopping
        or win.print_job
        or not win.navigation.active()
    ):
        return None
    return (
        win.bridge,
        win.path,
        win.model.epoch,
        win.state["revision"],
        win.index,
        win.state["count"],
    )


def selection(win):
    return [list(word[:5]) for word in win.canvas.selected]


def start(win):
    identity = target(win)
    if identity is None or win.busy:
        return
    dialog = ReadAloud(win, identity, SpeechDriver())
    # Avoid starting overlapping speech from another window of this app.
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.show()


class ReadAloud(QDialog):
    def __init__(self, win, identity, driver):
        super().__init__(win)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Read aloud")
        screen = win.screen().availableGeometry()
        self.resize(min(598, screen.width() - 28), min(410, screen.height() - 56))
        self.identity = identity
        self.selected = selection(win)
        self.driver = driver
        self.phase = "loading"
        self.closed = self.fetching = False
        self.sequence = 0
        self.request = 0
        # Parent destruction may bypass QDialog.done.
        self.destroyed.connect(driver.finish)
        self.active = None
        self.page = win.index
        self.total = win.state["count"]
        self.chunks = []
        self.cursor = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("Read aloud", "dialogHeading"))
        head.addStretch()
        mode = label("Offline   ·   Windows voices", "subtitle")
        mode.setWordWrap(False)
        head.addWidget(mode)
        layout.addLayout(head)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        self.scope = QComboBox()
        if self.selected:
            self.scope.addItem("Selected text", "selection")
        self.scope.addItem(f"Current page ({win.index + 1:,})", "page")
        if win.index and win.index + 1 < self.total:
            self.scope.addItem("From here to the end", "remaining")
        if self.total > 1:
            self.scope.addItem("Whole document", "all")
        self.voice = QComboBox()
        self.speed = QComboBox()
        for speed in range(-3, 4):
            self.speed.addItem("Normal" if speed == 0 else f"{speed:+}", speed)
        self.speed.setCurrentIndex(3)
        for n, (name, field) in enumerate(
            (("Read", self.scope), ("Voice", self.voice), ("Speed", self.speed))
        ):
            field.setAccessibleName(name)
            field.setMinimumContentsLength(6)
            field.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            caption = label(name, "subtitle")
            caption.setBuddy(field)
            grid.addWidget(caption, 0, n)
            grid.addWidget(field, 1, n)
            grid.setColumnStretch(n, (4, 5, 2)[n])
        layout.addLayout(grid)
        self.status = label("Checking for local voices…")
        self.status.setAccessibleName("Reading status")
        layout.addWidget(self.status)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("Current passage")
        self.preview.setTabChangesFocus(True)
        self.preview.setPlaceholderText("The passage being read will appear here.")
        self.preview.setMinimumSize(320, 68)
        layout.addWidget(self.preview, 1)
        layout.addWidget(label(_HINT, "subtitle"))
        buttons = QHBoxLayout()
        self.play = QPushButton("Play")
        self.play.setObjectName("primary")
        self.pause = QPushButton("Pause")
        self.stop = QPushButton("Stop")
        self.close_button = QPushButton("Close")
        for button, action in (
            (self.play, self.begin),
            (self.pause, self.pause_resume),
            (self.stop, self.interrupt),
            (self.close_button, self.reject),
        ):
            if button is self.close_button:
                buttons.addStretch()
            button.setAutoDefault(False)
            for key in ("Return", "Enter"):
                press = QShortcut(QKeySequence(key), button)
                press.setContext(Qt.ShortcutContext.WidgetShortcut)
                press.setAutoRepeat(False)
                press.activated.connect(button.click)
            button.clicked.connect(action)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.setTabOrder(self.scope, self.voice)
        self.setTabOrder(self.voice, self.speed)
        self.setTabOrder(self.speed, self.play)
        self.setTabOrder(self.play, self.pause)
        self.setTabOrder(self.pause, self.stop)
        self.setTabOrder(self.stop, self.close_button)
        self.setTabOrder(self.close_button, self.preview)

        driver.ready.connect(self.ready)
        driver.state.connect(self.spoken)
        driver.failed.connect(self.failed)
        win.bridge.fatal.connect(self.lost)
        win.bridge.failed.connect(self.document_error)
        self.watch = QTimer(self)
        self.watch.timeout.connect(self.check_view)
        self.change("loading", "Checking for local voices…")
        driver.start()

    def change(self, phase, message):
        self.phase = phase
        self.status.setText(message)
        idle = phase == "idle"
        for control in (self.scope, self.voice, self.speed, self.play):
            control.setEnabled(idle)
        self.pause.setText("Resume" if phase == "paused" else "Pause")
        self.pause.setEnabled(phase in ("playing", "paused"))
        self.stop.setEnabled(
            phase in ("reading", "starting", "playing", "pausing", "paused", "resuming")
        )
        if not self.stop.isEnabled() and phase != "stopping":
            self.watch.stop()
        elif not self.watch.isActive():
            self.watch.start(160)

    def check_view(self):
        if self.closed or self.phase == "failed":
            return False
        win = self.parentWidget()
        if (
            target(win) != self.identity
            or (win.busy and not self.fetching)
            or (self.scope.currentData() == "selection" and selection(win) != self.selected)
        ):
            self.lost()
            return False
        return True

    def ready(self, items):
        if not self.check_view():
            return
        if not items:
            self.fail(
                "No supported local voice found. Microsoft David or Zira Desktop is required."
            )
            return
        for item in items:
            short = item["name"].removeprefix("Microsoft ").removesuffix(" Desktop")
            self.voice.addItem(short + "  ·  " + item["language"], item["id"])
            self.voice.setItemData(
                self.voice.count() - 1, item["name"], Qt.ItemDataRole.ToolTipRole
            )
        self.change("idle", "Choose what to read, then press Play.")
        self.scope.setFocus()

    def failed(self, code):
        self.fail(_ERRORS.get(code, "Windows could not complete the speech request."))

    def lost(self):
        self.fail("The document or view changed. Close this panel and open Read aloud again.")

    def fail(self, message):
        if self.closed:
            return
        self.driver.finish()
        self.active = None
        self.chunks = []
        self.preview.clear()
        self.change("failed", message)

    def begin(self):
        if self.phase != "idle" or not self.check_view():
            return
        scope = self.scope.currentData()
        self.page = 0 if scope == "all" else self.identity[4]
        self.end = self.total if scope in ("all", "remaining") else self.page + 1
        self.empty = self.read_count = 0
        self.preview.clear()
        self.fetch()

    def fetch(self):
        if not self.check_view():
            return
        self.change("reading", f"Checking text on page {self.page + 1:,} of {self.total:,}…")
        self.fetching = True
        self.chunks = []
        self.cursor = 0
        opts = dict(index=self.page, revision=self.identity[3])
        if self.scope.currentData() == "selection":
            opts["selection"] = self.selected
        self.request += 1
        token = self.request

        def receive(data):
            if isValid(self) and token == self.request:
                self.received(data)

        self.parentWidget().job("read_aloud", receive, "Preparing local speech", **opts)

    def document_error(self):
        if not self.closed and self.fetching:
            self.fetching = False
            self.fail("The document could not be read. Close this panel and try again.")

    def received(self, data):
        if self.closed or not self.fetching:
            return
        self.fetching = False
        if not self.check_view():
            return
        if self.phase == "stopping" or getattr(self.parentWidget(), "cancelling", False):
            self.stopped()
            return
        if isinstance(data, dict) and set(data) == {"problem"} and isinstance(data["problem"], str):
            self.preview.setPlainText(data["problem"][:240])
            self.change("idle", f"Stopped before reading page {self.page + 1:,}.")
            return
        if (
            not isinstance(data, dict)
            or set(data) != {"index", "revision", "chunks"}
            or type(data["index"]) is not int
            or data["index"] != self.page
            or type(data["revision"]) is not int
            or data["revision"] != self.identity[3]
            or type(data["chunks"]) is not list
            or len(data["chunks"]) > 64000
            or not all(valid_text(text) for text in data["chunks"])
            or sum(map(len, data["chunks"])) > 64000
        ):
            self.fail("The next passage could not be verified.")
            return
        self.chunks = data["chunks"]
        if self.chunks:
            self.read_count += 1
        else:
            self.empty += 1
        self.advance()

    def send(self, action, **extra):
        if not self.driver.send(dict(action=action, seq=self.active, **extra)):
            self.failed("unavailable")

    def advance(self):
        if not self.check_view():
            return
        if self.cursor == len(self.chunks):
            self.chunks = []
            self.page += 1
            if self.page < self.end:
                self.fetch()
            elif not self.read_count:
                self.change(
                    "idle",
                    "No readable text found. Scans and invisible OCR layers are unavailable.",
                )
            else:
                skipped = ""
                if self.empty:
                    noun = "page" if self.empty == 1 else "pages"
                    skipped = f"   ·   {self.empty:,} {noun} without text"
                count = f"{self.read_count:,} pages" if self.read_count != 1 else "1 page"
                if self.scope.currentData() == "selection":
                    count = "Selected text"
                self.change("idle", f"Finished reading   ·   {count}" + skipped)
            return
        self.sequence += 1
        self.active = self.sequence
        text = self.chunks[self.cursor]
        self.preview.setPlainText(text)
        self.change("starting", self.location("Preparing"))
        self.send("speak", voice=self.voice.currentData(), rate=self.speed.currentData(), text=text)

    def location(self, verb):
        return (
            f"{verb}   ·   Page {self.page + 1:,} of {self.total:,}"
            f"   ·   Passage {self.cursor + 1:,} of {len(self.chunks):,}"
        )

    def spoken(self, seq, state):
        if self.closed or seq != self.active or not self.check_view():
            return
        if state in ("completed", "interrupted"):
            self.active = None
            if self.phase == "stopping" or state == "interrupted":
                self.stopped()
                return
            self.cursor += 1
            if self.phase in ("pausing", "paused") and (
                self.cursor < len(self.chunks) or self.page + 1 < self.end
            ):
                self.change("paused", "Paused between passages.")
            else:
                self.advance()
        elif self.phase != "stopping":
            if state == "paused":
                self.change("paused", self.location("Paused"))
            elif state == "speaking":
                self.change("playing", self.location("Reading"))

    def pause_resume(self):
        if not self.check_view():
            return
        if self.phase == "playing":
            self.change("pausing", "Pausing…")
            self.send("pause")
        elif self.phase == "paused":
            if self.active is None:
                self.advance()
            else:
                self.change("resuming", "Resuming…")
                self.send("resume")

    def interrupt(self):
        if not self.stop.isEnabled():
            return
        self.change("stopping", "Stopping…")
        if self.fetching:
            self.parentWidget().cancel_job()
        elif self.active is not None:
            self.send("interrupt")
        else:
            self.stopped()

    def stopped(self):
        self.active = None
        self.chunks = []
        self.preview.clear()
        self.change("idle", "Reading stopped.")

    def hideEvent(self, event):
        if not self.closed and not self.isVisible():
            self.request += 1
            if self.fetching:
                self.fetching = False
                self.parentWidget().cancel_job()
            self.fail("Reading stopped because the controls were hidden. Reopen Read aloud.")
        super().hideEvent(event)

    def done(self, result):
        if self.closed:
            return
        self.closed = True
        self.watch.stop()
        if self.fetching:
            self.parentWidget().cancel_job()
        self.driver.finish()
        self.chunks = []
        self.selected = []
        super().done(result)
