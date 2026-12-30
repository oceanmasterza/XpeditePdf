"""Exercise real local locks with a simulated clock and no PDF processing."""

import os
import sys
from threading import Event
from types import ModuleType, SimpleNamespace

import pytest

from core import batch_watch as watcher

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows directory and source pins")


@pytest.fixture
def folders(tmp_path):
    inbox = tmp_path / "Inbox"
    output = tmp_path / "Output"
    inbox.mkdir()
    output.mkdir()
    return inbox, output


@pytest.fixture
def fake(monkeypatch):
    clock = SimpleNamespace(now=0.0, sleeps=[], tick=None)

    def sleep(seconds):
        assert 0 < seconds <= 0.1
        clock.sleeps.append(seconds)
        clock.now += seconds
        if clock.tick:
            clock.tick()

    monkeypatch.setattr(watcher, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    flow = ModuleType("core.batch_flow")
    flow.calls = []
    flow.validated = []
    flow.clock = clock

    def validate(workflow):
        flow.validated.append(workflow)
        return dict(workflow)

    def dispatch(paths, destination, snapshot, **options):
        flow.calls.append((paths, destination, snapshot, options, clock.now))
        return [dict(status="completed")]

    flow.validate_flow = validate
    flow.run_flow = dispatch
    monkeypatch.setitem(sys.modules, "core.batch_flow", flow)
    return flow


def test_finite_schedule_deduplicates_versions_and_respects_snapshot(folders, fake):
    inbox, output = folders
    path = inbox / "new.PDF"
    path.write_bytes(b"first")
    (inbox / "draft.pdf.part").write_bytes(b"partial")
    sub = inbox / "other"
    sub.mkdir()
    (sub / "nested.pdf").write_bytes(b"ignore")
    workflow = {"operation": "text"}
    cancel, pause = Event(), Event()
    events = []
    progress = events.append

    def change_once():
        if fake.clock.now >= 0.3:
            path.write_bytes(b"second revision")
            workflow.clear()
            fake.clock.tick = None

    fake.clock.tick = change_once
    counts = watcher.watch(
        inbox,
        output,
        workflow,
        cycles=3,
        interval=0.2,
        settle=0.15,
        cancel=cancel,
        pause=pause,
        progress=progress,
    )
    assert counts == {"completed": 2} and len(fake.validated) == 1
    assert [call[-1] for call in fake.calls] == pytest.approx([0.15, 0.5])
    assert fake.clock.now == pytest.approx(0.7)
    for cycle, (paths, dest, snapshot, options, _) in enumerate(fake.calls, 1):
        assert paths == [path] and dest == output and snapshot == {"operation": "text"}
        assert options["cancel"] is cancel and options["pause"] is pause
        options["progress"](dict(index=1, status="completed"))
        assert events[-1] == dict(index=1, cycle=cycle, status="completed")


def test_cleared_recovery_retries_same_version(folders, fake):
    (folders[0] / "scan.pdf").write_bytes(b"unchanged")
    replies = iter([dict(status="failed", code="recovery"), dict(status="completed", code="ok")])
    fake.run_flow = lambda *a, **kw: [next(replies)]
    assert watcher.watch(*folders, {}, cycles=3, interval=1, settle=0.1) == {
        "failed": 1,
        "completed": 1,
    }


def test_mid_settle_write_waits_for_another_cycle(folders, fake):
    inbox, output = folders
    path = inbox / "private.pdf"
    path.write_bytes(b"partial")
    events = []

    def finish():
        path.write_bytes(b"complete")
        fake.clock.tick = None

    fake.clock.tick = finish
    assert watcher.watch(
        inbox, output, {}, interval=0.2, settle=0.1, cycles=2, progress=events.append
    ) == {
        "unavailable": 1,
        "completed": 1,
    }
    assert len(fake.calls) == 1 and fake.calls[0][-1] == pytest.approx(0.4)
    assert events == [dict(status="unavailable", code="changing", cycle=1, index=1)]


def test_busy_empty_and_aliased_files_do_not_block_ready_input(folders, fake):
    inbox, output = folders
    busy, ready, aliased = (inbox / f"{name}.pdf" for name in ["busy", "ready", "alias"])
    ready.write_bytes(b"ready")
    aliased.write_bytes(b"private")
    (output / "alias.txt").hardlink_to(aliased)
    (inbox / "empty.pdf").touch()
    events = []
    with busy.open("wb") as writer:
        writer.write(b"unfinished")
        writer.flush()
        result = watcher.watch(inbox, output, {}, cycles=1, progress=events.append)
    assert result == {"unavailable": 3, "completed": 1}
    assert events == [
        dict(status="unavailable", code="input", cycle=1, index=i) for i in range(1, 4)
    ]
    assert [call[0] for call in fake.calls] == [[ready]]


def test_hold_both_directories_and_source_during_dispatch(folders, fake):
    inbox, output = folders
    path = inbox / "source.pdf"
    path.write_bytes(b"untouched")

    def locked(paths, *_args, **_kwargs):
        assert paths == [path]
        for item in [path, inbox, output]:
            with pytest.raises(OSError):
                item.rename(item.with_name("moved"))
        with pytest.raises(OSError):
            path.write_bytes(b"replacement")
        return [dict(status="skipped")]

    fake.run_flow = locked
    assert watcher.watch(inbox, output, {}, cycles=2, settle=0, interval=0) == {"skipped": 1}
    assert path.read_bytes() == b"untouched"
    path.rename(path.with_name("released.pdf"))


def test_pause_and_cancel_empty_inbox(folders, fake):
    cancel, pause = Event(), Event()
    events = []
    pause.set()

    def stop():
        if len(fake.clock.sleeps) == 1:
            pause.clear()
        else:
            cancel.set()

    fake.clock.tick = stop
    assert (
        watcher.watch(*folders, {}, interval=60, cancel=cancel, pause=pause, progress=events.append)
        == {}
    )
    assert events == [dict(status="paused")] and len(fake.validated) == 1
    assert fake.clock.now == pytest.approx(0.2) and not fake.calls


def test_cancel_while_settling_or_between_files(folders, fake):
    inbox, output = folders
    for key in ("z", "A"):
        (inbox / f"{key}.pdf").write_bytes(b"item")
    cancel = Event()
    fake.clock.tick = cancel.set
    assert watcher.watch(inbox, output, {}, cancel=cancel, settle=30) == {}
    assert not fake.calls and fake.clock.now == pytest.approx(0.1)
    cancel.clear()
    fake.clock.tick = None

    def first(paths, *_args, **_kwargs):
        assert paths == [inbox / "A.pdf"]
        cancel.set()
        return [dict(status="verified")]

    fake.run_flow = first
    assert watcher.watch(inbox, output, {}, cancel=cancel) == {"verified": 1}
    assert fake.clock.now == pytest.approx(5.1)


def test_disjoint_existing_local_ntfs_only(folders, fake, monkeypatch):
    inbox, output = folders
    nested = inbox / "out"
    nested.mkdir()
    for a, b in [(inbox, inbox), (nested, inbox), (inbox, nested), (output, inbox / "gone")]:
        with pytest.raises(ValueError, match="non-overlapping"):
            watcher.watch(a, b, {}, cycles=1)
    monkeypatch.setattr(watcher, "_protected_staging", lambda *_: False)
    with pytest.raises(ValueError):
        watcher.watch(inbox, output, {}, cycles=1)
    monkeypatch.setattr(watcher, "_parents", lambda *_: pytest.fail("Remote path probed"))
    with pytest.raises(ValueError):
        watcher.watch(r"\\example.invalid\private\files", output, {}, cycles=1)


def test_initial_delay_is_pinned_and_counts_toward_first_cycle_only(folders, fake):
    inbox, output = folders

    def deliver():
        with pytest.raises(OSError):
            output.rename(output.with_name("moved"))
        (inbox / "late.pdf").write_bytes(b"arrived")
        fake.clock.tick = None

    fake.clock.tick = deliver
    counts = watcher.watch(inbox, output, {}, delay=0.25, interval=0.1, settle=0.1, cycles=2)
    assert counts == {"completed": 1}
    assert fake.calls[0][-1] == pytest.approx(0.35)
    assert fake.clock.now == pytest.approx(0.45)


def test_cancel_during_initial_delay(folders, fake, monkeypatch):
    cancel = Event()
    fake.clock.tick = cancel.set
    monkeypatch.setattr(watcher, "_names", lambda *_: pytest.fail("Read before initial delay"))
    assert watcher.watch(*folders, {}, delay=3600, cancel=cancel) == {}
    assert fake.clock.now == pytest.approx(0.1) and not fake.calls


def test_reject_junction_and_never_descend_into_redirects(folders, fake):
    import _winapi

    inbox, output = folders
    original = output / "private.pdf"
    original.write_bytes(b"redirected")
    redirected = inbox / "other.pdf"
    _winapi.CreateJunction(str(output), str(redirected))
    try:
        assert watcher.watch(inbox, output, {}, cycles=1) == {}
        with pytest.raises(ValueError):
            watcher.watch(redirected, output, {}, cycles=1)
        assert not fake.calls
    finally:
        redirected.rmdir()


def test_bound_files_before_any_dispatch(folders, fake, monkeypatch):
    monkeypatch.setattr(watcher, "MAX_FILES", 1)
    for name in ("a.pdf", "b.pdf"):
        (folders[0] / name).write_bytes(b"ready")
    with pytest.raises(ValueError, match="Too many"):
        watcher.watch(*folders, {}, cycles=1)
    assert not fake.calls


@pytest.mark.parametrize(
    "options",
    [
        dict(interval=-1),
        dict(delay=-1),
        dict(delay=True),
        dict(interval=0),
        dict(settle=float("nan")),
        dict(interval=float("inf")),
        dict(cycles=0),
        dict(cycles=False),
        dict(cycles=1.5),
        dict(settle=True),
    ],
)
def test_invalid_schedule(folders, fake, options):
    with pytest.raises(ValueError):
        watcher.watch(*folders, {}, **options)
    assert not fake.calls
