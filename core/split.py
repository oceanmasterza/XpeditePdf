"""Copy pages without changing a live session and publish a checked batch on Windows."""

import os
import traceback
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace

import pymupdf as pdf

from .engine import guard, open_pdf
from .large_xref import finalize, finalize_path
from .page_copy import check_document, check_note_links, copy_range
from .range_check import check_contents, inspection_refs
from .split_plan import SplitPlan


def _signature(page):
    # get_text() temporarily zeroes rotation in the live PDF and marks it
    # dirty. A display list reads the existing page transform without edits.
    display = page.get_displaylist(annots=False)
    text = pdf.TextPage(display.get_textpage()).extractText()
    annotations = [(kind, name) for _, kind, name in page.annot_xrefs()]
    # Missing or misdirected graphics can leave text and all page boxes
    # unchanged. Check a bounded RGBA render including markup appearances.
    if annotations:
        display = page.get_displaylist(annots=True)
    scale = min(1.0, 160 / max(page.rect.width, page.rect.height, 1))
    image = display.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=True)
    return (
        page.rotation,
        page.rect,
        page.mediabox,
        page.cropbox,
        page.trimbox,
        page.bleedbox,
        page.artbox,
        text,
        annotations,
        image.width,
        image.height,
        sha256(image.samples_mv).digest(),
    )


def _reopen(path):
    try:
        return open_pdf(path)
    except pdf.FileDataError:
        # MuPDF's exception traceback keeps the malformed PDF open. Release
        # it before rollback, because Windows cannot unlink an open file.
        pass
    raise ValueError("A staged PDF could not be reopened for verification.")


def _part(doc, path, first, last, cancel, tick):
    with pdf.open() as output:
        copy_range(doc, output, first, last, cancel, tick)
        guard(cancel)
        # Wrapping avoids Document.save reopening a file object's .name by path.
        with path.open("xb") as stream:
            sink = SimpleNamespace(
                write=stream.write, seek=stream.seek, tell=stream.tell, truncate=stream.truncate
            )
            output.save(sink, garbage=1, raise_on_repair=True)
            stream.flush()
            os.fsync(stream.fileno())
    guard(cancel)
    finalize_path(path, cancel)
    with _reopen(path) as probe:
        try:
            _verify(doc, probe, first, last, cancel)
        except BaseException as error:
            # A native PDF alias retained by an unwound frame keeps an ordinary
            # Windows file open. Release it before rolling back a split folder.
            traceback.clear_frames(error.__traceback__)
            raise
    tick(last)


def _check_tree(probe, cancel):
    """Reject detached /Page and /Pages objects in a freshly generated part.

    A metadata, annotation or resource reference can pull in a second tree.
    Looking only at the visible sheets would miss complete excluded pages.
    This does not inspect or sanitise shared resources or arbitrary metadata.
    """
    m = pdf.mupdf
    native = pdf._as_pdf_document(probe)
    catalog = m.pdf_dict_gets(m.pdf_trailer(native), "Root")
    root = m.pdf_to_num(m.pdf_dict_gets(catalog, "Pages"))
    leaves, branches = set(), set()
    failure = "The exported page tree contains unexpected page references. No files were saved."
    for index in range(len(probe)):
        if not index % 128:
            guard(cancel)
        node = m.pdf_lookup_page_obj(native, index)
        ref = m.pdf_to_num(node)
        if ref <= 0 or ref in leaves:
            raise ValueError(failure)
        leaves.add(ref)
        trail = set()
        while ref not in branches:
            node = m.pdf_dict_gets(node, "Parent")
            ref = m.pdf_to_num(node)
            if ref <= 0 or ref in trail or len(trail) >= 128:
                raise ValueError(failure)
            trail.add(ref)
            if ref == root:
                break
        branches.update(trail)
    if root not in branches or leaves & branches:
        raise ValueError(failure)
    for ref in range(1, probe.xref_length()):
        if not ref % 128:
            guard(cancel)
        obj = m.pdf_load_object(native, ref)
        kind = m.pdf_to_name(m.pdf_dict_gets(obj, "Type"))
        if (kind == "Page") != (ref in leaves) or (kind == "Pages") != (ref in branches):
            raise ValueError(failure)


def _verify(doc, probe, first, last, cancel, *, release=None, activity=None):
    if probe.is_repaired or len(probe) != last - first:
        raise ValueError("A split PDF failed its page count or structural check.")
    if activity:
        activity.checking(0)
    _check_tree(probe, cancel)
    try:
        for index in range(first, last):
            guard(cancel)
            expected = _signature(doc[index])
            expired = release and release(doc, index, cancel)
            guard(cancel)
            if expected != _signature(probe[index - first]):
                raise ValueError(f"Page {index + 1} changed during export.")
            if release:
                expired = release(probe, index - first, cancel) or expired
            # Rendered tiles keep images alive beyond PDF object eviction.
            # Flush both sides together. Also periodically flush shared or
            # unrecognised resources, including those on the graft path.
            count = index - first + 1
            if index + 1 < last and (expired or not count % 16):
                pdf.TOOLS.store_shrink(100)
            if activity:
                activity.checking(count)
    finally:
        pdf.TOOLS.store_shrink(100)
    if probe.is_repaired or doc.is_repaired:
        raise ValueError("A page needed repair during verification.")


