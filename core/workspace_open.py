"""Restore a pristine local view in a fresh document worker only."""

from .engine import Session, guard
from .storage import lock_source
from .workspace_stamp import stamp
from .workspace_store import WorkspaceError, hold_local, validate_view


def open_view(view, cancel):
    """Acquire and recheck the original without any password or recovery prompts."""
    guard(cancel)
    validate_view(view)
    expected = tuple(view["stamp"])
    fresh = None
    try:
        with hold_local(view["path"]) as path, lock_source(path) as locked:
            if stamp(locked, path) != expected or path.resolve(strict=True) != path:
                raise WorkspaceError("The saved file changed.")
            guard(cancel)
            fresh = Session(path)
            if (
                fresh.stamp != expected[:4]
                or stamp(fresh.lock, path) != expected
                or fresh.path != path
                or fresh.authenticated
                or fresh.reason
                or len(fresh.doc) != view["count"]
                or fresh.journal.scan()
            ):
                raise WorkspaceError("This view requires a manual open.")
            fresh.unchanged()
            guard(cancel)
        return fresh
    except Exception:
        if fresh is not None:
            fresh.close()
        raise
