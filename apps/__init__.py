"""Reader and Editor share the same view and session controller."""

_UNSET = object()
_pending = _UNSET


def _take_worker():
    global _pending
    worker, _pending = _pending, _UNSET
    return worker


def _release_unclaimed():
    worker = _take_worker()
    if worker is not _UNSET and worker is not None:
        # No command was sent. Closing the pipe suffices to release the child.
        worker.close(notify=False)


def _prime_worker():
    global _pending
    if _pending is not _UNSET:
        return
    import atexit

    # None means the early attempt failed. Leave retry to Bridge.start().
    _pending = _start_worker()
    if _pending is not None:
        try:
            # Only leave a pre-GUI child waiting with private kill-on-close
            # containment. Where nested jobs are denied, start on demand.
            if _pending.job.restriction is not None:
                _release_unclaimed()
                _pending = None
                return
            atexit.register(_release_unclaimed)
        except BaseException:
            _release_unclaimed()
            raise


def _start_worker():
    import sys

    worker = None
    if len(sys.argv) > 1 and sys.argv[1] and not sys.argv[1].startswith("-"):
        from core.worker import DocumentWorker

        try:
            # The child waits for the ordinary JSON open request. It must not
            # open files or acquire locks before the window owns this session.
            worker = DocumentWorker()
        except (OSError, RuntimeError):
            # Let Bridge retry once on demand and surface any startup error.
            pass
    return worker


def launch(editor):
    """Overlap imports on a file launch, leaving an empty Reader worker-free."""

    worker = _take_worker()
    if worker is _UNSET:
        worker = _start_worker()
    try:
        if worker is not None and not worker.proc.is_alive():
            worker.close(notify=False)
            worker = None
        from .window import launch as show

        show(editor, worker=worker)
    finally:
        # Also applies when Qt import or window construction fails.
        if worker is not None:
            worker.close()
