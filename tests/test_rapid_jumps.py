"""Drive actual Window and Bridge transitions with a synthetic, single-file transport.

All responses, idle periods and turns are explicit. There is no timing assertion.
"""

import json
from threading import Event

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from apps.navigation import CACHE_BYTES, CACHE_PAGES
from apps.window import Window


class Driver:
    now = 1.0

    def __init__(self, win):
        self.win = win
        self.bridge = win.bridge
        self.nav = win.navigation
        self.sent = []
        self.bridge.proc = True
        self.bridge.pipe = self
        self.bridge.cancel = Event()

    def send_bytes(self, wire):
        self.sent.append(json.loads(wire))

    def finish(self):
        request = self.bridge.request
        index = request["index"]
        image = QImage(16, 16, QImage.Format.Format_RGB888)
        image.fill(0xFF000000 | index)
        data = dict(index=index, image=image, size=(16, 16), words=[], detail=False)
        self.bridge.receive({"data": data})

    def painted(self, *, fire=True):
        self.bridge.deferred.stop()
        if not self.win.ready:
            self.bridge.pump()
            assert self.bridge.request["action"] == "render"
            self.finish()
        assert self.win.ready
        assert self.win.canvas.data["index"] == self.win.index
        assert self.win.canvas.data["image"].pixelColor(0, 0).blue() == self.win.index
        assert len(self.win.cache) <= CACHE_PAGES
        assert sum(v["image"].sizeInBytes() for v in self.win.cache.values()) <= CACHE_BYTES
        if fire and self.nav.turn_timer.isActive():
            self.nav.turn_timer.stop()
            self.nav._predict_turn()

    def turn(self, step=1, *, fire=True):
        self.win.turn(step)
        self.painted(fire=fire)

    def dwell(self, milliseconds):
        self.now += milliseconds / 1000
        if self.nav.turn_timer.isActive() and self.nav.turn_timer.interval() <= milliseconds:
            self.nav.turn_timer.stop()
            self.nav._predict_turn()
        if self.nav.idle.isActive() and self.nav.idle.interval() <= milliseconds:
            self.nav.idle.stop()
            self.nav.background()

    def expect(self, index):
        assert self.bridge.request["action"] == "prefetch"
        assert self.bridge.request["index"] == index

    def blocked_jump(self, *, repeat=True):
        self.turn()
        self.turn()
        self.expect(3)
        self.win.goto(120 if repeat else 40)
        # The first surprise remains blocked. No parallel or cancelled request.
        assert not self.win.ready and not self.bridge.cancel.is_set()
        assert ("render",) in self.bridge.queue
        self.expect(3)
        self.finish()
        assert not self.win.ready and all(key[1] != 3 for key in self.win.cache)
        self.painted()
        if repeat:
            self.turn(-1)
            self.turn(-1)
            self.expect(117)
            self.win.goto(40)
            self.finish()
            self.painted()


