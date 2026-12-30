"""Exercise speculation independently from the normal thumbnail settle timer."""

import json
from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from apps.bridge import Bridge
from apps.navigation import Navigation
from apps.workspace import Workspace
from benchmarks.large import make_pdf
from tests.test_desktop import wait


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    previous = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)
    errors = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    path = tmp_path / "Predict.pdf"
    make_pdf(path, 18)
    before = path.read_bytes()
    shell = Workspace()
    shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    shell.show()
    try:
        first, other = shell.open_paths([path, path])
        wait(lambda: first.ready and not first.busy)
        # Keep the same physical raster size at each scale.
        first.zoom = 1.0 / first.devicePixelRatioF()
        first.render()
        wait(lambda: first.ready)
        assert not first.canvas.data.get("detail")
        yield shell, first, other
    finally:
        for tab in shell.documents():
            tab.bridge.stop(discard=True)
            tab.busy = False
        shell.close()
        shell.deleteLater()
        app.processEvents()
        app.setQuitOnLastWindowClosed(previous)
    assert not errors and path.read_bytes() == before


def test_wheel_commands_predict_once_and_coalesce_in_one_event_turn(workspace, monkeypatch):
    shell, doc, other = workspace
    nav = doc.navigation
    # Warm pages 1–4 without initiating any early speculation.
    requests = []
    monkeypatch.setattr(nav, "preload", requests.append)
    for n in (1, 2, 3):
        doc.goto(n)
        wait(lambda: doc.ready)
        assert not nav.turn_timer.isActive()
    requests.clear()
    doc.turn(-1)
    assert doc.ready and not nav.turn_timer.isActive()
    assert nav.idle.interval() == 42
    doc.turn(-1)
    assert doc.ready and nav.turn_request[-1] == 0
    doc.turn(1)
    assert doc.ready and not nav.turn_timer.isActive()
    assert nav.idle.interval() == 42
    doc.turn(1)
    assert doc.ready and nav.turn_request[-1] == 4
    assert not requests and doc.model.suspended
    assert nav.turn_timer.interval() < nav.idle.interval() == 96
    nav.idle.stop()
    wait(lambda: requests)
    assert requests == [4] and not nav.turn_timer.isActive()
    assert nav.turn_request is None
    doc.turn(-1)
    assert not nav.turn_timer.isActive()
    doc.turn(-1)
    assert nav.turn_timer.isActive()
    shell.tabs.setCurrentWidget(other)
    assert nav.turn_request is None and not nav.turn_timer.isActive()
    wait(lambda: other.ready)
    assert requests == [4] and doc.model.suspended
    shell.tabs.setCurrentWidget(doc)
    assert doc.index == 1 and doc.ready
    doc.turn(-1)
    assert doc.ready and doc.index == 0
    assert not nav.turn_timer.isActive()  # beginning of file


def test_pause_between_turns_ends_a_run(workspace, monkeypatch):
    _, doc, _ = workspace
    clock = [1.0]
    monkeypatch.setattr("apps.navigation.monotonic", lambda: clock[0])
    for target in (1, 2, 3, 0):
        doc.goto(target)
        wait(lambda: doc.ready)
    nav = doc.navigation
    doc.turn(1)
    assert nav.turn_request is None
    clock[0] += 1
    doc.turn(1)
    assert nav.turn_request is None and nav.idle.interval() == 42
    clock[0] += 0.125
    doc.turn(1)
    assert nav.turn_request[-1] == 4 and nav.idle.interval() == 96


def test_superseding_jump_and_tab_change_cannot_install_stale_frames(workspace, monkeypatch):
    shell, doc, other = workspace
    nav, bridge = doc.navigation, doc.bridge
    captured = []
    submit = bridge.submit

    def hold(action, callback, **kwargs):
        if action == "prefetch":
            captured.append((callback, kwargs, nav.idle.isActive(), nav.idle.interval()))
        else:
            submit(action, callback, **kwargs)

    monkeypatch.setattr(bridge, "submit", hold)
    doc.turn(1)
    wait(lambda: doc.ready)
    captured.clear()
    doc.turn(1)
    wait(lambda: doc.ready and captured)
    callback, spec, pending, delay = captured[0]
    assert spec["index"] == 3 and pending and delay == 96
    doc.goto(15)
    assert nav.turn_request is None and nav.distant
    wait(lambda: doc.ready)
    cache = list(doc.cache)
    callback(dict(doc.canvas.data, index=3, stale=True))
    assert list(doc.cache) == cache
    assert not nav.turn_timer.isActive()
    captured.clear()
    doc.turn(-1)
    wait(lambda: doc.ready)
    captured.clear()
    doc.turn(-1)
    wait(lambda: doc.ready and captured)
    callback, spec, pending, delay = captured[0]
    assert spec["index"] == 12 and pending and delay == 96
    shell.tabs.setCurrentWidget(other)
    cache = list(doc.cache)
    callback(dict(doc.canvas.data, index=12, stale=True))
    assert list(doc.cache) == cache
    wait(lambda: other.ready)
    assert doc.canvas.data["index"] == 13 and other.canvas.data["index"] == 0
    assert not any(frame.get("stale") for tab in shell.documents() for frame in tab.cache.values())


