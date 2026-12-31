"""Serial PDF worker protocol. Never unpickle bytes from the document process."""

# Bound each pipe read. Windows' multiprocessing receiver temporarily keeps
# more than one copy of an incoming message. Large rasters travel in strips.
STRIP_BYTES = 2 * 1024 * 1024
MAX_RASTER_BYTES = 40 * 1024 * 1024
MAX_HEADER_BYTES = 64 * 1024 * 1024
FIELD_BATCH = 512
MAX_FORM_ROWS = 100_000
MAX_FORM_CHARS = 2_000_000
MAX_MARK_ROWS = 50_000
MAX_MARK_CHARS = 2_000_000


def send_form_rows(send, session, data, cancel):
    """Bound each JSON decoding pause. A final count commits the assembled list."""
    rows = data["fields"]
    if len(rows) <= FIELD_BATCH:
        return data
    for start in range(0, len(rows), FIELD_BATCH):
        if cancel.is_set():
            raise InterruptedError("Field search cancelled.")
        send(dict(form_rows=rows[start : start + FIELD_BATCH]))
    if cancel.is_set():
        raise InterruptedError("Field search cancelled.")
    session.unchanged()
    return dict(field_count=len(rows), warnings=data["warnings"])


def strip_height(width, height):
    """Validate an RGB header before allocating or accepting any worker pixels."""
    if (
        type(width) is not int
        or type(height) is not int
        or not 0 < width <= 8193
        or not 0 < height <= 8193
        or width * height * 3 > MAX_RASTER_BYTES
    ):
        raise ValueError("Bad raster dimensions")
    return min(height, STRIP_BYTES // (width * 3))


def send_pixels(pipe, raster):
    """Keep the native pixmap alive through every synchronous send."""
    rows = strip_height(raster.width, raster.height)
    # The view becomes invalid as soon as its owning pixmap is destroyed.
    pixels = raster.samples_mv
    step = raster.stride * rows
    for start in range(0, len(pixels), step):
        pipe.send_bytes(pixels[start : start + step])


class _CancelFlag:
    """One Windows UI writer and one worker polling between operations.

    An Event uses a shared mutex even for is_set(). Terminating a worker
    holding it could hang the desktop on set() or clear(). On Windows, simple
    aligned 32-bit loads and stores are atomic. This flag carries no payload
    and does not publish any other memory. No increments or waits.
    """

    def __init__(self, context):
        self._flag = context.RawValue("i", 0)

    def is_set(self):
        return bool(self._flag.value)

    def set(self):
        self._flag.value = 1

    def clear(self):
        self._flag.value = 0


class DocumentWorker:
    """A single child and its handles, independent of Qt initialisation."""

    def __init__(self, *, target=None):
        import multiprocessing
        import sys

        from .windows_job import WorkerJob

        context = multiprocessing.get_context("spawn")
        self.closed = False
        self.cancel = _CancelFlag(context) if sys.platform == "win32" else context.Event()
        # Single writer. The parent reads this byte only after joining the child.
        # A closed pipe or a forced termination cannot acknowledge a discard.
        self._discarded = context.RawValue("B", 0)
        self.pipe, child = context.Pipe()
        started = False
        try:
            self.proc = context.Process(
                target=run if target is None else target,
                args=(child, self.cancel, self._discarded),
                daemon=True,
            )
            self.proc.start()
            started = True
            # The child must wait for a command before processing any content.
            # Finish attachment before anyone can send a file to this worker.
            self.job = WorkerJob(self.proc)
        except BaseException:
            self.pipe.close()
            if started:
                self._reap()
            raise
        finally:
            child.close()

    def _reap(self):
        if self.proc.is_alive():
            self.proc.terminate()
        self.proc.join()
        self.proc.close()

    def disconnected(self):
        """Release surviving tools before showing a modal error dialog."""
        if isinstance(self.cancel, _CancelFlag):
            self.cancel.set()
        self.job.close()

    def close(self, discard=False, notify=True):
        import json

        if self.closed:
            return bool(self._discarded.value)
        self.closed = True
        try:
            try:
                if isinstance(self.cancel, _CancelFlag) or (notify and self.proc.is_alive()):
                    self.cancel.set()
                if notify and self.proc.is_alive():
                    self.pipe.send_bytes(json.dumps(dict(action="stop", discard=discard)).encode())
                    self.proc.join(0.6)
            except OSError:
                pass
            finally:
                self.pipe.close()
                self.proc.join(0.3)
                self._reap()
        finally:
            self.job.close()
        return bool(self._discarded.value)


# Permission to read an authenticated original is independent of which
# commands can borrow the initial document of an unrestricted session.
_READ = (
    "render",
    "thumb",
    "prefetch",
    "tile",
    "find",
    "slide",
    "outline",
    "page_links",
    "release_render_cache",
)
_MARKS = ("marks", "find_marks", "document_marks", "note_info", "ink_info")
_VIEW = (*_READ, *_MARKS)


def _view_result(doc, source, action, request, cancel, progress):
    # Only these read-only operations may borrow the initial, unedited PDF.
    # Check the input even on errors and cancellation, before sending a header.
    try:
        if action in ("outline", "page_links") or action in _MARKS:
            context = doc if source is None else source.inspect()
            if action == "page_links":
                from .page_links import read

                return read(context, request["index"], cancel), None

            def report(done, total):
                if source is not None:
                    source.check(progress=True)
                progress(done, total)

            if action == "outline":
                from .outline import read

                return read(context, cancel, report), None
            if action == "find_marks":
                from .mark_review import find_marks

                return find_marks(context, cancel=cancel, progress=report, **request), None
            if action == "document_marks":
                from .mark_review import AuthorUnavailable, document_marks

                try:
                    return document_marks(context, cancel=cancel, progress=report, **request), None
                except AuthorUnavailable:
                    # Preserve access to complete comment text when optional metadata
                    # is unreadable. Never fall back while verifying a filtered export.
                    result = document_marks(context, cancel=cancel, progress=report)
                    return {**result, "authors_unavailable": True}, None
            if action == "marks":
                from .mark_review import review

                return review(context, cancel=cancel, **request), None
            if action == "ink_info":
                from .freehand import info
            else:
                from .sticky import info

            return info(context, cancel, **request), None
        if action == "find":
            return doc.find(**request, cancel=cancel, progress=progress, _source=source), None
        if action == "slide":
            from .slides import frame

            return frame(doc, cancel, **request, _source=source)
        if action == "tile":
            return doc.tile(**request, native=True, _source=source)
        return doc.render(**request, thumbnail=action == "thumb", native=True, _source=source)
    finally:
        if source is not None:
            source.check()


def run(pipe, cancel, discarded=None):
    import json
    import os

    # PyMuPDF opens inherited path: destinations in truncate mode on import.
    # Do not route private diagnostics to files outside this child.
    os.environ.pop("PYMUPDF_MESSAGE", None)
    os.environ.pop("PYMUPDF_LOG", None)

    from .engine import Session
    from .password_open import OPEN_ERROR, Challenge, OpenRequests
    from .recovery import RecoveryError

    doc = source = None
    try_source = False
    opening = OpenRequests(Session)

    def send(message):
        payload = json.dumps(message, ensure_ascii=False).encode("utf-8")
        if len(payload) > MAX_HEADER_BYTES:
            # In particular a speculative page must not close the receiver.
            raise ValueError("Too much page information for the desktop. Try another page.")
        pipe.send_bytes(payload)

    def pdf_activity(phase, amount, pages):
        send(dict(pdf_activity=[phase, amount, pages]))

    def progress(done, total):
        send(dict(progress=[done, total]))

    def checkpoint():
        send(dict(checkpoint=True))

    try:
        while True:
            request = json.loads(pipe.recv_bytes())
            action = request.pop("action")
            if source is not None and action not in _VIEW:
                previous, source = source, None
                try:
                    if action == "edit":
                        previous.close(edit_cancel=cancel)
                    else:
                        previous.close(restore=action != "stop")
                except RuntimeError:
                    if action != "stop":
                        send(dict(source_failed=True))
                    return
                finally:
                    del previous
            if action not in _VIEW:
                try_source = False
            if action == "stop":
                if doc and request.get("discard"):
                    doc.journal.clear()
                    if discarded is not None:
                        discarded.value = 1
                return
            try:
                data = raster = None
                if doc is not None:
                    watch = action == "edit" and request.pop("watch_checkpoint", False) is True
                    doc.on_checkpoint = checkpoint if watch else None
                # Reading the previous page during a deferred prompt is safe. Never
                # carry its discard decision across another edit, save or new open.
                if action not in _READ and action != "authenticate":
                    opening.pending = None
                if action in ("open", "authenticate"):
                    try:
                        fresh, discard = opening.candidate(action, request, cancel)
                    except Challenge:
                        data = dict(
                            password_required=True,
                            challenge=opening.serial,
                            retry=action == "authenticate",
                        )
                        send(dict(data=data, pixels=False))
                        continue
                    try:
                        checkpoints = []
                        try:
                            if not fresh.authenticated and not fresh.reason:
                                checkpoints = fresh.journal.scan()
                        except RecoveryError as error:
                            fresh.reason = f"Read only. {error}"
                        # Validate the new response before releasing the old document.
                        # On a failed open the desktop still shows its previous file.
                        data = {**fresh.state(), "checkpoints": checkpoints}
                        if not (fresh.authenticated or checkpoints or data["reason"]):
                            # A later explicit workspace save must bind the locked
                            # original, even if the directory entry then changes.
                            data["original_stamp"] = list(fresh.stamp)
                        pending_source = (
                            not fresh.authenticated
                            and not checkpoints
                            and not data["reason"]
                            and data["can_copy"]
                            and data["count"] >= 25_000
                            and fresh.stamp[2] <= 24 << 20
                        )
                        if action == "authenticate":
                            fresh.unchanged()
                            if cancel.is_set():
                                raise InterruptedError(OPEN_ERROR)
                        if doc:
                            if discard:
                                doc.journal.clear()
                            doc.close()
                    except Exception:
                        fresh.close()
                        raise
                    doc = fresh
                    try_source = pending_source
                elif action == "create":
                    from .creation import create

                    data = create(cancel=cancel, progress=progress, **request)
                elif doc is not None and doc.authenticated and action not in _READ:
                    # The raw library permission flags may grant owner rights. Only
                    # allow on-screen reading here, even for a newly added command.
                    raise ValueError("Password-protected PDFs are available for reading only.")
                elif action == "restore_view":
                    if doc is not None or request.keys() != {"view"}:
                        raise ValueError("Restoring requires an empty tab.")
                    from .workspace_open import open_view

                    try:
                        fresh = open_view(request["view"], cancel)
                    except Exception:
                        # Do not leak a recorded path or prompt for a different
                        # file, a password, or any pending journal.
                        data = {"skipped": True}
                    else:
                        try:
                            data = dict(fresh.state(), original_stamp=list(fresh.stamp))
                        except Exception:
                            fresh.close()
                            raise
                        doc = fresh
                        try_source = data["count"] >= 25_000 and fresh.stamp[2] <= 24 << 20
                elif action == "recover":
                    data = doc.recover(cancel=cancel, **request)
                elif action == "release_render_cache":
                    # Leave the source cursor, pending challenges and undo state intact.
                    doc.release_render_cache()
                    data = {}
                elif action in _VIEW:
                    # No reason to create a second cursor solely for an
                    # outline requested before the first display command.
                    if try_source and action not in ("outline", "page_links"):
                        try_source = False
                        from .page_source import open_source

                        source = open_source(doc)
                        if source is not None:
                            try:
                                source.activate()
                            except Exception:
                                # Even allocation can fail after the path reader closes.
                                # No subsequent command may use a half-switched session.
                                send(dict(source_failed=True))
                                return
                    data, raster = _view_result(doc, source, action, request, cancel, progress)
                elif action == "print_page":
                    if cancel.is_set():
                        raise InterruptedError("Cancelled")
                    data, raster = doc.render(
                        **request, printing=True, native=True, _cancel=cancel, _progress=progress
                    )
                    if cancel.is_set():
                        raise InterruptedError("Cancelled")
                elif action == "edit" and request["kind"] == "ocr_range":
                    # Only the desktop maps the two OCR phases onto one progress bar.
                    data = doc.edit(
                        **request,
                        cancel=cancel,
                        preflight=lambda done, total: progress(done, total * 2),
                        progress=lambda done, total: progress(total + done, total * 2),
                    )
                elif action in ("version_list", "versions"):
                    from .versions import manage

                    data = manage(doc, cancel, **request)
                elif action == "attachment_add":
                    from . import attach_copy

                    data = attach_copy.save(doc, cancel, progress, **request)
                elif action in ("attachment_list", "attachment_save"):
                    from . import attachments

                    task = attachments.inspect if action == "attachment_list" else attachments.save
                    data = task(doc, cancel, progress, **request)
                elif action in ("repair_review", "repair_save"):
                    from . import repair

                    task = repair.inspect if action == "repair_review" else repair.save
                    data = task(doc, cancel, progress, **request)
                elif action == "insert_info":
                    from .insertion import inspect

                    data = inspect(doc, cancel, **request)
                elif action == "edit_history":
                    from .revisions import describe

                    data = describe(doc, cancel, **request)
                elif action == "edit":
                    data = doc.edit(**request, cancel=cancel, progress=progress)
                elif action == "batch_compact":
                    from contextlib import nullcontext

                    from .compact import save
                    from .storage import publication_receipt

                    # A checked candidate can be too large to publish. Keep
                    # the normal desktop activity protocol out of batch IPC.
                    capture = (
                        publication_receipt(request["path"], cancel, allow_unpublished=True)
                        if request.pop("receipt", False)
                        else nullcontext({})
                    )
                    with capture as receipt:
                        data = save(doc, cancel, progress, revision=0, **request)
                    data.update(receipt)
                elif action in ("save", "bilingual", "export") and "receipt" in request:
                    from .storage import publication_receipt

                    if request.pop("receipt") is not True or (
                        action == "export" and request.get("fmt") not in ("txt", "json", "xml")
                    ):
                        raise ValueError("Invalid batch receipt request.")
                    with publication_receipt(request["path"], cancel) as receipt:
                        if action == "save":
                            data = doc.save(**request, cancel=cancel)
                        else:
                            from .export import execute

                            data = execute(action, doc, cancel, progress, **request)
                    data.update(receipt)
                elif action == "save":
                    data = doc.save(**request, cancel=cancel)
                elif action == "read_aloud":
                    from .read_aloud import read

                    try:
                        data = read(doc, cancel, **request)
                    except InterruptedError:
                        data = dict(problem="Reading stopped.")
                    except (RuntimeError, ValueError, OSError) as exc:
                        data = dict(problem=str(exc)[:240] or "This page could not be read aloud.")
                elif action == "form_fields":
                    from .form_fields import read

                    data = send_form_rows(send, doc, read(doc, cancel, progress), cancel)
                elif action == "inspect_checkboxes":
                    from .checkboxes import inspect

                    data = inspect(doc, cancel, progress, **request)
                elif action == "save_checkboxes":
                    from .checkboxes import save

                    try:
                        data = save(doc, cancel, progress, **request)
                    except InterruptedError:
                        data = dict(problem="Save cancelled. Your choices are still here.")
                    except FileExistsError:
                        data = dict(problem="That name is already in use. Choose a new filename.")
                    except (ValueError, OSError, RuntimeError) as exc:
                        data = dict(problem=str(exc)[:500] or "Could not save the checkbox copy.")
                elif action == "compare":
                    from .compare import scan

                    data = scan(doc, cancel, progress, **request)
                elif action in ("compare_csv", "comment_export"):
                    if action == "comment_export":
                        from .comment_export import save
                    else:
                        from .compare_csv import save

                    try:
                        data = save(doc, cancel, progress, **request)
                    except FileExistsError:
                        data = dict(occupied=True)
                elif action == "compare_preview":
                    from .compare import preview

                    data, raster = preview(doc, cancel, **request)
                elif action == "page_review":
                    from .review_rows import collect

                    data = collect(send, doc, cancel, progress, **request)
                elif action == "text_info":
                    data = doc.text_info(**request, cancel=cancel)
                elif action == "text_preview":
                    try:
                        data, raster = doc.text_preview(**request, cancel=cancel)
                    except ValueError as exc:
                        data = dict(error=str(exc))
                elif action in (
                    "vectors",
                    "visibility",
                    "background",
                    "image_paint",
                    "edit_link",
                    "table_row",
                ):
                    if action == "table_row":
                        from .table_row import review
                    elif action == "edit_link":
                        from .edit_link import review
                    elif action == "image_paint":
                        from .image_paint import review
                    elif action == "background":
                        from .background import review
                    elif action == "visibility":
                        from .visibility import review
                    else:
                        from .vectors import review

                    try:
                        data, raster = review(doc, cancel=cancel, **request)
                    except ValueError as exc:
                        data = dict(error=str(exc))
                elif action == "images":
                    from .editing import images

                    data = dict(images=images(doc.doc[request["index"]], cancel))
                elif action == "table_preview":
                    from . import table_export

                    data, raster = table_export.inspect(doc, cancel, progress, **request)
                elif action == "table_save":
                    from . import table_export

                    try:
                        data = table_export.save(doc, cancel, progress, **request)
                    except InterruptedError:
                        data = dict(problem="Export cancelled. Review the table or try again.")
                    except FileExistsError:
                        data = dict(problem="That name is already in use. Choose a new filename.")
                    except (ValueError, OSError, RuntimeError) as exc:
                        data = dict(problem=str(exc)[:500] or "The table could not be saved.")
                elif action == "straighten":
                    from .ocr.straighten import inspect

                    data, raster = inspect(doc, **request, cancel=cancel, progress=progress)
                    if cancel.is_set():
                        raise InterruptedError("Scan check cancelled.")
                elif action == "orientation":
                    from .ocr.orientation import inspect

                    data, raster = inspect(doc, **request, cancel=cancel, progress=progress)
                    if cancel.is_set():
                        raise InterruptedError("Orientation check cancelled.")
                elif action == "ocr_words":
                    data, raster = doc.ocr_preview(**request, cancel=cancel)
                else:
                    from .export import execute

                    data = execute(
                        action, doc, cancel, progress, pdf_activity=pdf_activity, **request
                    )
                if raster is not None:
                    strip_height(raster.width, raster.height)
                    if raster.n != 3 or raster.alpha or raster.stride != raster.width * 3:
                        raise ValueError("The document engine returned an unexpected pixel format.")
                send(dict(data=data, pixels=raster is not None))
            except Exception as error:
                if source is not None:
                    from .page_source import SourceError

                    if isinstance(error, SourceError):
                        send(dict(source_failed=True))
                        return  # Discard potentially incomplete index and display data.
                if action == "authenticate":
                    send(dict(error=OPEN_ERROR))
                else:
                    send(dict(error=str(error) or type(error).__name__))
            else:
                # Once the JSON header is sent, either finish the frame or
                # disconnect. Never substitute an error response for a strip.
                if raster is not None:
                    send_pixels(pipe, raster)
            finally:
                del data, raster, request
    except (EOFError, OSError):
        pass
    finally:
        try:
            if source is not None:
                try:
                    source.close(restore=False)
                except RuntimeError:
                    pass  # Terminal disconnect. Never acknowledge a discard here.
        finally:
            if doc:
                doc.close()
            pipe.close()
