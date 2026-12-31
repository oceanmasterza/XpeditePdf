"""Single-owner, file-backed document. All page indices are zero-based.

UI coordinates are points in the rotated visible page. Persist edit operands in
unrotated PDF page space. No live PDF objects cross the worker boundary.
"""

from contextlib import contextmanager
from math import isfinite, sqrt
from pathlib import Path
from time import monotonic

import pymupdf as pdf

from .page_objects import page_text, page_textpage, view_rotation
from .reading_order import selection_words
from .recovery import Journal, RecoveryError
from .storage import identity, lock_source, publish_pdf


def guard(cancel):
    if cancel.is_set():
        raise InterruptedError("Cancelled")


def allows_copy(session):
    """Prompted originals stay view-only even when the file grants owner access."""
    return bool(session.doc.permissions & pdf.PDF_PERM_COPY) and not session.authenticated


def check_page_objects(doc, cancel):
    """Aliased /Page dictionaries make an edit affect multiple positions."""
    from .page_objects import check_inheritance

    m = pdf.mupdf
    seen = set()
    parents = {}
    native = pdf._as_pdf_document(doc)
    for number in range(len(doc)):
        if not number % 256:
            guard(cancel)
        owner = m.ll_pdf_lookup_page_obj(native.m_internal, number)
        ref = m.ll_pdf_to_num(owner)
        if ref <= 0 or ref in seen:
            raise ValueError(
                f"Page {number + 1} has no unique page object. "
                "Editing could also change another page."
            )
        seen.add(ref)
        check_inheritance(owner, ref, parents)


class _Document(pdf.Document):
    """Defer the recursive outline walk performed by PyMuPDF 1.28.2 init_doc.

    The desktop outline reader walks bounded dictionaries explicitly. Preserve
    the upstream outline property for library operations that actually need it.
    """

    def _loadOutline(self):
        self._outline_pending = True
        return None

    @property
    def outline(self):
        if getattr(self, "_outline_pending", False):
            self._outline = super()._loadOutline()
            self._outline_pending = False
        return self._outline


def open_pdf(path):
    doc = _Document(str(path))
    try:
        if not doc.is_pdf or doc.needs_pass or not len(doc):
            raise ValueError("Choose a non-empty PDF that does not require a password.")
        return doc
    except Exception:
        doc.close()
        raise


_MAPPING_LIMIT = 1 << 31


@contextmanager
def _save_and_probe(document, target, cancel):
    """Yield count, rotation and OCR lookups plus a borrowed reader for mark checks."""

    def native(probe):
        if probe.is_repaired or probe.needs_pass or not probe.is_pdf:
            raise ValueError("The saved copy did not pass the structural check.")

        def same_text(n, expected):
            return bool(expected) and page_text(probe[n]) == expected

        return len(probe), lambda n: probe[n].rotation, same_text, probe

    from . import large_xref, snapshot

    snapshot.write(document, target, cancel)
    guard(cancel)
    if isinstance(target, Path):
        large_xref.finalize_path(target, cancel)
        with open_pdf(target) as probe:
            yield native(probe)
        return
    from mmap import ACCESS_READ, mmap

    target.flush()
    large_xref.finalize(target, cancel)
    if target.seek(0, 2) >= _MAPPING_LIMIT:
        # MuPDF 1.28.2 can fault when seeking a multi-gigabyte memory stream.
        # Use a seekable file directly. Passing a path to pypdf copies all bytes.
        from contextlib import closing

        from pypdf import PdfReader

        target.seek(0)
        with closing(PdfReader(target, strict=True)) as reader:
            if reader.is_encrypted:
                raise ValueError("Unexpected encryption in the saved PDF.")
            pages = reader.pages

            def same_words(n, expected):
                # Layout separators vary between engines. Keep token boundaries,
                # case, number formatting and sequence exact.
                words = expected.split()
                return bool(words) and pages[n].extract_text().split() == words

            yield len(pages), lambda n: pages[n].rotation % 360, same_words, pages
        return
    # Python's default path reader cannot reopen a delete-on-close file.
    # The view and mapping outlive the probe. Never copy a whole PDF to RAM.
    with (
        mmap(target.fileno(), 0, access=ACCESS_READ) as mapped,
        memoryview(mapped) as view,
        _Document(stream=view, filetype="pdf") as probe,
    ):
        yield native(probe)


REPAIR_REASON = "Repair needed. Review recovery before saving a separate copy."


