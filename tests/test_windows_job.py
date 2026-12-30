"""Synthetic, bounded Windows process trees only. No desktop or PID lookup."""

import multiprocessing as mp
import os
import subprocess
import sys
import time
from contextlib import closing, contextmanager

import pytest

from core import windows_job

if sys.platform != "win32":
    pytest.skip("Win32 process lifetime tests", allow_module_level=True)

import _winapi
from multiprocessing.reduction import duplicate


def _child(channel, mode):
    # Do not create a helper before the parent has attached its own job.
    if not channel.poll(15) or channel.recv_bytes() != b"start":
        return
    if mode == "idle":
        channel.send_bytes(b"ready")
        time.sleep(25)
    elif mode == "tool":
        # Run the real interpreter directly, bypassing a venv redirector.
        with subprocess.Popen(
            [
                sys._base_executable,
                "-I",
                "-B",
                "-c",
                "import time;print(1,flush=True);time.sleep(25)",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ) as tool:
            if tool.stdout.readline().strip() == b"1":
                channel.send_bytes(str(int(tool._handle)).encode())
            tool.wait()
    elif mode == "owner":
        with _running("idle") as (doc, remote), closing(windows_job.WorkerJob(doc)) as inner:
            if inner.restriction:
                channel.send_bytes(b"restricted")
                return
            remote.send_bytes(b"start")
            assert _receive(remote) == b"ready"
            channel.send_bytes(str(doc.sentinel).encode())
            if channel.poll(15) and channel.recv_bytes() == b"crash":
                os._exit(42)  # No Python finalizers, join or multiprocessing cleanup.


def _receive(channel):
    assert channel.poll(10), "Test child did not become ready"
    return channel.recv_bytes()


@contextmanager
def _running(mode):
    context = mp.get_context("spawn")
    channel, remote = context.Pipe()
    child = context.Process(target=_child, args=(remote, mode))
    child.start()
    remote.close()
    try:
        yield child, channel
    finally:
        channel.close()
        if child.is_alive():
            child.terminate()
        child.join(5)
        assert not child.is_alive()
        child.close()


@contextmanager
def _watch(parent, channel):
    channel.send_bytes(b"start")
    reply = _receive(channel)
    if reply == b"restricted":
        pytest.skip("Host job disallows further nesting")
    # Retain a separate waitable process handle, never a handle to its job.
    # The synthetic child holds the original handle until we end the test.
    handle = duplicate(int(reply), source_process=parent.sentinel)
    try:
        assert _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
        yield handle
    finally:
        _winapi.CloseHandle(handle)


def _attached(child):
    job = windows_job.WorkerJob(child)
    if job.restriction:
        pytest.skip(f"Host job disallows assignment: {job.restriction}")
    return job


@pytest.mark.parametrize("worker_crashes", [False, True])
def test_close_reaps_helper_and_leaves_other_documents_alone(worker_crashes):
    with (
        _running("idle") as (sibling, endpoint),
        closing(_attached(sibling)),
        _running("tool") as (worker, channel),
        closing(_attached(worker)) as job,
        _watch(worker, channel) as tool,
    ):
        endpoint.send_bytes(b"start")
        assert _receive(endpoint) == b"ready"
        if worker_crashes:
            worker.terminate()
            worker.join(5)
            assert not worker.is_alive()
            # The UI still owns a job handle. A disconnect must release it.
            assert _winapi.WaitForSingleObject(tool, 0) == _winapi.WAIT_TIMEOUT
        job.close()
        job.close()
        worker.join(5)
        assert not worker.is_alive()
        assert _winapi.WaitForSingleObject(tool, 5000) == _winapi.WAIT_OBJECT_0
        assert sibling.is_alive()


def test_abrupt_owner_exit_reaps_nested_worker():
    # Simulate a host launcher keeping its outer job open past the crash.
    with (
        _running("owner") as (owner, channel),
        closing(_attached(owner)),
        _watch(owner, channel) as doc,
    ):
        channel.send_bytes(b"crash")
        owner.join(5)
        assert owner.exitcode == 42
        assert _winapi.WaitForSingleObject(doc, 5000) == _winapi.WAIT_OBJECT_0


def test_incompatible_host_keeps_its_job(monkeypatch):
    with _running("idle") as (worker, channel), closing(_attached(worker)) as outer:
        channel.send_bytes(b"start")
        assert _receive(channel) == b"ready"

        def deny(job, child):
            assert child == worker.sentinel
            windows_job.c.set_last_error(5)
            return False

        monkeypatch.setattr(windows_job, "_assign", deny)
        fallback = windows_job.WorkerJob(worker)
        assert fallback.restriction.winerror == 5
        fallback.close()
        assert worker.is_alive()
        outer.close()
        worker.join(5)
        assert not worker.is_alive()


@pytest.mark.parametrize("stage, code", [("_set", 8), ("_assign", 5)])
def test_setup_failure_releases_handle_once(monkeypatch, stage, code):
    released = []
    release = windows_job._release

    def reject(*args):
        windows_job.c.set_last_error(code)
        return False

    def record(job):
        released.append(job)
        return release(job)

    monkeypatch.setattr(windows_job, "_release", record)
    monkeypatch.setattr(windows_job, stage, reject)
    # A denial without confirmed host membership must propagate.
    monkeypatch.setattr(windows_job, "_in_job", lambda *args: False)
    with _running("idle") as (worker, _):
        with pytest.raises(OSError) as failure:
            windows_job.WorkerJob(worker)
        assert failure.value.winerror == code
        assert len(released) == 1
        assert worker.is_alive()


def _helper_worker(channel, cancel, discarded):
    # This surrogate starts the same kind of subprocess used by the live OCR
    # backend but leaves it blocked waiting for standard input.
    import msvcrt

    from core.ocr import _ROOT, _verify_runtime

    if not channel.poll(12) or channel.recv_bytes() != b"start":
        return
    _verify_runtime("eng")
    with subprocess.Popen(
        [str(_ROOT / "tesseract.exe"), "stdin", "stdout", "--tessdata-dir", "tessdata"],
        cwd=_ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as tool:
        channel.send_bytes(str(int(tool._handle)).encode())
        channel.send_bytes(str(msvcrt.get_osfhandle(tool.stdin.fileno())).encode())
        if channel.poll(12) and channel.recv_bytes() == b"malformed":
            channel.send_bytes(b"{}")
            time.sleep(12)


@contextmanager
def _hold_stdin(doc):
    # Keep the input open independently of the document process. The helper
    # cannot simply exit on EOF and mask a missing job-close operation.
    writer = duplicate(int(_receive(doc.pipe)), source_process=doc.proc.sentinel)
    try:
        yield
    finally:
        _winapi.CloseHandle(writer)


@pytest.mark.parametrize("failure", ["process", "malformed"])
def test_lost_bridge_cleans_up_tesseract_before_showing_error(monkeypatch, failure):
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from apps.bridge import Bridge
    from core import worker

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(worker, "run", _helper_worker)
    with closing(worker.DocumentWorker()) as doc:
        if doc.job.restriction:
            pytest.skip("Host job disallows assignment")
        with _watch(doc.proc, doc.pipe) as tool, _hold_stdin(doc):
            assert _winapi.WaitForSingleObject(tool, 100) == _winapi.WAIT_TIMEOUT
            bridge = Bridge(doc)
            loop = QEventLoop(app)
            timer = QTimer(loop)
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            notifications = []

            def fatal(message):
                notifications.append((message, _winapi.WaitForSingleObject(tool, 2500)))
                loop.quit()

            bridge.fatal.connect(fatal)
            bridge.start()
            try:
                timer.start(8000)
                if failure == "process":
                    doc.proc.terminate()
                else:
                    doc.pipe.send_bytes(b"malformed")
                loop.exec()
                assert bridge.dead and len(notifications) == 1
                assert notifications[0][1] == _winapi.WAIT_OBJECT_0
                assert "reopen the original" in notifications[0][0]
                doc.proc.join(3)
                assert not doc.proc.is_alive()
                bridge.disconnected()
                assert len(notifications) == 1
            finally:
                timer.stop()
                bridge.stop()
            assert bridge.thread.isFinished()
            assert not doc.close(discard=True)


def test_failed_attachment_reaps_started_worker(monkeypatch):
    from core.worker import DocumentWorker

    observed = []

    def reject(proc):
        observed.append(duplicate(proc.sentinel))
        raise OSError("Failed to attach")

    monkeypatch.setattr(windows_job, "WorkerJob", reject)
    try:
        with pytest.raises(OSError, match="Failed to attach"):
            DocumentWorker()
        assert len(observed) == 1
        assert _winapi.WaitForSingleObject(observed[0], 0) == _winapi.WAIT_OBJECT_0
    finally:
        for handle in observed:
            _winapi.CloseHandle(handle)


def _poll_cancel(channel, flag, discarded):
    for _ in range(3):
        if not channel.poll(10) or channel.recv_bytes() != b"sample":
            return
        channel.send_bytes(bytes([flag.is_set()]))


def test_cancel_flag_visible_across_document_boundary(monkeypatch):
    from core import worker

    monkeypatch.setattr(worker, "run", _poll_cancel)
    with closing(worker.DocumentWorker()) as doc:
        for expected in (False, True, False):
            if expected:
                doc.cancel.set()
            else:
                doc.cancel.clear()
            doc.pipe.send_bytes(b"sample")
            assert _receive(doc.pipe) == bytes([expected])
        doc.proc.join(4)
        assert doc.proc.exitcode == 0


def _cooperative(channel, flag, acknowledged):
    # No Event.wait(). This helper can still observe cancellation after
    # communication fails, including on hosts which refuse another job.
    channel.send_bytes(b"ready")
    until = time.monotonic() + 5
    while time.monotonic() < until:
        if flag.is_set():
            acknowledged.value = 1
            break
        time.sleep(0.005)


@pytest.mark.parametrize("lost", [True, False])
def test_restricted_host_still_signals_cancellation(monkeypatch, lost):
    from types import SimpleNamespace

    from core import worker

    monkeypatch.setattr(worker, "run", _cooperative)
    monkeypatch.setattr(
        windows_job,
        "WorkerJob",
        lambda _: SimpleNamespace(restriction=OSError("Restricted job"), close=lambda: None),
    )
    with closing(worker.DocumentWorker()) as doc:
        assert _receive(doc.pipe) == b"ready"
        if lost:
            doc.disconnected()
            doc.proc.join(3)
            assert doc.proc.exitcode == 0
        assert doc.close(notify=False)


@pytest.mark.parametrize(
    "payload",
    [
        b"{}",
        b'{"error":null}',
        b'{"progress":[true,10]}',
        b'{"progress":[1,4294967296]}',
        b'{"progress":[1,2],"error":"bad"}',
        b'{"data":null,"pixels":false}',
        b'{"data":{},"pixels":1}',
        b"[" * 2000 + b"]" * 2000,
    ],
)
def test_invalid_reply_header_emits_only_loss(payload):
    from apps.bridge import Receiver

    class Pipe:
        packet = payload

        def recv_bytes(self, limit):
            packet, self.packet = self.packet, None
            if packet is None:
                raise EOFError
            return packet

    receiver = Receiver(Pipe())
    events = []
    receiver.progress.connect(lambda *_: events.append("progress"))
    receiver.response.connect(lambda *_: events.append("reply"))
    receiver.lost.connect(lambda: events.append("lost"))
    receiver.run()
    assert events == ["lost"]
