"""Nonrecursive, serial polling for stable local PDF inputs."""

import os
import time
from collections import Counter
from contextlib import ExitStack
from threading import TIMEOUT_MAX, Event

from .batch import MAX_FILES, _path
from .storage import _protected_staging
from .workspace_stamp import stamp_at
from .workspace_store import _absolute, _parents, hold_local


def _directories(stack, inbox, output_dir):
    try:
        roots = _path(inbox), _path(output_dir)
        for root in roots:
            probe = root / "watch.pdf"
            if not _absolute(str(probe)):
                raise ValueError
            _parents(stack, probe)
            if not _protected_staging(root):
                raise ValueError
        # Compare pinned directory identities, including short-name aliases.
        for first, second in (roots, roots[::-1]):
            if first.samefile(second) or any(first.samefile(parent) for parent in second.parents):
                raise ValueError
        return roots
    except (TypeError, ValueError, OSError):
        raise ValueError("Choose separate, non-overlapping local NTFS folders.") from None


def _wait(seconds, cancel, pause, progress):
    # File-based signals support is_set() but need not implement Event.wait().
    deadline = time.monotonic() + seconds
    paused = False
    while not cancel.is_set():
        if pause is not None and pause.is_set():
            if not paused and progress is not None:
                progress(dict(status="paused"))
            paused = True
            time.sleep(0.1)
            continue
        paused = False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(remaining, 0.1))
    return False


def _names(root, cancel):
    names = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if cancel.is_set():
                    return []
                if not entry.name.lower().endswith(".pdf") or entry.is_dir(follow_symlinks=False):
                    continue
                if len(names) >= MAX_FILES:
                    raise ValueError("Too many PDFs in the watched folder.")
                names.append(entry.name)
    except OSError:
        raise ValueError("Could not read the watched folder.") from None
    return sorted(names, key=lambda name: (name.casefold(), name))


def _observe(stack, path):
    # Keep the path and its read-sharing handle pinned until this stack exits.
    try:
        pinned = stack.enter_context(hold_local(path))
        if pinned.stat().st_nlink == 1:
            version = stamp_at(pinned)
            if version[2] > 0:
                return version
    except (OSError, ValueError):
        pass
    return None


def watch(
    inbox,
    output_dir,
    workflow,
    *,
    delay=0,
    interval=10,
    settle=5,
    cycles=None,
    cancel=None,
    pause=None,
    progress=None,
):
    """Count dispatched results and transient unavailable PDF observations.

    Start after delay seconds. Each cycle takes two observations of each new
    version, with one shared settling delay. Retain only the latest dispatched
    version of each present name.
    Pause and cancellation apply during idle waits as well as between inputs.
    """
    from .batch_flow import run_flow, validate_flow

    snapshot = validate_flow(workflow)
    if cycles is not None and (type(cycles) is not int or cycles < 1):
        raise ValueError("Choose a positive number of polling cycles.")
    if any(
        type(value) not in (int, float) or not 0 <= value <= TIMEOUT_MAX
        for value in (delay, interval, settle)
    ) or (interval == 0 and cycles is None):
        raise ValueError("Choose finite polling and settling delays.")
    if cancel is None:
        cancel = Event()
    counts = Counter()
    dispatched = {}

    def unavailable(code, position):
        counts["unavailable"] += 1
        if progress is not None:
            progress(dict(status="unavailable", code=code, cycle=cycle, index=position))

    with ExitStack() as holds:
        root, destination = _directories(holds, inbox, output_dir)
        cycle = 0
        while cycles is None or cycle < cycles:
            if not _wait(interval if cycle else delay, cancel, pause, progress):
                break
            cycle += 1
            names = _names(root, cancel)
            dispatched = {name: dispatched[name] for name in names if name in dispatched}
            candidates = []
            for position, name in enumerate(names, 1):
                if not _wait(0, cancel, pause, progress):
                    return dict(counts)
                with ExitStack() as stack:
                    version = _observe(stack, root / name)
                if version is None:
                    unavailable("input", position)
                elif dispatched.get(name) != version:
                    candidates.append((name, version, position))
            if candidates and not _wait(settle, cancel, pause, progress):
                break
            for name, expected, position in candidates:
                if not _wait(0, cancel, pause, progress):
                    return dict(counts)
                path = root / name
                with ExitStack() as stack:
                    version = _observe(stack, path)
                    if version != expected:
                        unavailable("changing" if version else "input", position)
                        continue
                    if cancel.is_set():
                        return dict(counts)

                    def report(event, index=position, poll=cycle):
                        progress(dict(event, cycle=poll, index=index))

                    (result,) = run_flow(
                        [path],
                        destination,
                        snapshot,
                        cancel=cancel,
                        pause=pause,
                        progress=report if progress is not None else None,
                    )
                status = result["status"]
                counts[status] += 1
                if status in ("cancelled", "pending"):
                    return dict(counts)
                # Closing an Editor recovery session does not change the PDF.
                # Check again at the next scheduled opportunity without
                # redispatching permanently malformed or restricted documents.
                if result.get("code") != "recovery":
                    dispatched[name] = version
    return dict(counts)