def restrictions(doc):
    if doc.get_sigflags() > 0 or any(
        doc.xref_get_key(doc.pdf_catalog(), key)[0] != "null" for key in ("AcroForm", "Perms")
    ):
        return (
            "Forms or signature information present. Read only. Signatures have not been verified."
        )
    if doc.xref_get_key(-1, "Encrypt")[0] != "null":
        return "Protected PDF. Only reading is available."
    if doc.is_repaired:
        return REPAIR_REASON
    return ""


class Session:
    """Own the source, working revision and redo branch. Save never rebinds source."""

    def __init__(self, path, *, probe=False, attempt=None):
        # Only the worker's top-level original-open path can prompt. Secondary
        # documents, recovery, staged copies and replays use strict open_pdf.
        self.authenticated = attempt is not None
        if self.authenticated and not probe:
            raise ValueError("Choose the original PDF to open it for reading.")
        self.path = Path(path).resolve(strict=True)
        self.lock = lock_source(self.path)
        try:
            self.stamp = identity(self.path)
            if probe:
                from .password_open import open_original

                self.doc = open_original(self.path, self.stamp, attempt)
            else:
                self.doc = open_pdf(self.path)
            self.reason = restrictions(self.doc)
            if self.authenticated:
                self.unchanged()
                self.reason = self.reason or "Protected PDF. Only reading is available."
            self.has_forms = self.doc.xref_get_key(self.doc.pdf_catalog(), "AcroForm")[0] != "null"
            self.journal = Journal(self.path, self.stamp)
        except Exception:
            try:
                if hasattr(self, "doc"):
                    self.doc.close()
            finally:
                self.lock.close()
            raise
        finally:
            del attempt
        self._media = None
        self.past = []
        self.pages_checked = False
        self.on_checkpoint = None
        self.future = []
        self.saved = ()
        self.revision = 0
        self._index = None
        self._display = None
        self._regions = None
        self._layer_revision = -1
        self._reviewable = set()
        self._shared_layers = set()

    def _history_store(self):
        if self._media is None:
            from .history_media import Store

            self._media = Store()
        return self._media

    def close(self):
        if self._media is not None:
            self._media.close()
            self._media = None
        self.journal.close()
        self._regions = None
        self._index = None
        self._display = None
        if not self.doc.is_closed:
            self.doc.close()
        self.lock.close()
        pdf.TOOLS.store_shrink(100)

    def unchanged(self):
        if identity(self.path) != self.stamp:
            raise RuntimeError("The source changed outside this window. Reopen before continuing.")

    def release_render_cache(self):
        """Each desktop document has a dedicated MuPDF process and store."""
        self._display = None
        pdf.TOOLS.store_shrink(100)

    def state(self):
        return dict(
            count=len(self.doc),
            revision=self.revision,
            reason=self.reason,
            has_forms=self.has_forms,
            can_repair=self.reason == REPAIR_REASON and allows_copy(self),
            can_copy=allows_copy(self),
            can_print=bool(self.doc.permissions & pdf.PDF_PERM_PRINT) and not self.reason,
            numbered=any(op["kind"] == "number_pages" for op in self.past),
            undo=bool(self.past),
            redo=bool(self.future),
            dirty=tuple(self.past) != self.saved,
        )

    def _display_list(self, page):
        key = (self.revision, page.number)
        if self._display is None or self._display[0] != key:
            self._display = None
            self._display = key, page.get_displaylist(annots=True)
        return self._display[1]

    def render(
        self,
        index,
        zoom,
        thumbnail=False,
        printing=False,
        *,
        native=False,
        night=False,
        preview=False,
        fit_points=None,
        print_through=None,
        _cancel=None,
        _progress=None,
        _source=None,
    ):
        if printing and _source is not None:
            raise ValueError("Printing requires the working document.")
        page = (self.doc if _source is None else _source.document)[index]
        box = page.rect
        if printing and not self.state()["can_print"]:
            raise ValueError("Printing unavailable for this PDF.")
        if printing:
            from .ink import preflight_print

            preflight_print(self.doc, index, print_through, _cancel, _progress)
        if max(box.width, box.height) > 2_000_000:
            raise ValueError("This page is too large for the current viewport.")
        if not box.is_valid or box.is_empty:
            raise ValueError("Invalid page dimensions")
        if printing and fit_points is not None:
            width, height = fit_points
            if not all(isfinite(n) and n > 0 for n in (width, height)):
                raise ValueError("Invalid printable area.")
            zoom *= min(width / box.width, height / box.height)
        scale = min(zoom, 8192 / max(box.width, box.height), sqrt(12_000_000 / box.get_area()))
        if preview:
            scale = min(scale, 4096 / max(box.width, box.height), sqrt(3_000_000 / box.get_area()))
            if scale == zoom:
                self._display = None
        if thumbnail:
            scale = min(136 / box.width, 180 / box.height)
        if printing:
            # Screen appearance can expose non-printing comments and suppress
            # print-only marks. Ask native MuPDF for the Print usage intent.
            m = pdf.mupdf
            raw = m.pdf_new_pixmap_from_page_with_usage(
                m.pdf_page_from_fz_page(page.this),
                m.FzMatrix(scale, 0, 0, scale, 0, 0),
                pdf.csRGB.this,
                0,
                "Print",
                m.FZ_CROP_BOX,
            )
            raster = pdf.Pixmap(raw, 0)
        elif preview and scale < zoom:
            raster = self._display_list(page).get_pixmap(
                matrix=pdf.Matrix(scale, scale), alpha=False
            )
        else:
            raster = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False)
        data = dict(
            index=index,
            zoom=zoom,
            width=raster.width,
            height=raster.height,
            size=[box.width, box.height],
            rotation=page.rotation,
        )
        if printing and preview:
            # MuPDF does not fully evaluate optional-content Print usage
            # rules. Flag the document without changing its active layers.
            trailer = m.pdf_trailer(m.pdf_specifics(self.doc.this))
            data["layers"] = not m.pdf_is_null(m.pdf_dict_getp(trailer, "Root/OCProperties"))
        if not thumbnail and not printing:
            from .ink import nonprinting_ink

            try:
                first = page.this.pdf_page_from_fz_page().pdf_first_annot()
            except (RuntimeError, ValueError, pdf.mupdf.FzErrorBase):
                first = None
            if first and allows_copy(self if _source is None else _source.inspect()):
                from .mark_review import note_bounds

                if bounds := note_bounds(first, box):
                    data["note_bounds"] = bounds
            if nonprinting_ink(page):
                data["ink_warning"] = True
            data["detail"] = bool(preview and scale < zoom)
            rotation = view_rotation(page)
            if self._layer_revision != self.revision:
                from collections import Counter

                layers = self._layers()
                counts = Counter(layer.key for layer in layers.values())
                self._shared_layers = {
                    page for page, layer in layers.items() if counts[layer.key] > 1
                }
                self._reviewable = layers.keys() - self._shared_layers
                self._layer_revision = self.revision
            data["reviewable"] = index in self._reviewable
            data["shared_layer"] = index in self._shared_layers
            from .text_layers import cuts_number, uncertain

            if night or not self.authenticated:
                textpage = page_textpage(page, flags=pdf.TEXTFLAGS_WORDS)
            if night:
                if self._regions is None:
                    from .night import RegionCache

                    self._regions = RegionCache()
                data["night_regions"] = self._regions.get(self.revision, page, textpage)
            if self.authenticated:
                data["words"] = []
            elif cuts_number(page):
                data["crop_warning"] = True
                data["words"] = []
            elif uncertain(page, textpage=textpage):
                data["layer_warning"] = True
                data["words"] = []
            else:
                data["words"] = [
                    [*list(pdf.Rect(w[:4]) * rotation), *w[4:]]
                    for w in selection_words(page, textpage=textpage)
                ]
        # Only the serial worker opts in. It retains the owning pixmap until
        # its last memoryview slice has been written to the pipe.
        return data, raster if native else raster.samples

    def tile(self, index, zoom, x, y, edge, *, native=False, _source=None):
        """Render a bounded display tile. Grid and origin are device pixels.

        Render a two-pixel overlap for anti-aliased edges. Use the native
        origin to crop when converting back from floating point PDF units.
        """
        if (
            any(type(n) is not int for n in (x, y, edge))
            or min(x, y) < 0
            or not 0 < edge <= 1024
            or not isfinite(zoom)
            or not 0 < zoom <= 64
        ):
            raise ValueError("Invalid display tile.")
        page = (self.doc if _source is None else _source.document)[index]
        box = page.rect
        if x >= box.width * zoom or y >= box.height * zoom:
            raise ValueError("Tile lies outside this page.")
        clip = pdf.Rect(
            (x - 2) / zoom, (y - 2) / zoom, (x + edge + 2) / zoom, (y + edge + 2) / zoom
        )
        raster = self._display_list(page).get_pixmap(
            matrix=pdf.Matrix(zoom, zoom), clip=clip, alpha=False
        )
        if not (0 < raster.width <= edge + 8 and 0 < raster.height <= edge + 8):
            raise ValueError("Unexpected display tile dimensions.")
        data = dict(
            index=index,
            zoom=zoom,
            x=x,
            y=y,
            edge=edge,
            left=raster.x,
            top=raster.y,
            width=raster.width,
            height=raster.height,
        )
        return data, raster if native else raster.samples

    def find(
        self,
        index,
        query,
        direction,
        cancel,
        progress,
        offset=0,
        slice_ms=None,
        all_pages=False,
        *,
        _source=None,
    ):
        """Return a wrapped hit or one bounded chunk of matching page numbers.

        All-pages mode always scans in ascending order. Resume passes the
        number of pages visited, including those ruled out by the filter.
        """
        from .search import BLOCK, MAX_MATCHING_PAGES, PageIndex, token

        guard(cancel)
        doc = self.doc if _source is None else _source.document
        count = len(doc)
        if type(offset) is not int or not 0 <= offset <= count:
            raise ValueError("Invalid search offset.")
        if all_pages:
            index, direction = 0, 1
        if direction not in (1, -1):
            raise ValueError("Choose forward or backward search.")
        key = token(query)
        if self._index is None and key:
            self._index = PageIndex(count, file_bytes=self.stamp[2])
        # ASCII punctuation alone and ambiguous Unicode have no safe filter key.
        # Keep the same extraction and image safeguards without retaining text.
        cache = self._index if key else PageIndex(count, budget=0, file_bytes=self.stamp[2])
        deadline = monotonic() + slice_ms / 1000 if slice_ms else None
        pages = []
        step = offset
        next_check = step
        boundary = 0 if direction == 1 else BLOCK - 1
        queried = False
        while step < count:
            guard(cancel)
            current = (index + step * direction) % count
            if (
                key
                and current % BLOCK == boundary
                and step + BLOCK <= count
                and cache.excludes_block(current - boundary, key)
            ):
                step += BLOCK
            elif (
                all_pages
                and step % BLOCK == 0
                and len(pages) <= MAX_MATCHING_PAGES - BLOCK
                and (cached := cache.matching_pages(step, min(count, step + BLOCK), query))
                is not None
            ):
                # Replay one block between cancellation and deadline checks.
                # Highlighted hits still require fresh native geometry.
                pages.extend(cached)
                queried = True
                step = min(count, step + BLOCK)
            else:
                if not key or not cache.excludes(current, key):
                    queried = True
                    rects = cache.lookup(doc, current, query, key, all_pages)
                    if rects:
                        guard(cancel)
                        if not all_pages:
                            rotation = view_rotation(doc[current])
                            return dict(index=current, hits=[list(r * rotation) for r in rects])
                        pages.append(current)
                step += 1
            if step > next_check:
                if _source is not None and queried:
                    _source.check(progress=True)
                    queried = False
                if deadline and monotonic() >= deadline:
                    break
                if not deadline:
                    progress(step, count)
                next_check = step + (7 if deadline else 19)
            if len(pages) >= MAX_MATCHING_PAGES:
                break
        guard(cancel)
        result = dict(pages=pages, total=count) if all_pages else {}
        if step < count:
            return dict(result, resume=step, total=count)
        return result if all_pages else dict(hits=[])

    def _apply(self, doc, op, cancel):
        if op["kind"] == "reverse":
            from .reverse import apply

            apply(doc, op, cancel)
            return
        index = op["page"]
        page = doc[index]
        kind = op["kind"]
        if (
            kind in ("move", "duplicate", "delete", "append", "insert_pdf")
            and doc.get_page_labels()
        ):
            raise ValueError("Cannot preserve custom page labels during this operation.")
        if kind == "highlight":
            quads = [pdf.Quad(pdf.Rect(rect).quad) for rect in op["rects"]]
            ann = page.add_highlight_annot(quads)
            ann.set_colors(stroke=(1, 0.83, 0.09))
            ann.update()
        elif kind == "deskew":
            from .deskew import apply

            apply(page, op, cancel)
        elif kind == "resize_page":
            from .page_resize import apply

            apply(doc, op, cancel)
        elif kind == "crop_page":
            from .page_crop import apply

            apply(doc, op, cancel)
        elif kind == "rotate":
            from .sticky import rotate

            rotate(page, op["angle"], cancel)
        elif kind == "delete":
            if doc.xref_get_key(doc.pdf_catalog(), "Outlines")[0] != "null":
                raise ValueError("Deleting pages could break existing bookmarks.")
            if len(doc) <= 1:
                raise ValueError("Keep at least one page.")
            if getattr(doc, "_import_links", None):
                from .import_links import deleting

                deleting(doc, index, cancel)
            doc.delete_page(index)
        elif kind == "duplicate":
            from .page_copy import duplicate_page

            duplicate_page(doc, index, cancel)
        elif kind == "move":
            from .page_copy import move_page

            move_page(doc, index, op["target"])
        elif kind == "insert_pdf":
            from .insertion import apply

            apply(doc, op, cancel)
        elif kind == "append":
            if identity(op["path"]) != op["stamp"]:
                raise ValueError("An appended document has changed.")
            with lock_source(op["path"]), open_pdf(op["path"]) as other:
                if identity(op["path"]) != op["stamp"]:
                    raise ValueError("An appended document has changed.")
                from .page_copy import append_pages

                append_pages(doc, other, cancel)
        elif kind == "ocr_range":
            from .ocr.batch import apply

            apply(doc, op, cancel)
        else:
            from .editing import apply

            apply(doc, page, op, cancel)

    def recover(self, token, cancel):
        return self._restore_history(self.journal, token, cancel)

    def _restore_history(self, journal, token, cancel):
        if self.past or self.reason or self.future:
            raise ValueError("Open a writable original before recovery.")
        self._check_source_pages(cancel)
        from .history_media import THRESHOLD, Image

        history = journal.claim(token, store=self._history_store(), cancel=cancel)
        try:
            # The first Editor builds accepted partial or sideways photos.
            # Never change what an older journal means by silently rotating it.
            for op in history:
                if op["kind"] == "image":
                    from .creation import replacement_data

                    guard(cancel)
                    value = op["image"]
                    raw = value.read(cancel) if isinstance(value, Image) else value
                    if replacement_data(raw) != raw:
                        raise ValueError(
                            "Cannot reproduce this older image edit without changing its pixels. "
                            "The recovery file has been kept."
                        )
                    if isinstance(value, bytes) and len(raw) >= THRESHOLD:
                        op["image"] = self._history_store().put(raw, cancel)
                    del raw, value
                elif op["kind"] in ("ocr", "ocr_range"):
                    from .ocr.word_store import retain

                    layers = [op] if op["kind"] == "ocr" else op["layers"]
                    for layer in layers:
                        guard(cancel)
                        layer["words"] = retain(
                            layer["words"], len(layers), self._history_store(), cancel
                        )
            self._replay(history, cancel, checkpoint=journal is not self.journal)
        except Exception:
            journal.close()
            raise
        self.past = history
        self.revision += 1
        return self.state()

    def _candidate(self, past, cancel, progress=None):
        from .mark_history import creation

        self.unchanged()
        guard(cancel)
        operations = past
        if any(op["kind"] == "number_pages" for op in past):
            from .number_options import check_history

            total = check_history(past)
            completed = 0
            last_report = 0.0

            def numbered(done, count):
                nonlocal last_report
                guard(cancel)
                now = monotonic()
                if progress and (completed + done == total or now - last_report >= 0.1):
                    last_report = now
                    progress(completed + done, total)
                    guard(cancel)

        if any(op["kind"] in ("crop_page", "resize_page") for op in past):
            # Reject histories that would invalidate recorded OCR word boxes,
            # including recovered, duplicated and reordered pages.
            from .ocr.history import project

            project(past)
        if any(op["kind"] == "correct_ocr" for op in past):
            from .ocr.history import edits

            operations = edits(past)
        if any(op["kind"] in ("comment", "remove_mark") for op in past):
            from .mark_history import edits as mark_edits

            operations = mark_edits(list(operations))
        fresh = open_pdf(self.path)
        try:
            # A run of text marks changes annotation dictionaries only.
            # Keep one page of immutable word data for that run, scoped to
            # this disposable revision. Any other edit invalidates it.
            cached = None
            for op in operations:
                guard(cancel)
                if op["kind"] == "background":
                    from .background import apply as apply_background

                    cached = None
                    apply_background(fresh, op, cancel, progress if op is past[-1] else None)
                    continue
                if op["kind"] == "number_pages":
                    from .number_pages import apply as add_numbers
                    from .number_verify import preflight

                    cached = None
                    add_numbers(fresh, op, cancel, numbered)
                    preflight(fresh, op, cancel)
                    completed += op["last"] - op["first"]
                    continue
                if op["kind"] == "freehand":
                    from .freehand import apply as apply_drawing

                    apply_drawing(fresh[op["page"]], op, cancel)
                    continue
                if op["kind"] == "note":
                    from .sticky import apply as apply_note

                    apply_note(fresh[op["page"]], op, cancel)
                    continue
                if creation(op):
                    from .markup import apply as apply_mark
                    from .markup import word_index

                    page = fresh[op["page"]]
                    if cached is None or cached[0] != op["page"]:
                        cached = op["page"], word_index(page, cancel)
                    apply_mark(page, op, cancel, cached[1])
                    del page
                    continue
                cached = None
                if op["kind"] == "reorder":
                    from .reorder import apply as organise

                    organise(fresh, op, cancel, progress if op is past[-1] else None)
                    continue
                if op["kind"] in (
                    "delete",
                    "replace",
                    "image",
                    "table_row",
                    "image_paint",
                    "crop_image",
                    "vector",
                    "ocr",
                    "ocr_range",
                ):
                    from .range_check import record_changes

                    with record_changes(fresh, op, cancel):
                        self._apply(fresh, op, cancel)
                else:
                    self._apply(fresh, op, cancel)
            self.unchanged()
            guard(cancel)
            return fresh
        except Exception:
            fresh.close()
            raise

    def _replay(self, past, cancel, checkpoint=True, progress=None):
        fresh = self._candidate(past, cancel, progress)
        try:
            if checkpoint:
                if tuple(past) == self.saved:
                    self.journal.clear()
                else:
                    if self.on_checkpoint:
                        self.on_checkpoint()
                    self.journal.write(past, cancel=cancel)
        except Exception:
            fresh.close()
            raise
        self._display = None
        self._index = None
        previous, self.doc = self.doc, fresh
        previous.close()

    def _check_source_pages(self, cancel):
        # The original is locked. Subsequent page operations allocate distinct
        # objects or check imported pages before inserting them.
        if not self.pages_checked:
            if self.doc.is_dirty:
                # Some native text queries temporarily set page rotation.
                with open_pdf(self.path) as original:
                    check_page_objects(original, cancel)
            else:
                check_page_objects(self.doc, cancel)
            self.pages_checked = True

    def edit(self, kind, index, cancel, progress, *, preflight=None, **opts):
        if self.reason:
            raise ValueError(self.reason)
        self.unchanged()
        self._check_source_pages(cancel)
        report = {}
        if kind == "restore_step":
            from .revisions import restore

            restore(self, cancel, progress, **opts)
        elif kind == "undo":
            if not self.past:
                raise ValueError("No change to undo")
            self._replay(self.past[:-1], cancel, progress=progress)
            self.future.append(self.past.pop())
        else:
            if kind == "redo":
                if not self.future:
                    raise ValueError("No change to redo")
                op = self.future[-1]
            else:
                op = dict(kind=kind, page=index, **opts)
                if kind == "number_pages" or any(
                    item["kind"] == "number_pages" for item in self.past
                ):
                    from .number_options import check_history, validate

                    if kind == "number_pages":
                        validate(op, len(self.doc))
                    check_history([*self.past, op])
                if kind == "deskew":
                    from .deskew import validate

                    validate(op)
                    if index >= len(self.doc):
                        raise ValueError("Choose a valid page.")
                if kind == "resize_page":
                    from .page_resize import validate

                    validate(op)
                if kind == "crop_page":
                    from .page_crop import validate

                    validate(op)
                    op["margins"] = op["margins"].copy()
                if kind == "table_row":
                    from .table_row import validate

                    validate(op)
                    op["changes"] = [item.copy() for item in op["changes"]]
                if kind == "edit_link":
                    from .edit_link import validate

                    validate(op)
                    op["rect"] = op["rect"].copy()
                if kind == "visibility":
                    from .visibility import validate

                    validate(op)
                    op["visible"] = op["visible"].copy()
                if kind == "vector" and isinstance(op.get("position"), list):
                    op["position"] = op["position"].copy()
                if kind == "crop_image":
                    from .crop import validate

                    validate(op)
                    op["trim"] = op["trim"].copy()
                if kind == "correct_ocr":
                    from .ocr.history import check_changes

                    check_changes(opts.get("changes"))
                    op["changes"] = [change.copy() for change in opts["changes"]]
                if kind in ("comment", "remove_mark"):
                    key = opts.get("identifier")
                    if not key or not any(
                        entry["identifier"] == key for entry in self.marks(index, cancel)["marks"]
                    ):
                        raise ValueError("Choose a unique mark added on this page in this session.")
                if kind == "freehand":
                    from .freehand import prepare as prepare_drawing

                    prepare_drawing(self, op, cancel)
                elif kind == "note":
                    from .sticky import prepare as prepare_note

                    prepare_note(self, op, cancel)
                elif kind == "markup" or (kind == "highlight" and "mark" in opts):
                    from .markup import prepare as prepare_mark

                    prepare_mark(self.doc[index], op, cancel)
                elif kind in ("highlight", "replace"):
                    op["rects"] = self._text_rects(index, opts["rects"])
                if kind == "reorder":
                    from .reorder import validate

                    validate(op)
                    op["selected"] = op["selected"].copy()
                if kind == "insert_pdf":
                    from .insertion import validate

                    validate(op)
                    op["stamp"] = tuple(op["stamp"])
                if kind == "append":
                    op["stamp"] = identity(op["path"])
                if kind in ("ocr", "image", "replace"):
                    from .editing import prepare

                    prepare(self.doc[index], op, cancel, progress)
                    if kind == "ocr":
                        from .ocr.word_store import retain

                        op["words"] = retain(op["words"], 1, self._history_store(), cancel)
                    if kind == "image":
                        from .history_media import THRESHOLD

                        if len(op["image"]) >= THRESHOLD:
                            op["image"] = self._history_store().put(op["image"], cancel)
                if kind == "ocr_range":
                    from .ocr.batch import prepare

                    report["ocr_report"] = prepare(
                        self.doc, op, cancel, progress, preflight, store=self._history_store()
                    )
                    if not op["layers"]:
                        return {**self.state(), **report}
            guard(cancel)
            # Build a candidate independently. A failed mutation must leave the last
            # working revision readable, even if the native library partly applied it.
            self._replay([*self.past, op], cancel, progress=progress)
            self.past.append(op)
            if kind == "replace":
                report["selection"] = op["selection"]
            if kind == "redo":
                self.future.pop()
            else:
                self.future.clear()
        self.revision += 1
        return {**self.state(), **report}

    def marks(self, index, cancel):
        from .mark_review import review

        return review(self, index, cancel)

    def ocr_words(self, index):
        from .ocr.history import review

        if self.authenticated:
            raise ValueError(self.reason)
        self.unchanged()
        return review(self.doc, self.past, index)

    def _text_rects(self, index, rects):
        inverse = ~view_rotation(self.doc[index])
        return [list(pdf.Rect(r) * inverse) for r in rects]

    def text_info(self, index, rects, cancel):
        from . import reflow
        from .typography import select

        if self.reason:
            raise ValueError(self.reason)
        page = self.doc[index]
        boxes = self._text_rects(index, rects)
        groups = reflow.rows(boxes)
        if len(groups) > 1:
            info = reflow.inspect(page, groups, cancel).info()
        else:
            info = select(page, boxes, cancel).info()
        if page.rotation:
            info["note"] = (
                info["note"]
                + " Some viewers may copy words in a different order after editing this rotated page."
            ).strip()
        return info

    def text_preview(
        self,
        index,
        rects,
        value,
        cancel,
        allow_substitute=False,
        spacing=None,
        alignment=None,
        leading=None,
        kerning=None,
    ):
        from .typography import prepare

        if self.reason:
            raise ValueError(self.reason)
        self._check_source_pages(cancel)
        op = dict(
            kind="replace",
            page=index,
            rects=self._text_rects(index, rects),
            value=value,
            allow_substitute=allow_substitute,
            spacing=spacing,
        )
        if kerning is not None:
            op["kerning"] = kerning
        if leading is not None:
            op["leading"] = leading
        if alignment is not None:
            op["alignment"] = alignment
        prepare(self.doc[index], op, cancel)
        with self._candidate([*self.past, op], cancel) as candidate:
            page = candidate[index]
            # The preview is an upright view of the candidate, never a GUI
            # approximation or an edit to the live page.
            page.set_rotation(0)
            box = pdf.Rect(op["box"])
            pad = max(6, box.height * 0.6)
            if op["format_version"] == 3:
                pad = min(pad, op["appearance"]["size"])
                box.y1 += op["appearance"].get("extension", 0)
            area = (box + (-2 * pad, -pad, 2 * pad, pad)) & page.rect
            scale = min(6, 2000 / area.width, 700 / area.height)
            raster = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=area, alpha=False)
            guard(cancel)
            style = op["appearance"]
            return dict(
                width=raster.width,
                height=raster.height,
                size=style["size"],
                font=style["font"],
                spacing=style["spacing"],
                **({"lines": style["lines"]} if "lines" in style else {}),
                **({"kerning": style["kerning"]} if "kerning" in style else {}),
                **({"leading": style["leading"]} if "leading" in style else {}),
                **({"alignment": style["alignment"]} if "alignment" in style else {}),
            ), raster

    def ocr_preview(self, index, cancel):
        """One bounded scan for all crops, independent of display zoom and comments."""
        data = self.ocr_words(index)
        guard(cancel)
        page = self.doc[index]
        box = page.rect
        scale = min(300 / 72, 8192 / max(box.width, box.height), sqrt(12_000_000 / box.get_area()))
        raster = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False, annots=False)
        guard(cancel)
        data.update(width=raster.width, height=raster.height, size=[box.width, box.height])
        return data, raster

    def _layers(self):
        if not any(op["kind"] in ("ocr", "ocr_range") for op in self.past):
            return {}
        from .ocr.history import project

        return project(self.past)[0]

    def _searchable_pages(self):
        return set(self._layers())

    def save(self, path, cancel):
        if Path(path).suffix.lower() != ".pdf":
            raise ValueError("Choose a new file with a .pdf extension.")
        if self.reason:
            raise ValueError(self.reason)
        self.unchanged()
        guard(cancel)
        self._check_source_pages(cancel)
        if getattr(self.doc, "_removed_page_objects", None):
            from .range_check import check_removals

            check_removals(self.doc, cancel)

        def verify():
            self.unchanged()
            guard(cancel)

        # The pinned writer discards unused objects without renumbering.
        # Bind each reviewed position before any writer touches the tree.
        order = None
        if any(
            op["kind"]
            in ("reverse", "reorder", "move", "duplicate", "delete", "append", "insert_pdf")
            for op in self.past
        ):
            from .page_order import fingerprint

            order = fingerprint(self.doc, cancel)

        with publish_pdf(path, verify) as temp:
            with _save_and_probe(self.doc, temp, cancel) as (count, rotation, matches, staged):
                guard(cancel)
                if count != len(self.doc):
                    raise ValueError("The saved copy did not pass the structural check.")
                if order is not None and order != fingerprint(staged, cancel):
                    raise ValueError("The saved page order does not match the working copy.")
                if any(op["kind"] == "table_row" for op in self.past):
                    from .table_row import verify as verify_tables

                    verify_tables(self.doc, staged, self.past, cancel)
                if any(
                    op["kind"] == "edit_link" or op.get("format_version") == 3 for op in self.past
                ):
                    from .edit_link import verify as verify_local_links

                    verify_local_links(self.doc, staged, self.past, cancel)
                if getattr(self.doc, "_import_links", None):
                    from .import_links import verify as verify_links

                    verify_links(self.doc, staged, cancel)
                if any(op["kind"] == "number_pages" for op in self.past):
                    from .number_verify import verify as verify_numbers

                    verify_numbers(self.doc, staged, self.past, cancel)
                if any(op["kind"] in ("crop_page", "resize_page") for op in self.past):
                    from .page_crop import verify as verify_crops

                    verify_crops(self.doc, staged, self.past, cancel)
                if any(op["kind"] == "deskew" for op in self.past):
                    from .deskew_verify import verify as verify_scans

                    verify_scans(self.doc, staged, self.past, cancel)
                if any("identifier" in op for op in self.past):
                    from .mark_history import project
                    from .mark_verify import check

                    check(self.doc, staged, project(self.past)[0], cancel)
                searchable = self._searchable_pages()
                for index in (
                    searchable
                    | {0, count - 1}
                    | {op["page"] for op in self.past if op["page"] < count}
                ):
                    guard(cancel)
                    if rotation(index) != self.doc[index].rotation:
                        raise ValueError("Unexpected rotation in the saved copy.")
                    if index in searchable and not matches(index, page_text(self.doc[index])):
                        raise ValueError(f"OCR verification failed on page {index + 1}.")
            self.unchanged()
            guard(cancel)
        self.saved = tuple(self.past)
        try:
            self.journal.clear()
        except RecoveryError as exc:
            return {**self.state(), "warning": str(exc)}
        return self.state()
