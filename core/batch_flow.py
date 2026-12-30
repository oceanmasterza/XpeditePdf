"""Local, declarative PDF workflows. A rule contains no executable paths or commands."""

import hashlib
import json
import time
from contextlib import ExitStack
from threading import Event

from .batch import MAX_FILES, _execute, _options, _path
from .batch_resume import Receipt, _read, engine_id
from .batch_worker import BatchError, _check_recovery
from .storage import _protected_staging, _receipt_digest, lock_source, publish_export
from .workspace_stamp import stamp, stamp_at
from .workspace_store import _absolute, _parents, hold_local

_LIMIT = 64 * 1024
_ORDER = {"ocr": 0, "compress": 1, "text": 2, "translate": 2, "json": 3, "words": 4, "xml": 5}


def _require(value):
    if not value:
        raise ValueError("Check workflow rules, language settings and step order.")


def validate_flow(workflow):
    """Snapshot only the supported fields. Reject ambiguous or executable settings."""
    _require(type(workflow) is dict and set(workflow) == {"version", "rules", "language", "pair"})
    _require(type(workflow["version"]) is int and workflow["version"] == 1)
    language, pair = workflow["language"], workflow["pair"]
    _require(type(language) is str and type(pair) is str)
    _options("ocr", "en-es", language)
    _options("translate", pair, "eng")
    rules = workflow["rules"]
    _require(type(rules) is list and 1 <= len(rules) <= 16)
    clean = []
    for index, rule in enumerate(rules):
        _require(type(rule) is dict and set(rule) == {"prefix", "min_bytes", "max_bytes", "steps"})
        prefix, low, high, steps = (rule[k] for k in ("prefix", "min_bytes", "max_bytes", "steps"))
        _require(type(prefix) is str and len(prefix.encode("utf-16-le")) <= 510)
        _require(all(c >= " " and c not in '<>:"/\\|?*' for c in prefix))
        _require(all(type(n) is int and 0 <= n < 2**63 for n in (low, high)))
        _require((high == 0 or low <= high) and (prefix or low or high or index == len(rules) - 1))
        _require(type(steps) is list and 1 <= len(steps) <= len(_ORDER))
        _require(all(type(step) is str and step in _ORDER for step in steps))
        _require(len(set(steps)) == len(steps) and sorted(steps, key=_ORDER.get) == steps)
        clean.append(dict(prefix=prefix, min_bytes=low, max_bytes=high, steps=list(steps)))
    return dict(version=1, language=language, pair=pair, rules=clean)


def _unique(items):
    result = dict(items)
    _require(len(result) == len(items))
    return result


def _file(path):
    target = _path(path)
    _require(_absolute(str(target)) and target.suffix.lower() == ".json")
    return target


def load_flow(path):
    with _read(_file(path)) as stream:
        raw = stream.read(_LIMIT + 1)
    _require(len(raw) <= _LIMIT)
    try:
        return validate_flow(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique))
    except RecursionError:
        raise ValueError("Workflow is too deeply nested.") from None


def save_flow(path, workflow):
    target = _file(path)
    raw = (json.dumps(validate_flow(workflow), ensure_ascii=False, indent=2) + "\n").encode()
    _require(len(raw) <= _LIMIT)
    with ExitStack() as stack:
        _parents(stack, target)
        _require(_protected_staging(target.parent))
        with publish_export(target, lambda: None) as stream:
            stream.write(raw)


def _match(path, size, rules):
    for i, rule in enumerate(rules, 1):
        if (
            path.name.casefold().startswith(rule["prefix"].casefold())
            and size >= rule["min_bytes"]
            and (not rule["max_bytes"] or size <= rule["max_bytes"])
        ):
            return i, rule["steps"]
    return None, []


