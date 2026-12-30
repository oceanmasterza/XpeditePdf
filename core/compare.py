"""Compare the current revision with an explicitly selected on-disk PDF.

A request borrows the active session. The second PDF is opened with no
recovery, password prompt or retained handle, even if it is the same file.
"""

from contextlib import ExitStack, contextmanager
from pathlib import Path
from time import monotonic

import pymupdf as pdf

from .compare_pixels import assess
from .engine import allows_copy, guard, open_pdf, restrictions
from .storage import lock_source
from .workspace_stamp import stamp as file_stamp
from .workspace_store import WorkspaceError, hold_local

_STALE = "A PDF changed. Compare the files again."
_UNAVAILABLE = "Choose a readable PDF on a fixed local drive."
_DENIED = "Comparison requires two unrestricted PDFs without forms or signatures."
_UNASSESSABLE = (
    ValueError,
    pdf.mupdf.FzErrorArgument,
    pdf.mupdf.FzErrorFormat,
    pdf.mupdf.FzErrorLimit,
    pdf.mupdf.FzErrorSyntax,
    pdf.mupdf.FzErrorUnsupported,
)


def _working(session, doc, revision, cancel):
    guard(cancel)
    if type(revision) is not int or revision != session.revision or doc is not session.doc:
        raise ValueError(_STALE)
    session.unchanged()
    if session.reason or not allows_copy(session) or doc.is_repaired:
        raise ValueError(_DENIED)


@contextmanager
def _pair(session, revision, path, cancel, expected=None):
    working = session.doc
    _working(session, working, revision, cancel)
    if isinstance(path, dict):
        from .versions import comparison_copy

        with ExitStack() as stack:
            stack.callback(pdf.TOOLS.store_shrink, 100)
            selected, current, verify_version = stack.enter_context(
                comparison_copy(session, path, cancel, expected)
            )
            if restrictions(selected) or not selected.permissions & pdf.PDF_PERM_COPY:
                raise ValueError(_DENIED)

            def verify_snapshot():
                _working(session, working, revision, cancel)
                verify_version()
                if selected.is_repaired:
                    raise ValueError(_STALE)

            verify_snapshot()
            yield working, selected, current, verify_snapshot
        return
    if not isinstance(path, (str, Path)) or not path:
        raise ValueError(_UNAVAILABLE)
    with ExitStack() as stack:
        stack.callback(pdf.TOOLS.store_shrink, 100)
        try:
            source = stack.enter_context(hold_local(str(Path(path))))
            handle = stack.enter_context(lock_source(source))
            current = list(file_stamp(handle, source))
            if expected is not None and expected != current:
                raise ValueError(_STALE)
            guard(cancel)
            selected = stack.enter_context(open_pdf(source))
        except InterruptedError:
            raise
        except (WorkspaceError, OSError, pdf.FileDataError, pdf.EmptyFileError):
            raise ValueError(_UNAVAILABLE) from None
        if restrictions(selected) or not selected.permissions & pdf.PDF_PERM_COPY:
            raise ValueError(_DENIED)

        def verify():
            _working(session, working, revision, cancel)
            if selected.is_repaired or list(file_stamp(handle, source)) != current:
                raise ValueError(_STALE)

        verify()
        yield working, selected, current, verify


def _valid_stamp(stamp):
    return type(stamp) is list and len(stamp) == 5 and all(type(n) is int for n in stamp)


def scan(session, cancel, progress, *, revision, path, align=False, pin=None, stamp=None):
    """Each status consumes both pages except W (working only) and S (disk only)."""
    if (pin is not None or stamp is not None) and (align is not True or not _valid_stamp(stamp)):
        raise ValueError(_STALE)
    with _pair(session, revision, path, cancel, stamp) as (left, right, current, verify):
        codes = _codes(session, left, right, revision, cancel, progress, align, pin)
        verify()
        return dict(
            revision=revision,
            stamp=current,
            working=len(left),
            selected=len(right),
            codes=codes,
            **({"align": True} if align else {}),
        )


