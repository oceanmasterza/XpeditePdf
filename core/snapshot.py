"""Checked Save Copy serialization for the project's pinned PyMuPDF.

Use PyMuPDF's path writer on the fallback volumes. Windows delete-on-close
requires writing to the open handle. A path save replaces that handle, and
Document.save inspects .name on file-like arguments. Keep the MuPDF stream
adapter private and verify it against the path writer on every upgrade.
"""

from pathlib import Path

import pymupdf as pdf


class _Output(pdf.JM_new_output_fileptr_Output):
    def write(self, ctx, data_raw, data_length):
        # A large image can arrive as one callback regardless of buffer size.
        # The borrowed bytes expire on return. Only synchronous file writes.
        with pdf.mupdf.python_memoryview_from_memory(data_raw, data_length, False) as view:
            return self.bio.write(view)


class _Sink:
    """Surface write failures and cancellation across MuPDF's callback boundary."""

    def __init__(self, target, cancel, on_write=None):
        self._target = target
        self._on_write = on_write
        self._cancel = cancel
        self.failure = None

    def write(self, data):
        if self._cancel.is_set():
            self.failure = InterruptedError("Save cancelled.")
        if self.failure is None:
            try:
                if self._target.write(data) != len(data):
                    raise OSError("Incomplete file write.")
                if self._on_write:
                    self._on_write(len(data))
            except Exception as exc:
                # A progress callback can fail too. Re-raise the original
                # error on the Python side of the native write boundary.
                self.failure = exc.with_traceback(None)
        if self.failure is not None:
            raise OSError("Output stream stopped.") from None
        return len(data)

    def tell(self):
        try:
            return self._target.tell()
        except (OSError, ValueError) as exc:
            self.failure = exc.with_traceback(None)
            raise OSError("PDF position unavailable.") from None

    def seek(self, offset, whence):
        try:
            return self._target.seek(offset, whence)
        except (OSError, ValueError) as exc:
            self.failure = exc.with_traceback(None)
            raise OSError("PDF seek failed.") from None

    def truncate(self):
        try:
            return self._target.truncate()
        except (OSError, ValueError) as exc:
            self.failure = exc.with_traceback(None)
            raise OSError("PDF truncate failed.") from None

    def check(self):
        if self.failure is not None:
            try:
                raise self.failure from None
            finally:
                self.failure = None


def _buffered_write(native, sink, options):
    m = pdf.mupdf
    # The binding's file-pointer output crosses into Python for each token.
    # MuPDF buffers those writes in C. The outer output borrows callback state
    # only. Neither close nor drop is delegated. Tear it down before the owner.
    owner = _Output(sink)
    raw = owner.m_internal
    try:
        output = m.FzOutput(128 * 1024, raw.state, raw.write, None, None)
        try:
            output.m_internal.tell = raw.tell
            output.m_internal.seek = raw.seek
            output.m_internal.truncate = raw.truncate
            m.pdf_write_document(native, output, options)
            output.fz_close_output()
        finally:
            del output
    finally:
        owner.fz_close_output()


def write(document, target, cancel, *, on_write=None):
    """Write the unencrypted, editable working PDF without publishing it."""
    if document.is_closed or document.is_encrypted or not document.is_pdf or not len(document):
        raise ValueError("Cannot save an empty, closed or locked PDF.")
    if document.is_repaired:
        raise ValueError("Cannot save a repaired document.")
    if isinstance(target, Path):
        document.save(str(target), garbage=1, raise_on_repair=True)
        return
    native = pdf._as_pdf_document(document)
    options = pdf.mupdf.PdfWriteOptions()
    # Discard unreachable objects without renumbering. With the pinned
    # selector, two leaves can share an inherited direct dictionary and
    # compaction can rewrite its image references twice, losing both.
    options.do_garbage = 1
    options.do_preserve_metadata = 1
    options.permissions = 4095
    options.do_encrypt = pdf.PDF_ENCRYPT_NONE
    # Mirror the identity, embedded file and appearance preparation used by
    # Document.save for a full non-incremental save in PyMuPDF 1.28.2.
    native.m_internal.resynth_required = 0
    pdf.JM_embedded_clean(native)
    pdf.JM_ensure_identity(native)
    _write_checked(document, target, cancel, on_write, native, options)


def compress(document, target, cancel, on_write, *, pack_objects):
    """Write one disposable document with reference-preserving, lossless compression."""
    if document.is_repaired or document.is_encrypted or not document.is_pdf or not len(document):
        raise ValueError("Cannot compress an empty, protected or repaired PDF.")
    native = pdf._as_pdf_document(document)
    options = pdf.mupdf.PdfWriteOptions()
    options.do_garbage = 1
    options.do_preserve_metadata = 1
    options.dont_regenerate_id = 1
    options.do_encrypt = pdf.PDF_ENCRYPT_NONE
    options.permissions = 4095
    options.do_compress = 1
    options.do_use_objstms = int(pack_objects)
    native.m_internal.resynth_required = 0
    _write_checked(document, target, cancel, on_write, native, options)


def _write_checked(document, target, cancel, on_write, native, options):
    sink = _Sink(target, cancel, on_write)
    try:
        _buffered_write(native, sink, options)
    except Exception as error:
        if sink.failure is not None:
            error.__traceback__ = None
            sink.check()
        raise
    sink.check()
    if document.is_repaired:
        raise ValueError("Writing the PDF required repair.")