@pytest.fixture
def reader(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    win = Window()
    drive = Driver(win)
    monkeypatch.setattr("apps.navigation.monotonic", lambda: drive.now)
    win.path = tmp_path / "Synthetic.pdf"
    try:
        win.revision(dict(count=180, revision=1, dirty=False, reason=""), False)
        drive.painted()
        yield drive
    finally:
        win.bridge.proc = None
        win.bridge.stop()
        win.navigation.pause()
        win.deleteLater()
        app.processEvents()


def test_repeated_short_runs_hold_only_one_prediction_then_recover(reader):
    reader.blocked_jump()
    for step, target, dwell in [(-1, 80, 4), (1, 20, 12), (1, 160, 16), (-1, 60, 18)]:
        reader.turn(step)
        assert reader.nav.idle.interval() == 42
        reader.turn(step)
        assert reader.nav.idle.interval() == 96
        reader.dwell(dwell)
        assert reader.bridge.request is None and not reader.bridge.queue
        reader.win.goto(target)
        reader.painted()
    reader.turn()
    reader.turn()
    assert reader.bridge.request is None
    reader.turn()
    reader.expect(64)
    reader.turn()
    reader.expect(65)
    assert sum(req["index"] == 64 for req in reader.sent) == 1  # promoted


@pytest.mark.parametrize("pause", ["jump", "first turn"])
def test_normal_reading_restores_two_turn_policy(reader, pause):
    reader.blocked_jump()
    if pause == "jump":
        reader.dwell(54)
    reader.turn()
    if pause == "first turn":
        reader.dwell(54)
        reader.expect(42)
    reader.turn()
    reader.expect(43)
    # A settled cadence consumes the predicted frame without another dispatch.
    for index in range(43, 52):
        reader.finish()
        reader.dwell(54)
        before = len(reader.sent)
        reader.turn()
        assert len(reader.sent) == before + 1
        reader.expect(index + 1)


def test_cached_jump_does_not_train_or_install_stale_frame(reader):
    reader.turn()
    reader.turn()
    reader.expect(3)
    reader.win.goto(0)
    assert reader.win.ready and not reader.bridge.queue
    reader.finish()
    reader.turn()
    reader.turn()
    reader.expect(3)


def test_cached_prediction_target_does_not_renew_caution(reader):
    reader.win.goto(43)
    reader.painted()
    key = reader.win.key
    saved = reader.win.cache[key]
    reader.win.goto(0)
    reader.painted()
    reader.blocked_jump()
    # An unrelated prefetch can already have populated this target.
    reader.nav.remember(key, saved)
    reader.turn()
    reader.turn()
    assert reader.bridge.request is None
    assert any(key[1] == 43 for key in reader.win.cache)
    reader.win.goto(80)
    reader.painted()
    reader.turn()
    reader.turn()
    reader.expect(83)


def test_idle_retries_suppressed_guess_and_reading_expires_the_run(reader):
    reader.blocked_jump()
    reader.turn()
    reader.turn()
    assert reader.bridge.request is None
    reader.dwell(300)
    reader.expect(43)
    reader.finish()
    reader.turn()
    assert reader.bridge.request is None and reader.nav.idle.interval() == 42
    reader.turn()
    reader.expect(45)


@pytest.mark.parametrize("completed", [True, False])
def test_no_backoff_if_previous_guess_finished_or_not_dispatched(reader, completed):
    reader.turn()
    reader.turn(fire=completed)
    if completed:
        reader.finish()
        assert reader.bridge.active == "prefetch" and reader.bridge.request is None
    else:
        assert reader.nav.turn_timer.isActive()
    reader.win.goto(40)
    reader.painted()
    reader.turn()
    reader.turn()
    reader.expect(43)


def test_epoch_change_does_not_inherit_backoff(reader):
    reader.blocked_jump()
    reader.win.model.refresh(reader.win.state["count"])
    reader.turn()
    reader.turn()
    reader.expect(43)


def test_epoch_change_does_not_renew_suppression(reader):
    reader.blocked_jump()
    reader.turn()
    reader.turn()
    assert reader.bridge.request is None
    reader.win.model.refresh(reader.win.state["count"])
    reader.win.goto(80)
    reader.painted()
    reader.turn()
    reader.turn()
    reader.expect(83)


def test_third_turn_requires_an_unbroken_run(reader):
    reader.blocked_jump()
    reader.turn()
    reader.turn()
    reader.turn(-1)
    assert reader.bridge.request is None
    reader.turn(-1)
    reader.expect(39)  # 40 is cached, 39 is the next guess


def test_one_interruption_keeps_the_fast_third_turn(reader):
    reader.blocked_jump(repeat=False)
    reader.turn()
    reader.turn()
    reader.expect(43)
    reader.turn()
    reader.expect(44)


def test_different_run_lengths_do_not_suppress_the_next_prediction(reader):
    reader.blocked_jump(repeat=False)
    for _ in range(6):
        reader.turn()
    reader.expect(47)
    reader.win.goto(120)
    reader.finish()
    reader.painted()
    reader.turn()
    reader.turn()
    reader.expect(123)
    reader.win.goto(80)
    reader.finish()
    reader.painted()
    reader.turn()
    reader.turn()
    reader.expect(83)


def test_only_matched_length_is_skipped_on_a_longer_run(reader):
    for target in (40, 80):
        for _ in range(4):
            reader.turn()
        reader.expect(reader.win.index + 1)
        reader.win.goto(target)
        reader.finish()
        reader.painted()
    reader.turn()
    reader.turn()
    reader.expect(83)
    reader.turn()
    reader.expect(84)
    reader.turn()
    assert reader.bridge.request is None
    reader.turn()
    reader.expect(86)


def test_retry_at_22ms_preserves_fast_third_turn_without_duplicate_dispatch(reader):
    reader.blocked_jump()
    reader.turn()
    reader.turn()
    assert reader.nav.turn_timer.isActive()
    assert reader.nav.turn_timer.interval() == 22
    assert reader.bridge.request is None
    reader.dwell(23)
    reader.expect(43)
    reader.finish()
    before = len(reader.sent)
    reader.turn()
    assert len(reader.sent) == before + 1
    reader.expect(44)


def test_retry_after_epoch_change_is_dropped(reader):
    reader.blocked_jump()
    reader.turn()
    reader.turn()
    reader.win.model.refresh(reader.win.state["count"])
    reader.dwell(23)
    assert reader.bridge.request is None


def test_inflight_prefetch_from_other_generation_is_not_evidence(reader):
    for index in (5, 6, 7, 0):
        reader.win.goto(index)
        reader.painted()
    reader.turn()
    reader.turn()
    reader.expect(3)
    reader.win.goto(5)
    assert reader.win.ready
    reader.turn()
    reader.turn()
    reader.win.goto(40)
    assert reader.nav.interruption is None
    reader.finish()
    reader.painted()
    assert reader.win.index == 40