def _codes(session, left, right, revision, cancel, progress, align=False, pin=None):
    # Alignment validates manual choices against page counts before rendering.
    if type(align) is not bool or (pin is not None and not align):
        raise ValueError(_STALE)
    if align:
        return _aligned(session, left, right, revision, cancel, progress, pin)
    a, b = len(left), len(right)
    shared, total = min(a, b), max(a, b)
    # Budget four MiB of page statuses. Keep the complete result or fail.
    if total > 4 << 20:
        raise ValueError("The page comparison exceeds the report memory budget.")
    if progress:
        progress(0, total)
        _working(session, left, revision, cancel)
    deadline = monotonic() + 1 / 30
    codes = bytearray()
    for i in range(shared):
        guard(cancel)
        try:
            code = assess(left[i], right[i], cancel)
        except _UNASSESSABLE:
            code = "X"
        codes.append(ord(code))
        done = i + 1
        if not done % 16:
            pdf.TOOLS.store_shrink(100)
        if progress and done < total and monotonic() >= deadline:
            progress(done, total)
            _working(session, left, revision, cancel)
            deadline = monotonic() + 1 / 30
    # Unmatched tails do not require rendering. They cannot be equal.
    codes.extend((b"W" if a > b else b"S") * (total - shared))
    guard(cancel)
    if progress:
        progress(total, total)
    return codes.decode("ascii")


def _aligned(session, left, right, revision, cancel, progress, pin=None):
    from .compare_align import _manual_pairs, pairs

    # Count pages twice, once to find anchors and again for the actual check.
    pages = len(left) + len(right)
    deadline = 0

    def update(done, _total):
        nonlocal deadline
        if progress and (done in (0, pages * 2) or monotonic() >= deadline):
            progress(done, pages * 2)
            _working(session, left, revision, cancel)
            deadline = monotonic() + 1 / 30

    codes = bytearray()
    a = b = 0
    anchors = set()
    options = {} if pin is None else dict(pin=pin)
    pending = set(_manual_pairs(pin, len(left), len(right)))
    for i, j in pairs(left, right, cancel, update, anchors_out=anchors, **options):
        guard(cancel)
        if (i is None and j is None) or i not in (None, a) or j not in (None, b):
            raise ValueError(_STALE)
        if i is None or j is None:
            code = "S" if i is None else "W"
        else:
            pending.discard((i, j))
            try:
                code = assess(left[i], right[j], cancel)
                # A positional match between identical templates cannot
                # establish sheet identity. Keep it visible under Only findings.
                if code == "=" and (i, j) not in anchors:
                    code = "R"
            except _UNASSESSABLE:
                code = "X"
        codes.append(ord(code))
        a += i is not None
        b += j is not None
        if not len(codes) % 16:
            pdf.TOOLS.store_shrink(100)
        update(pages + a + b, pages * 2)
    if pending or (a, b) != (len(left), len(right)):
        raise ValueError(_STALE)
    return codes.decode("ascii")


def _indices(index, code, pair, a, b):
    if pair is None:
        if index >= max(a, b):
            raise ValueError(_STALE)
        return index if index < a else None, index if index < b else None
    if type(pair) is not list or len(pair) != 2 or index >= a + b:
        raise ValueError(_STALE)
    for n, limit, missing in ((pair[0], a, "S"), (pair[1], b, "W")):
        if code == missing:
            if n is not None:
                raise ValueError(_STALE)
        elif type(n) is not int or not 0 <= n < limit or n > index:
            raise ValueError(_STALE)
    # Each preceding row consumed at least one page.
    if index > sum(limit if n is None else n for n, limit in zip(pair, (a, b))):
        raise ValueError(_STALE)
    return pair


def preview(session, cancel, *, revision, path, stamp, index, code, pair=None):
    """Revalidate the selected pair before returning one side-by-side RGB frame."""
    if (
        type(index) is not int
        or index < 0
        or code not in ("D", "G", "W", "S", "=", "R")
        or (code == "R" and pair is None)
        or not _valid_stamp(stamp)
    ):
        raise ValueError(_STALE)
    with _pair(session, revision, path, cancel, stamp) as (left, right, _, verify):
        i, j = _indices(index, code, pair, len(left), len(right))
        identity = dict(revision=revision, index=index, code=code)
        if pair is not None:
            identity["pair"] = pair
        try:
            actual, data, raster = assess(
                left[i] if i is not None else None,
                right[j] if j is not None else None,
                cancel,
                preview=True,
            )
        except _UNASSESSABLE:
            # An extra sheet is a fact about page counts, even if we
            # cannot safely draw its contents (for example, spot ink).
            verify()
            if not ((code == "W" and j is None) or (code == "S" and i is None)):
                raise ValueError(_STALE) from None
            return dict(identity, unavailable=True), None
        verify()
        if actual != ("=" if code == "R" else code):
            raise ValueError(_STALE)
        return dict(data, **identity), raster
