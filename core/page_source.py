"""Optional second cursor for the initial read-only phase of a compact PDF.

The locked Session remains the only editing and publishing authority.
A single serial worker borrows the cursor for display, navigation and comment
inspection. It must close the cursor before editing, exporting or saving.
"""

import os
from collections import namedtuple
from contextlib import ExitStack
from stat import (
    FILE_ATTRIBUTE_OFFLINE,
    FILE_ATTRIBUTE_REPARSE_POINT,
    FILE_ATTRIBUTE_SPARSE_FILE,
)

from . import stage, storage
from .engine import _Document, open_pdf, pdf, restrictions

_MAX_BYTES = 24 << 20
# FILE_ATTRIBUTE_RECALL_ON_OPEN / RECALL_ON_DATA_ACCESS
_EXCLUDE = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_SPARSE_FILE
_EXCLUDE |= 0x00040000 | 0x00400000


class SourceError(RuntimeError):
    """No pixels or index results may be sent after a native cursor fault."""


def _signature(doc):
    return len(doc), doc.pdf_catalog(), doc.xref_length(), doc.permissions, restrictions(doc)


# Synchronous readers need the active document and its session checks.
# Keep edit, save and journal methods out of this temporary context.
_Inspection = namedtuple("_Inspection", "doc revision reason authenticated past unchanged")


class PageSource:
    def __init__(self, session, stack, stream, document):
        self._owner = session
        self._stack = stack
        self._stream = stream
        self.document = document
        self._identity = _signature(document)
        self._suspended = False

    def activate(self):
        """Release the redundant xref but retain the Session's original Windows lock."""
        try:
            self.check()
            self._owner.doc.close()
            self._suspended = True
        except (OSError, RuntimeError, ValueError, pdf.mupdf.FzErrorBase) as exc:
            raise SourceError("Cannot start the buffered reader.") from exc

    def inspect(self):
        owner = self._owner
        if not self._suspended or owner.revision or owner.past or owner.authenticated:
            raise SourceError("Cannot inspect an inactive document.")
        return _Inspection(
            self.document, owner.revision, owner.reason, owner.authenticated, (), owner.unchanged
        )

    def check(self, *, progress=False):
        try:
            stage.check_source(self._stream)
            if progress:
                return
            self._owner.unchanged()
            if self.document.is_repaired:
                raise ValueError("Source required repair.")
        except (ValueError, RuntimeError, OSError) as exc:
            raise SourceError("The PDF could not be read reliably. Close and reopen it.") from exc

    def _check_before_edit(self, cancel):
        """Inspect the same locked original while search still has its page tree hot."""
        from .engine import check_page_objects

        owner = self._owner
        if (
            owner._index is None
            or owner.pages_checked
            or owner.reason
            or owner.authenticated
            or owner.revision
            or owner.past
            or owner.future
            or cancel.is_set()
        ):
            return False
        self.check()
        try:
            if self.document.is_dirty:
                return False
            check_page_objects(self.document, cancel)
            return not (cancel.is_set() or self.document.is_dirty)
        except (InterruptedError, ValueError, pdf.mupdf.FzErrorBase):
            # Let the ordinary edit path report cancellation or invalid pages.
            # A stream fault, even during cancellation, is always terminal.
            return False
        finally:
            self.check()

    def close(self, *, restore=True, edit_cancel=None):
        # Invalidate the one borrowed native display list before the document.
        # PageIndex holds no native objects and is revision-specific.
        self._owner._display = None
        try:
            checked = False
            try:
                if self._suspended and restore and edit_cancel is not None:
                    checked = self._check_before_edit(edit_cancel)
            finally:
                self._stack.close()
            if self._suspended and restore:
                owner = self._owner
                owner.unchanged()
                fresh = open_pdf(owner.path)
                try:
                    if _signature(fresh) != self._identity:
                        raise SourceError("The reopened document differs from its original.")
                    owner.unchanged()
                except BaseException:
                    fresh.close()
                    raise
                owner.doc = fresh
                if checked and not edit_cancel.is_set():
                    owner.pages_checked = True
            self._suspended = False
        except (RuntimeError, OSError, ValueError, MemoryError, pdf.mupdf.FzErrorBase) as exc:
            raise SourceError("The PDF reader reported an error. Close and reopen it.") from exc


def open_source(session):
    """Try once before rendering. Leave the original session untouched on fallback."""
    current = session.doc
    size = session.stamp[2]
    if (
        os.name != "nt"
        or session.path.suffix.lower() != ".pdf"
        or session.reason
        or session.revision
        or session.past
        or session.future
        or session._display is not None
        or session._index is not None
        or not current.permissions & pdf.PDF_PERM_COPY
        or not 10_000 <= len(current) <= 120_000
        # A small compressed file may still declare millions of objects.
        or current.xref_length() > 250_000
        or not 0 < size <= min(_MAX_BYTES, 2048 * len(current))
    ):
        return None
    try:
        info = os.fstat(session.lock.fileno())
        if (
            info.st_file_attributes & _EXCLUDE
            or (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != session.stamp
            or not storage._protected_staging(session.path.parent)
        ):
            return None
        with ExitStack() as stack:
            stream = stack.enter_context(stage._cursor(session.lock, source=True))
            candidate = stack.enter_context(_Document())
            candidate.this = pdf.mupdf.fz_open_document_with_stream("pdf", stream)
            if not candidate.is_pdf or candidate.needs_pass or candidate.is_repaired:
                return None
            candidate.init_doc()
            source = PageSource(session, stack, stream, candidate)
            if source._identity != _signature(current):
                return None
            stage.check_source(stream)
            session.unchanged()
            source._stack = stack.pop_all()
            return source
    except (OSError, RuntimeError, ValueError, TypeError, MemoryError, pdf.mupdf.FzErrorBase):
        # No results have been produced, and the normal session is still valid.
        session.unchanged()
        return None
