"""Worker bootstrap, raster framing and lifetime regressions."""

import gc
import json
import sys
from collections import deque
from threading import Event

import psutil
import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

import apps
import apps.window
from apps.bridge import Bridge, Receiver, receive_image
from core import worker


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


class Frames:
    """Synchronous byte transport with the same copy boundary as send_bytes."""

    def __init__(self, messages=()):
        self.input = deque(json.dumps(m).encode() for m in messages)
        self.output = deque()

    def recv_bytes(self, limit=None):
        if limit is None:
            return self.input.popleft()
        data = self.output.popleft()
        assert len(data) <= limit
        return data

    def send_bytes(self, data):
        self.output.append(bytes(data))

    def close(self):
        pass


@pytest.mark.parametrize("width", [1, 1024, 1025, 1026, 1027, 8193])
def test_aligned_and_padded_rgb_transport(width):
    from types import SimpleNamespace

    height = (
        29 if width == 1 else 2 * worker.strip_height(width, 8193 if width < 1028 else 1000) + 1
    )
    stride = 3 * width
    pixels = bytes(range(251)) * ((stride * height + 250) // 251)
    raster = SimpleNamespace(
        width=width, height=height, stride=stride, samples_mv=memoryview(pixels)[: stride * height]
    )
    pipe = Frames()
    worker.send_pixels(pipe, raster)
    assert max(map(len, pipe.output)) <= worker.STRIP_BYTES
    if width != 1:
        assert len(pipe.output) == 3
    image = receive_image(pipe, width, height)
    assert not pipe.output
    del pipe, raster
    gc.collect()
    dest = image.constBits()
    for row in range(height):
        start = row * image.bytesPerLine()
        assert dest[start : start + stride] == pixels[row * stride : (row + 1) * stride]
        assert not any(dest[start + stride : start + image.bytesPerLine()])


@pytest.mark.parametrize(
    "width,height", [(0, 1), (1, -1), (1, 8194), (8194, 1), (True, 1), (1, 2.0), (8193, 8193)]
)
def test_bad_header_rejected_before_read(width, height):
    with pytest.raises(ValueError, match="dimensions"):
        receive_image(None, width, height)


def test_partial_frame_is_not_emitted(qt):
    pipe = Frames()
    width = 1024
    rows = worker.strip_height(width, 900)
    header = {"data": {"width": width, "height": rows + 1}, "pixels": True}
    pipe.send_bytes(json.dumps(header).encode())
    pipe.send_bytes(bytes(width * rows * 3))
    pipe.send_bytes(b"incomplete")
    receiver = Receiver(pipe)
    responses = []
    receiver.response.connect(responses.append)
    receiver.lost.connect(lambda: responses.append("lost"))
    receiver.run()
    assert responses == ["lost"]


def test_cancelled_print_does_not_corrupt_next_frame(source):
    cancelled = Event()
    cancelled.set()
    pipe = Frames(
        [
            {"action": "open", "path": str(source)},
            {"action": "print_page", "index": 0, "zoom": 6},
            {"action": "thumb", "index": 1, "zoom": 1},
            {"action": "stop"},
        ]
    )
    worker.run(pipe, cancelled)
    assert json.loads(pipe.output.popleft())["data"]["count"] == 3
    assert "cancel" in json.loads(pipe.output.popleft())["error"].lower()
    header = json.loads(pipe.output.popleft())
    image = receive_image(pipe, header["data"]["width"], header["data"]["height"])
    assert not image.isNull()
    assert not pipe.output


@pytest.mark.parametrize("editor", [True, False])
def test_boot_failure_does_not_leave_worker(monkeypatch, source, editor):
    ids = []

    def fail(mode, worker):
        assert editor is mode
        ids.append(worker.proc.pid)
        assert worker.proc.is_alive()
        raise RuntimeError("Startup failed")

    monkeypatch.setattr(sys, "argv", ["app", str(source)])
    monkeypatch.setattr(apps.window, "launch", fail)
    with pytest.raises(RuntimeError, match="Startup failed"):
        apps.launch(editor)
    assert len(ids) == 1 and not psutil.pid_exists(ids[0])
    with source.open("r+b"):
        pass


def test_empty_launch_does_not_create_worker(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["Reader"])
    monkeypatch.setattr(worker, "DocumentWorker", lambda: pytest.fail("unnecessary worker"))
    calls = []
    monkeypatch.setattr(apps.window, "launch", lambda _, worker: calls.append(worker))
    apps.launch(False)
    assert calls == [None]


def test_warm_worker_reused_for_large_screen_and_print(source, session, qt):
    prepared = worker.DocumentWorker()
    pid = prepared.proc.pid
    bridge = Bridge(prepared)
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    errors = []
    for signal in (bridge.failed, bridge.fatal, bridge.paint_error):
        signal.connect(errors.append)
        signal.connect(loop.quit)

    def request(action, **options):
        received = []

        def done(data):
            received.append(data)
            loop.quit()

        timer.start(10000)
        bridge.submit(action, done, **options)
        loop.exec()
        timer.stop()
        assert not errors and len(received) == 1
        assert bridge.proc.pid == pid
        return received.pop()

    try:
        assert request("open", path=str(source))["count"] == 3
        for action in ("render", "print_page"):
            data = request(action, index=1, zoom=6)
            image = data["image"]
            expected, pixels = session.render(1, 6, printing=action == "print_page")
            width, height = expected["width"], expected["height"]
            assert (width, height) == (image.width(), image.height())
            assert len(pixels) > 30 * 1024**2
            actual = image.constBits()
            for row in range(height):
                start = row * image.bytesPerLine()
                assert (
                    actual[start : start + width * 3]
                    == pixels[row * width * 3 : (row + 1) * width * 3]
                )
            del image, data, actual, pixels
    finally:
        bridge.stop()
        prepared.close()
    assert not psutil.pid_exists(pid)
