"""Run one whole-document operation through a fresh, serial PDF worker."""

import json
import os
import re
import signal
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from .recovery import Journal, RecoveryError
from .storage import _protected_staging, identity
from .worker import MAX_HEADER_BYTES, DocumentWorker, run
from .workspace_store import _absolute, _parents, hold_local

_ERRORS = {
    "cancelled": "Processing cancelled.",
    "invalid": "Check the document, output type and language settings.",
    "protected": "Password-protected PDFs require individual review.",
    "restricted": "This PDF is restricted or requires individual review.",
    "recovery": "Check for pending edits before processing this PDF.",
    "review": "Output saved. Check the original for pending edits before using the copy.",
    "occupied": "The output name is already in use.",
    "orphan": "A receipt exists without its output. Use a fresh folder.",
    "failed": "The document could not be processed.",
    "unconfirmed": "Could not confirm publication. Check the output before retrying.",
}
_SUFFIXES = {
    "translate": (".html", ".htm"),
    "text": (".txt",),
    "json": (".json",),
    "words": (".json",),
    "xml": (".xml",),
    "ocr": (".pdf",),
    "compress": (".pdf",),
}


class BatchError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(_ERRORS[code])


def _silence_native(sink):
    # Native libraries may write through either the CRT or GetStdHandle.
    # This process owns no CLI output. Keep the redirection until it exits.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    set_handle = ctypes.WinDLL("kernel32", use_last_error=True).SetStdHandle
    set_handle.argtypes = (wintypes.DWORD, wintypes.HANDLE)
    set_handle.restype = wintypes.BOOL
    for fd, number in ((1, -11), (2, -12)):
        if sink.fileno() != fd:
            os.dup2(sink.fileno(), fd, inheritable=False)
        if not set_handle(number, msvcrt.get_osfhandle(fd)):
            raise ctypes.WinError(ctypes.get_last_error())


def _batch_child(profile, pipe, cancel, discarded):
    # Only the parent handles Ctrl+C. Let the normal cancellation flag reach
    # the worker so a commit racing the interrupt can still be acknowledged.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Runs in the spawned child only. Even a crash during edit or save cannot
    # leave an OCR checkpoint in the Windows user's real recovery directory.
    if profile is not None:
        os.environ["LOCALAPPDATA"] = profile
    with (
        open(os.devnull, "w", encoding="utf-8") as sink,
        redirect_stdout(sink),
        redirect_stderr(sink),
    ):
        _silence_native(sink)
        run(pipe, cancel, discarded)


def _check_recovery(source, cancel=None):
    # Journal.scan deliberately excludes active leases. A batch must also
    # skip these, without acquiring any user lease or opening a checkpoint.
    _guard(cancel)
    try:
        # Recovery is keyed by pathname. A second name for this same file
        # could have a checkpoint that the selected name cannot reveal.
        if source.stat().st_nlink != 1:
            raise BatchError("recovery")
        journal = Journal(source.resolve(strict=True), identity(source))
        folder = journal._directory()
        prefix = journal._prefix + "-"
        try:
            entries = os.scandir(folder)
        except FileNotFoundError:
            return
        with entries:
            for entry in entries:
                _guard(cancel)
                if entry.name.lower().startswith(prefix) and entry.name.lower().endswith(".dpapi"):
                    raise BatchError("recovery")
    except (OSError, RecoveryError):
        raise BatchError("recovery") from None


def _guard(cancel):
    if cancel is not None and cancel.is_set():
        raise BatchError("cancelled")


def _profile(stack):
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    probe = local / "batch-ocr"
    if not _absolute(str(probe)):
        raise BatchError("recovery")
    try:
        _parents(stack, probe)
    except OSError:
        raise BatchError("recovery") from None
    return local


def _request(worker, cancel, progress, total, action, **options):
    _guard(cancel)
    worker.pipe.send_bytes(json.dumps(dict(action=action, **options)).encode())
    deadline = None
    while True:
        if cancel.is_set() and deadline is None:
            worker.cancel.set()
            deadline = monotonic() + 5
        if not worker.pipe.poll(0.05):
            if not worker.proc.is_alive() or (deadline is not None and monotonic() >= deadline):
                raise BatchError("cancelled" if cancel.is_set() else "failed")
            continue
        response = json.loads(worker.pipe.recv_bytes(MAX_HEADER_BYTES))
        if type(response) is not dict:
            raise BatchError("failed")
        if response.keys() == {"progress"} and total != 0:
            done, size = response["progress"]
            if total is None:
                if type(size) is not int or not 0 < size < 2**31:
                    raise BatchError("failed")
                total = size
            if type(done) is not int or type(size) is not int or not 0 <= done <= size == total:
                raise BatchError("failed")
            if progress and not cancel.is_set():
                progress(done, size)
            if deadline is not None and monotonic() >= deadline:
                raise BatchError("cancelled")
            continue
        if (
            response.keys() != {"data", "pixels"}
            or response["pixels"] is not False
            or type(response["data"]) is not dict
        ):
            _guard(cancel)
            raise BatchError("failed")
        # Cancellation can race publication. Always consume a successful reply.
        return response["data"]


def _open(worker, source, cancel):
    state = _request(worker, cancel, None, 0, "open", path=str(source))
    if state.get("password_required") or str(state.get("reason")).startswith("Protected PDF"):
        raise BatchError("protected")
    if state.get("checkpoints") != []:
        raise BatchError("recovery")
    if (
        state.get("reason") != ""
        or state.get("can_copy") is not True
        or state.get("has_forms") is not False
    ):
        raise BatchError("restricted")
    count = state.get("count")
    if type(count) is not int or count < 1 or state.get("original_stamp") != list(identity(source)):
        raise BatchError("failed")
    return count


