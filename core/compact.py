"""Export a smaller, fully checked copy of an unmodified PDF."""

from contextlib import nullcontext
from pathlib import Path
from time import monotonic

import pymupdf as pdf

from . import large_xref, snapshot, stage
from .engine import allows_copy, check_page_objects, guard, open_pdf, restrictions
from .storage import publish_pdf

# MuPDF 1.28.2 materialises each stream and may simultaneously allocate its
# compressed copy. The native compression call has no cancellation hook.
# Bound a single operation while allowing large files made of normal sheets.
_MAX_STREAM = 128 << 20


def _check_buffers(doc, file_size, cancel):
    if file_size <= _MAX_STREAM:
        return
    native = pdf._as_pdf_document(doc)
    m = pdf.mupdf
    for number in range(1, doc.xref_length()):
        if not number % 128:
            guard(cancel)
        # An object inside an object stream cannot itself be a stream.
        entry = m.ll_pdf_get_xref_entry_no_change(native.m_internal, number)
        if not entry or entry.type != "n" or not m.pdf_obj_num_is_stream(native, number):
            continue
        obj = m.pdf_load_object(native, number)
        length = m.pdf_dict_gets(obj, "Length")
        if not m.pdf_is_int(length) or m.pdf_to_int64(length) < 0:
            raise ValueError("Could not establish the size of a PDF stream.")
        if m.pdf_to_int64(length) > _MAX_STREAM:
            raise ValueError("A single PDF stream exceeds the compression memory budget.")
    guard(cancel)


class _NotSmaller(Exception):
    """Leave the publisher without creating a destination."""


def _ready(session, revision, cancel):
    guard(cancel)
    session.unchanged()
    if type(revision) is not int or revision != session.revision:
        raise ValueError("The document changed. Choose Compress PDF again.")
    if session.reason:
        raise ValueError(session.reason)
    if not allows_copy(session) or not session.doc.permissions & pdf.PDF_PERM_ASSEMBLE:
        raise ValueError("The PDF restricts copying or page assembly.")
    if session.past:
        raise ValueError("Save a copy and open that copy before compressing your changes.")


def _write(session, target, cancel, activity):
    count = 0
    last = 0.0

    def wrote(n):
        nonlocal last, count
        count += n
        now = monotonic()
        if activity and count and now - last >= 0.1:
            last = now
            activity("write", count, 0)
        guard(cancel)

    # Garbage collection may change the writer's in-memory PDF. Reopen the
    # locked original for comparison. Never write from the displayed session.
    with open_pdf(session.path) as candidate:
        reason = restrictions(candidate)
        if reason:
            raise ValueError(reason)
        version = pdf.mupdf.pdf_version(pdf._as_pdf_document(candidate))
        if not 12 <= version <= 17:
            raise ValueError("Compress PDF supports PDF versions 1.2 through 1.7.")
        check_page_objects(candidate, cancel)
        _check_buffers(candidate, session.stamp[2], cancel)
        guard(cancel)
        # Stay below the native object stream index's 32-bit offset range.
        # The classic xref writer has a separate checked large-offset path.
        packed = version >= 15 and session.stamp[2] < 1 << 31
        with target.open("x+b") if isinstance(target, Path) else nullcontext(target) as output:
            snapshot.compress(candidate, output, cancel, wrote, pack_objects=packed)
            guard(cancel)
            if not packed:
                large_xref.finalize(output, cancel)
            output.flush()
            size = output.seek(0, 2)
            if not size or (packed and size >= 1 << 32):
                raise ValueError("Could not verify the compressed file size.")
            return size


def save(session, cancel, progress, *, revision, path, activity=None):
    """Publish only if smaller and every required stream and PDF value agrees."""
    from .compact_verify import verify

    _ready(session, revision, cancel)
    path = Path(path)
    if path.suffix.casefold() != ".pdf":
        raise ValueError("Choose a new .pdf filename.")
    before = session.stamp[2]

    def unchanged():
        _ready(session, revision, cancel)
        guard(cancel)

    try:
        with publish_pdf(path, unchanged) as target:
            size = _write(session, target, cancel, activity)
            unchanged()
            if size >= before:
                raise _NotSmaller
            with (
                open_pdf(session.path) as source,
                open_pdf(target) if isinstance(target, Path) else stage.reopen(target) as result,
            ):
                verify(source, result, cancel, progress)
                if source.is_repaired or result.is_repaired or restrictions(result):
                    raise ValueError("The compressed PDF did not pass verification.")
            unchanged()
    except _NotSmaller:
        unchanged()
        return dict(original=before, written=0)
    return dict(original=before, written=size)