class _Activity:
    """Report byte and verification work independently of the page-copy count."""

    def __init__(self, send, pages):
        self.send = send
        self.pages = pages
        self.bytes = 0
        self.reported = 0
        self.last = None

    def written(self, amount):
        self.bytes += amount
        now = monotonic()
        if self.last is None or now - self.last >= 0.1:
            self.finish_writing()
            self.last = now

    def finish_writing(self):
        if self.reported != self.bytes:
            self.send("write", self.bytes, 0)
            self.reported = self.bytes

    def checking(self, count):
        now = monotonic()
        if count in (0, self.pages) or self.last is None or now - self.last >= 0.1:
            self.send("check", count, self.pages)
            self.last = now


def _held_part(session, stream, first, last, cancel, tick, activity):
    from . import retained, snapshot, stage

    stage.require_adapter()
    doc = session.doc
    release = None
    on_write = activity.written if activity else None
    if retained.use_selection(session, first, last, cancel):
        with retained.selected(session, first, last, cancel, tick) as output:
            snapshot.write(output, stream, cancel, on_write=on_write)
        release = retained.image_window(doc, last)
    else:
        with pdf.open() as output:
            copy_range(doc, output, first, last, cancel, tick)
            guard(cancel)
            snapshot.write(output, stream, cancel, on_write=on_write)
    guard(cancel)
    if activity:
        activity.finish_writing()
        guard(cancel)
    stream.flush()
    finalize(stream, cancel)
    with stage.reopen(stream) as probe:
        _verify(doc, probe, first, last, cancel, release=release, activity=activity)
    tick(last)


def _progress(first, last, progress):
    """Report copied pages without flooding IPC for very small pages."""
    progress(0, last - first)
    previous = monotonic()

    def tick(done):
        nonlocal previous
        now = monotonic()
        if done == last or last - first <= 100 or now - previous >= 0.08:
            progress(done - first, last - first)
            previous = now

    return tick


def write_range(session, path, first, last, cancel, progress, *, activity=None):
    """Write [first, last) into a new staging path or borrowed NTFS stream."""
    guard(cancel)
    check_document(session)
    if not 0 <= first < last <= len(session.doc):
        raise ValueError("Invalid page range.")
    session._check_source_pages(cancel)
    # Apply before both the graft writer and the retained-image selector.
    # Batch splitting checks every page and already rejects all linked parts.
    check_note_links(session.doc, first, last, cancel)
    refs = inspection_refs(session.doc, last - first < len(session.doc), cancel)
    check_contents(session.doc, first, last, cancel, refs)
    tick = _progress(first, last, progress)
    if isinstance(path, (str, os.PathLike)):
        _part(session.doc, Path(path), first, last, cancel, tick)
    else:
        report = _Activity(activity, last - first) if activity else None
        _held_part(session, path, first, last, cancel, tick, report)
    guard(cancel)
    session.unchanged()


def split(session, path, chunk_size, cancel, progress, *, ends=None) -> dict:
    """Split the current document into a new Windows directory, all parts or none."""
    guard(cancel)
    if os.name != "nt":
        raise OSError("Safe directory publication currently requires Windows.")
    count = len(session.doc)
    plan = SplitPlan(count, chunk_size, ends)
    final = Path(path).absolute()
    if not final.name or os.path.isreserved(final.name):
        raise ValueError("Choose a valid new folder name.")
    final = final.parent.resolve(strict=True) / final.name
    if os.path.lexists(final):
        raise FileExistsError("Choose a new folder. Existing files and folders are never replaced.")
    check_document(session)
    tick = _progress(0, count, progress)
    session._check_source_pages(cancel)
    refs = inspection_refs(session.doc, plan.files > 1, cancel)
    files = 0
    # The extra private parent remains owned by TemporaryDirectory even after
    # publication. Cleanup cannot reach the user-selected final directory.
    with TemporaryDirectory(dir=final.parent, prefix=".pdf-work-") as work:
        batch = Path(work) / "parts"
        batch.mkdir(mode=0o700)
        for index in range(plan.files):
            guard(cancel)
            first, last, name = plan.part(index)
            check_contents(session.doc, first, last, cancel, refs)
            _part(session.doc, batch / name, first, last, cancel, tick)
            files += 1
        guard(cancel)
        session.unchanged()
        # Windows os.rename never replaces an existing destination, even if a
        # second writer created an empty directory after the initial check.
        os.rename(batch, final)
    return {"files": files, "pages": count, "path": str(final)}