def _validate(target, operation, pair, language):
    if (
        type(operation) is not str
        or operation not in _SUFFIXES
        or target.suffix.lower() not in _SUFFIXES[operation]
        or not _absolute(str(target))
        or pair not in ("en-es", "es-en")
        or (operation != "translate" and pair != "en-es")
        or type(language) is not str
        or (operation != "ocr" and language != "eng")
    ):
        raise BatchError("invalid")
    if operation == "ocr":
        from .ocr import available_languages

        codes = language.split("+")
        if len(set(codes)) != len(codes) or not set(codes).issubset(available_languages()):
            raise BatchError("invalid")


def _recognized(state, pages):
    report = state["ocr_report"]
    if state.get("count") != pages or state.get("dirty") is not bool(report["recognized"]):
        raise BatchError("failed")
    # A truncated or duplicated page list must never authorize the final save.
    groups = report["recognized"], report["existing"], report["blank"]
    if any(type(group) is not list for group in groups) or sum(map(len, groups)) != pages:
        raise BatchError("failed")
    seen = bytearray(pages)
    for kind, group in enumerate(groups, 1):
        for page in group:
            if type(page) is not int or not 1 <= page <= pages or seen[page - 1]:
                raise BatchError("failed")
            seen[page - 1] = kind
    result = dict(recognized=len(report["recognized"]))
    for key in ("mixed", "unclassified"):
        skipped = report.get(key, [])
        if type(skipped) is not list:
            raise BatchError("failed")
        for page in skipped:
            if type(page) is not int or not 1 <= page <= pages or seen[page - 1] != 2:
                raise BatchError("failed")
            # Only pages with existing text can have one of these warnings.
            seen[page - 1] = 4
        if skipped:
            result[key] = skipped
    return result


def process(
    source: Path,
    target: Path,
    operation: str,
    cancel,
    progress,
    *,
    pair="en-es",
    language="eng",
    receipt=False,
):
    """Return counts and an optional digest after the worker confirms publication."""
    publishing = False
    try:
        _guard(cancel)
        if type(receipt) is not bool:
            raise BatchError("invalid")
        _validate(target, operation, pair, language)
        with ExitStack() as stack:
            source = stack.enter_context(hold_local(source))
            _parents(stack, target)
            if not _protected_staging(target.parent):
                raise BatchError("invalid")
            if os.path.lexists(target):
                raise BatchError("occupied")
            local = _profile(stack)
            _check_recovery(source, cancel)
            profile = None
            if operation == "ocr":
                profile = stack.enter_context(TemporaryDirectory(prefix="batch-ocr-", dir=local))
            worker = DocumentWorker(target=partial(_batch_child, profile))
            stack.callback(worker.close)
            pages = _open(worker, source, cancel)
            result = dict(pages=pages)
            total = pages * 2 if operation == "ocr" else pages
            if operation == "compress":
                total = None  # Verification reports object counts, learned on first progress.
            elif progress:
                progress(0, total)
            options = dict(path=str(target))
            if receipt:
                options["receipt"] = True
            if operation == "compress":
                action = "batch_compact"
            elif operation == "ocr":
                state = _request(
                    worker,
                    cancel,
                    progress,
                    total,
                    "edit",
                    kind="ocr_range",
                    index=0,
                    last=pages - 1,
                    language=language,
                )
                result.update(_recognized(state, pages))
                action = "save"
            else:
                action = "bilingual" if operation == "translate" else "export"
                options.update(first=0, last=pages)
                if operation == "translate":
                    options["pair"] = pair
                else:
                    options["fmt"] = {"text": "txt", "json": "json", "words": "json", "xml": "xml"}[
                        operation
                    ]
                    if operation == "words":
                        options["words"] = True
            _guard(cancel)
            _check_recovery(source, cancel)
            if os.path.lexists(target):
                raise BatchError("occupied")
            publishing = True
            reply = _request(worker, cancel, progress, total, action, **options)
            if operation == "compress":
                original, written = reply.get("original"), reply.get("written")
                if (
                    type(original) is not int
                    or type(written) is not int
                    or original != source.stat().st_size
                    or not 0 <= written < original
                ):
                    raise BatchError("unconfirmed")
                result.update(original=original, written=written)
                if not written:
                    if os.path.lexists(target) or "output_sha256" in reply:
                        raise BatchError("unconfirmed")
                    return result
                if target.stat().st_size != written:
                    raise BatchError("unconfirmed")
                count = pages
            else:
                count = reply.get("count" if action == "save" else "pages")
            if type(count) is not int or count != pages or not target.is_file():
                raise BatchError("unconfirmed")
            if action == "save" and reply.get("dirty") is not False:
                raise BatchError("unconfirmed")
            if receipt:
                digest = reply.get("output_sha256")
                if type(digest) is not str or not re.fullmatch("[0-9a-f]{64}", digest):
                    raise BatchError("unconfirmed")
                result["output_sha256"] = digest
            # A different editor can create a checkpoint while the worker is
            # exporting. An acknowledged copy must survive even a late stop.
            try:
                _check_recovery(source)
            except BatchError:
                raise BatchError("review") from None
        return result
    except BatchError as exc:
        code = exc.code
    except Exception:
        # Neither native errors nor a worker-supplied string may reach the UI.
        code = "cancelled" if cancel.is_set() else "failed"
    if publishing and code != "review" and os.path.lexists(target):
        # Another writer can win the name race. Existence alone proves nothing.
        code = "unconfirmed"
    raise BatchError(code)