def _process(row, item, root, flow, engine, cancel, pause, emit):
    if item is None:
        row.update(status="failed", code="input")
        return
    source, expected = item
    with ExitStack() as held:
        held.enter_context(hold_local(source))
        handle = held.enter_context(lock_source(source))
        if stamp(handle, source) != expected:
            row.update(status="failed", code="changed")
            return
        number, steps = _match(source, expected[2], flow["rules"])
        if not steps:
            row.update(status="skipped", code="no_rule")
            return
        row["rule"] = number
        _check_recovery(source, cancel)
        # Name by input version and plan so that new arrivals cannot renumber
        # earlier outputs. Every actual reuse still needs a matching receipt.
        key = json.dumps(
            [str(source), _receipt_digest(handle, cancel), flow, engine], sort_keys=True
        )
        folder = root / ("job-" + hashlib.sha256(key.encode()).hexdigest()[:32])
        _require(_absolute(str(folder / ".astra-000001-translate.receipt")))
        try:
            folder.mkdir()
        except FileExistsError:
            pass
        _parents(held, folder / "result")
        current = source
        for step in steps:
            if cancel.is_set():
                raise InterruptedError
            _check_recovery(source, cancel)
            pair = flow["pair"] if step == "translate" else "en-es"
            language = flow["language"] if step == "ocr" else "eng"

            def update(event, action=step):
                if event["status"] in ("running", "paused"):
                    emit(dict(event, index=row["index"], step=action, rule=number))

            [result] = _execute(
                [current],
                folder,
                step,
                pair=pair,
                language=language,
                resume=True,
                cancel=cancel,
                pause=pause,
                progress=update,
                engine=engine,
            )
            name = result["output"]
            result.pop("index")
            result["step"] = step
            if name:
                result["output"] = str(folder.relative_to(root) / name)
            row["steps"].append(result)
            row.update(
                step=step, status=result["status"], code=result["code"], output=result["output"]
            )
            if result["status"] == "unchanged":
                continue
            if result["status"] not in ("completed", "verified"):
                return
            if step in ("ocr", "compress") and step != steps[-1]:
                # Do not let a file substituted after publication become input.
                # Pin the result before rechecking its receipt and keep that
                # lock while all downstream operations read it.
                target = folder / name
                held.enter_context(hold_local(target))
                record = Receipt(current, target, step, pair, language, engine)
                with lock_source(current) as original:
                    _, prior = record.prepare(original, cancel)
                if prior is None:
                    raise BatchError("unconfirmed")
                current = target
        _check_recovery(source)
        saved = [s for s in row["steps"] if s["status"] in ("completed", "verified")]
        if saved:
            status = "completed" if any(s["status"] == "completed" for s in saved) else "verified"
            row.update(status=status, code="ok", output=saved[-1]["output"], step=saved[-1]["step"])


def run_flow(sources, output_dir, workflow, *, cancel=None, pause=None, progress=None):
    """Process a frozen list, routing each PDF through its first matching rule."""
    flow = validate_flow(workflow)
    _require(isinstance(sources, (list, tuple)) and 1 <= len(sources) <= MAX_FILES)
    inputs = tuple(sources)
    root = _path(output_dir)
    _require(_absolute(str(root / "result")))
    cancel = Event() if cancel is None else cancel
    emit = progress if progress is not None else lambda event: None
    rows = []
    with ExitStack() as held:
        _parents(held, root / "result")
        _require(_protected_staging(root))
        engine = None if cancel.is_set() else engine_id()
        queue = []
        seen = set()
        for source in inputs:
            if cancel.is_set():
                break
            try:
                with hold_local(_path(source)) as path:
                    expected = stamp_at(path)
                    if expected[:2] in seen:
                        queue.append(None)
                    else:
                        queue.append((path, expected))
                        seen.add(expected[:2])
            except (TypeError, OSError, ValueError):
                queue.append(None)
        stopped = len(queue) != len(inputs)
        for index in range(1, len(inputs) + 1):
            row = dict(index=index, status="pending", code="not_started", output=None, steps=[])
            if not stopped and not cancel.is_set() and pause is not None and pause.is_set():
                emit(dict(index=index, status="paused"))
                while not cancel.is_set() and pause.is_set():
                    time.sleep(0.1)
            if not stopped and not cancel.is_set():
                try:
                    _process(row, queue[index - 1], root, flow, engine, cancel, pause, emit)
                except InterruptedError:
                    row.update(status="cancelled", code="cancelled")
                except (BatchError, OSError, ValueError) as exc:
                    code = exc.code if isinstance(exc, BatchError) else "io"
                    status = (
                        "cancelled"
                        if code == "cancelled"
                        else "review"
                        if row["steps"]
                        else "failed"
                    )
                    row.update(status=status, code=code)
            stopped = stopped or row["status"] in ("pending", "cancelled")
            rows.append(row)
            emit(dict(row, steps=[s.copy() for s in row["steps"]]))
    return rows
