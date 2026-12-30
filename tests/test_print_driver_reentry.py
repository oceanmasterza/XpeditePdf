"""Nested driver callbacks without a QApplication, QPrinter or print queue."""

from types import SimpleNamespace

import pytest

from apps import printing
from apps.window import Window


@pytest.mark.parametrize("boundary", ["begin", "newPage", "drawImage", "end", "abort_cleanup"])
def test_worker_failure_inside_native_call(monkeypatch, boundary):
    """A worker disconnect during a modal driver call must never reenter the painter."""
    events, messages, pending = [], [], []
    host = SimpleNamespace(
        path="fixture.pdf",
        state={"can_print": True, "count": 2},
        model=SimpleNamespace(epoch=0),
        workspace=None,
        bridge=SimpleNamespace(dead=False, stopping=False),
        navigation=SimpleNamespace(resume=lambda: None),
        controls=lambda: None,
        notify=messages.append,
        present=lambda callback: callback(),
        show_error=messages.append,
        print_job=None,
        edit_dialog=None,
        busy=False,
        job=lambda action, callback, title, **opts: pending.append((callback, opts["index"])),
    )
    host.error = lambda message: Window.error(host, message)

    class Device:
        active = False

        def enter(self, operation):
            events.append(operation)
            if operation == boundary and not host.bridge.dead:
                host.bridge.dead = True
                host.error("Lost worker")
                events.append("returned")

        def begin(self, printer):
            self.active = True
            self.enter("begin")
            return True

        def isActive(self):
            return self.active

        def newPage(self):
            self.enter("newPage")
            return True

        def abort(self):
            self.enter("abort")
            return False  # Qt 6.11 Windows print engine

        def end(self):
            self.enter("abort_cleanup" if boundary == "abort_cleanup" else "end")
            self.active = False
            return True

    device = Device()
    area = SimpleNamespace(isValid=lambda: True, width=lambda: 576, height=lambda: 756)
    device.pageLayout = lambda: SimpleNamespace(paintRect=lambda units: area)
    device.isValid = lambda: True
    device.resolution = lambda: 300
    monkeypatch.setattr(printing, "QPainter", lambda: device)
    monkeypatch.setattr(printing, "draw_page", lambda *a, **kw: device.enter("drawImage"))
    job = printing.PrintJob(host, device, range(2))
    job.start()
    for step in range(2):
        if not pending:
            break
        callback, index = pending.pop(0)
        if step and boundary == "abort_cleanup":
            host.error("Cancelled")
        else:
            callback({"index": index})
    assert events[events.index(boundary) + 1] == "returned", events
    assert not pending and host.print_job is None and not device.active
    assert not any(m.startswith("Submitted") for m in messages)
    assert any("Lost worker" in m for m in messages)
