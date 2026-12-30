"""Serial local batch jobs over an explicit, frozen list of PDF paths."""

import os
import time
from contextlib import ExitStack
from pathlib import Path
from threading import Event

from .storage import _protected_staging, lock_source
from .workspace_stamp import stamp, stamp_at
from .workspace_store import _absolute, _parents, hold_local

MAX_FILES = 100_000
_EXTENSIONS = {
    "text": ".txt",
    "json": ".json",
    "words": ".json",
    "xml": ".xml",
    "translate": ".html",
    "ocr": ".pdf",
    "compress": ".pdf",
}


def _path(value):
    if not os.fspath(value):
        raise ValueError("Empty path.")
    p = Path(value)
    if p.drive and not p.is_absolute():
        raise ValueError("Choose an unambiguous local path.")
    return p.absolute()


def _options(operation, pair, language):
    if type(operation) is not str or operation not in _EXTENSIONS:
        raise ValueError("Choose text, json, words, xml, translate, ocr or compress.")
    if pair not in ("en-es", "es-en") or (operation != "translate" and pair != "en-es"):
        raise ValueError("Choose an installed translation direction.")
    if not isinstance(language, str) or (operation != "ocr" and language != "eng"):
        raise ValueError("Choose an OCR language.")
    parts = language.split("+")
    if len(parts) != len(set(parts)) or not set(parts) <= {"eng", "deu", "fra", "spa"}:
        raise ValueError("Choose one or more distinct OCR language codes.")


def run(
    sources,
    output_dir,
    operation,
    *,
    pair="en-es",
    language="eng",
    cancel=None,
    pause=None,
    resume=False,
    progress=None,
):
    """Process explicit files in order. A callback receives content-free event dicts.

    Existing files are never counted as completed. Callbacks must not raise.
    Cancellation keeps already-published copies and marks untouched inputs pending.
    Set the pause event to wait between documents and clear it to continue.
    """
    _options(operation, pair, language)
    if type(resume) is not bool:
        raise ValueError("Choose whether to verify saved results.")
    if not isinstance(sources, (tuple, list)) or not 1 <= len(sources) <= MAX_FILES:
        raise ValueError(f"Choose between 1 and {MAX_FILES:,} PDFs.")
    inputs = tuple(sources)
    root = _path(output_dir)
    sentinel = root / "000001-translate.html"
    if not _absolute(str(sentinel)):
        raise ValueError("Choose a local destination.")
    with ExitStack() as holds:
        _parents(holds, sentinel)
        if not _protected_staging(root):
            raise ValueError("Choose a fixed local NTFS volume.")
        return _execute(inputs, root, operation, pair, language, cancel, pause, progress, resume)


class _Changed(Exception):
    pass


def _execute(
    inputs, root, operation, pair, language, cancel, pause, progress, resume, *, engine=None
):
    from .batch_resume import Receipt, engine_id
    from .batch_worker import BatchError, process

    if cancel is None:
        cancel = Event()
    results = []
    if resume and engine is None:
        engine = engine_id()

    def emit(record):
        if progress is not None:
            progress(record.copy())

    # Freeze all input identities before any publication. A missing later
    # source can never turn into an input because an earlier job created it.
    queue = []
    for item in inputs:
        if cancel.is_set():
            break
        try:
            with hold_local(_path(item)) as path:
                queue.append((path, stamp_at(path)))
        except (TypeError, OSError, ValueError):
            queue.append(None)

    stopped = len(queue) != len(inputs)
    for index in range(1, len(inputs) + 1):
        name = f"{index:06d}-{operation}{_EXTENSIONS[operation]}"
        target = root / name
        row = dict(index=index, status="pending", code="not_started", output=None)
        if not stopped and not cancel.is_set() and pause is not None and pause.is_set():
            emit(dict(index=index, status="paused"))
            while not cancel.is_set() and pause.is_set():
                time.sleep(0.1)
        if stopped or cancel.is_set():
            stopped = True
            results.append(row)
            continue

        def update(done, total, number=index):
            emit(dict(index=number, status="running", done=done, total=total))

        try:
            if queue[index - 1] is None:
                raise FileNotFoundError
            path, expected = queue[index - 1]
            if not resume and os.path.lexists(target):
                raise BatchError("occupied")
            emit(dict(index=index, status="running"))
            if cancel.is_set():
                raise InterruptedError
            with hold_local(path), lock_source(path) as handle:
                if stamp(handle, path) != expected:
                    raise _Changed
                prior = None
                options = dict(pair=pair, language=language)
                if resume:
                    record = Receipt(path, target, operation, pair, language, engine)
                    source_hash, prior = record.prepare(handle, cancel)
                    options["receipt"] = True
                if prior is not None:
                    row.update(status="verified", code="ok", output=name, **prior)
                else:
                    info = process(path, target, operation, cancel, update, **options)
                    output_hash = info.pop("output_sha256", None)
                    row.update(status="completed", code="ok", output=name, **info)
                    if operation == "compress" and info["written"] == 0:
                        row.update(status="unchanged", code="not_smaller", output=None)
                    elif info.get("mixed") or info.get("unclassified"):
                        row.update(status="review", code="check_text_layer")
                    elif resume and not record.record(source_hash, output_hash, info, cancel):
                        row.update(status="review", code="unreceipted")
        except _Changed:
            row.update(status="failed", code="changed")
        except FileNotFoundError:
            row.update(status="failed", code="input")
        except InterruptedError:
            row.update(status="cancelled", code="cancelled")
        except BatchError as exc:
            if exc.code == "review":
                row.update(status="review", code=exc.code, output=name)
            elif exc.code == "occupied":
                row.update(status="existing", code=exc.code, output=name)
            else:
                row.update(
                    status="cancelled" if exc.code == "cancelled" else "failed", code=exc.code
                )
        except (OSError, ValueError):
            row.update(status="failed", code="io")
        results.append(row)
        emit(row)
        stopped = row["status"] == "cancelled"
    return results