@pytest.mark.parametrize(
    "change",
    (
        "generation",
        "epoch",
        "revision",
        "zoom",
        "scale",
        "active",
        "busy",
        "searching",
        "flow",
        "detail",
        "dead",
        "stopping",
        "distant",
        "ready",
    ),
)
def test_late_timer_rechecks_context(change):
    # A timeout can be delivered after the user has moved on. No event-loop
    # timing assumptions or worker required for the invalidation cases.
    win = SimpleNamespace(
        key=(4, 6, 1.0, 1.5),
        index=6,
        model=SimpleNamespace(epoch=1),
        state={"count": 10},
        canvas=SimpleNamespace(data={}),
        devicePixelRatioF=lambda: 1.5,
        ready=True,
        busy=False,
        searching=False,
        flow=None,
        bridge=SimpleNamespace(dead=False, stopping=False),
    )
    called = []
    nav = SimpleNamespace(
        window=win,
        active=lambda: True,
        generation=11,
        run_length=1,
        distant=False,
        direction=1,
        turn_timer=SimpleNamespace(start=lambda _: None),
        preload=called.append,
    )
    nav._can_predict = lambda generation: Navigation._can_predict(nav, generation)
    nav.last_turn = (10, 1, monotonic())
    nav.idle = SimpleNamespace(start=lambda _: None)
    Navigation.after_turn(nav, 11)
    assert nav.turn_request[-1] == 7
    if change == "epoch":
        win.model.epoch += 1
    elif change == "generation":
        nav.generation += 1
    elif change == "revision":
        win.key = (5, 6, 1.0, 1.5)
    elif change == "zoom":
        win.key = (4, 6, 1.2, 1.5)
    elif change == "scale":
        win.devicePixelRatioF = lambda: 1.0
    elif change == "active":
        nav.active = lambda: False
    elif change == "detail":
        win.canvas.data["detail"] = True
    elif change == "distant":
        nav.distant = True
    elif change == "ready":
        win.ready = False
    elif change in ("dead", "stopping"):
        setattr(win.bridge, change, True)
    else:
        setattr(win, change, True)
    Navigation._predict_turn(nav)
    assert nav.turn_request is None and not called


def test_slow_prediction_survives_idle_and_promotes_once(workspace, monkeypatch):
    # Drive the real scheduler and both live timers, but hold a synthetic
    # transport until after the ordinary idle timeout.
    _, doc, _ = workspace
    nav = doc.navigation
    doc.goto(1)
    wait(lambda: doc.ready)
    nav.pause()
    sent = []
    bridge = Bridge()
    bridge.proc = True
    bridge.cancel = Event()
    bridge.pipe = SimpleNamespace(send_bytes=lambda message: sent.append(json.loads(message)))
    doc.cache.clear()
    with monkeypatch.context() as patch:
        patch.setattr(doc, "bridge", bridge)
        nav.direction = 1
        nav.resume()
        nav.last_turn = (nav.generation - 1, 1, monotonic())
        nav.after_turn(nav.generation)
        wait(lambda: not nav.idle.isActive() and not nav.turn_timer.isActive())
        assert [request["action"] for request in sent] == ["prefetch"]
        assert sent[0]["index"] == 2 and not bridge.queue
        doc.turn(1)
        assert bridge.active == "render" and not doc.ready and not bridge.queue
        assert doc.index == 2 and len(sent) == 1
        # User reverses before the promoted wire request finishes.
        doc.turn(-1)
        assert doc.index == 1 and ("render",) in bridge.queue
        bridge.receive({"data": {"stale": True}})
        assert not doc.ready and doc.canvas.data is None and not doc.cache
        nav.pause()
        bridge.stopping = True
        bridge.queue.clear()
