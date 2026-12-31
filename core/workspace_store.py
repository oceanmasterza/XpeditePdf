"""One explicit, user-protected Windows workspace. Storage never opens listed PDFs."""

import ctypes
import json
import ntpath
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from functools import wraps
from pathlib import Path
from time import sleep

from .recovery import RecoveryError, _dpapi

SCHEMA = "reader.workspace.v1"
MAX_WINDOWS = 16
MAX_TABS = 128
MAX_JSON = 256 * 1024
_MAX_SLOT = MAX_JSON + 64 * 1024
_INVALID = "This workspace is invalid or unsupported."
_UNAVAILABLE = "This PDF is unavailable for local workspace restoration."
_STORAGE = "Cannot access the saved workspace for this Windows account."
_BUSY = "Another workspace operation may be active. Try again later."
_LIMIT = "This workspace is too large to save."


class WorkspaceError(ValueError):
    """An expected refusal. Messages must be safe to display without paths."""


def _require(ok, message=_INVALID):
    if not ok:
        raise WorkspaceError(message)


def _errors(message):
    """Translate only our own operations. Never surface private OS or payload errors."""

    def protect(operation):
        @wraps(operation)
        def run(*args, **kwargs):
            try:
                return operation(*args, **kwargs)
            except WorkspaceError:
                raise
            except (OSError, ValueError, TypeError, OverflowError, RecursionError, RecoveryError):
                pass
            raise WorkspaceError(message) from None

        return run

    return protect


def _absolute(value):
    if type(value) is not str or len(value) > 1024 or not re.match(r"^[A-Za-z]:\\", value):
        return False
    try:
        if len(value.encode("utf-16-le")) > 2048:
            return False
    except UnicodeEncodeError:
        return False
    return "/" not in value and all(
        part and not part.endswith((" ", ".")) and ":" not in part and not ntpath.isreserved(part)
        for part in value[3:].split("\\")
    )


def allowed_path(value):
    """A lexical check only. Never consult a drive, directory, registry or shell."""
    return _absolute(value) and value.lower().endswith(".pdf")


def _keys(item, names):
    _require(type(item) is dict and item.keys() == set(names.split()))


def _sequence(items, lo, hi):
    _require(type(items) is list and lo <= len(items) <= hi)


def _natural(n, stop):
    _require(type(n) is int and 0 <= n < stop)


def validate_view(tab):
    """Validate one view without any filesystem access, including for missing paths."""
    _keys(tab, "path stamp count index zoom flow anchor")
    _require(allowed_path(tab["path"]))
    _sequence(tab["stamp"], 5, 5)
    _require(type(tab["stamp"][-1]) is int and 0 < tab["stamp"][-1] < 1 << 63)
    for part in tab["stamp"]:
        _natural(part, 1 << 128)
    _natural(tab["count"], 1 << 31)
    _natural(tab["index"], tab["count"])
    _require(type(tab["flow"]) is bool)
    zoom = tab["zoom"]
    _require(type(zoom) in (int, float) and 0.000001 <= zoom <= 6.667)
    _sequence(tab["anchor"], 2, 2)
    for pair in tab["anchor"]:
        _sequence(pair, 2, 2)
        for value in pair:
            _require(type(value) in (int, float) and 0 <= value <= 1)
    return tab


def _encode(snapshot):
    _keys(snapshot, "schema window windows")
    _require(type(snapshot["schema"]) is str and snapshot["schema"] == SCHEMA)
    _sequence(snapshot["windows"], 1, MAX_WINDOWS)
    _natural(snapshot["window"], len(snapshot["windows"]))
    total = 0
    for group in snapshot["windows"]:
        _keys(group, "tab tabs")
        _sequence(group["tabs"], 1, MAX_TABS)
        total += len(group["tabs"])
        _require(total <= MAX_TABS, _LIMIT)
        _natural(group["tab"], len(group["tabs"]))
        for tab in group["tabs"]:
            validate_view(tab)
    payload = json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    data = payload.encode("utf-8")
    _require(len(data) <= MAX_JSON, _LIMIT)
    return data


def validate(snapshot):
    _encode(snapshot)
    return snapshot


def filtered(snapshot, keep):
    """Keep order and duplicate views. Prefer the next survivor, then the preceding."""

    def choose(positions, old):
        return next((i for i, pos in enumerate(positions) if pos >= old), len(positions) - 1)

    survivors, windows = [], []
    for n, group in enumerate(snapshot["windows"]):
        tabs = group["tabs"]
        kept = [i for i, tab in enumerate(tabs) if keep(tab)]
        if kept:
            survivors.append(n)
            windows.append(dict(tab=choose(kept, group["tab"]), tabs=[tabs[i] for i in kept]))
    if not windows:
        return None
    return dict(schema=SCHEMA, windows=windows, window=choose(survivors, snapshot["window"]))


def _pairs(items):
    result = dict(items)
    _require(len(items) == len(result))
    return result


def _decode(blob):
    _require(0 < len(blob) <= _MAX_SLOT)
    raw = _dpapi(blob, decrypt=True)
    _require(0 < len(raw) <= MAX_JSON)
    # Bound nesting before json.loads. Ignore escaped quotes and literal brackets in paths.
    depth, quote, escape = 0, False, False
    for b in raw:
        if escape:
            escape = False
        elif quote and b == 92:
            escape = True
        elif b == 34:
            quote = not quote
        elif not quote:
            depth += int(b in b"[{") - int(b in b"]}")
            _require(0 <= depth <= 8)
    return validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs))


def _volume(path):
    """Reject remote, substituted and unknown drive mappings before pathname I/O."""
    if os.name != "nt":
        raise OSError
    system = ctypes.WinDLL("kernel32", use_last_error=True)
    system.QueryDosDeviceW.argtypes = (w.LPCWSTR, w.LPWSTR, w.DWORD)
    system.QueryDosDeviceW.restype = w.DWORD
    system.GetDriveTypeW.argtypes = (w.LPCWSTR,)
    system.GetDriveTypeW.restype = w.UINT
    target = ctypes.create_unicode_buffer(32768)
    if (
        not system.QueryDosDeviceW(path.drive, target, len(target))
        or not re.fullmatch(r"\\Device\\HarddiskVolume[0-9]+", target.value, re.I)
        or system.GetDriveTypeW(path.anchor) != 3  # DRIVE_FIXED
    ):
        raise OSError
    system.GetFileAttributesW.argtypes = (w.LPCWSTR,)
    system.GetFileAttributesW.restype = w.DWORD
    system.CreateFileW.argtypes = (
        w.LPCWSTR,
        w.DWORD,
        w.DWORD,
        w.LPVOID,
        w.DWORD,
        w.DWORD,
        w.HANDLE,
    )
    system.CreateFileW.restype = w.HANDLE
    system.GetFileInformationByHandleEx.argtypes = (w.HANDLE, w.INT, w.LPVOID, w.DWORD)
    system.GetFileInformationByHandleEx.restype = w.BOOL
    system.CloseHandle.argtypes = (w.HANDLE,)
    system.CloseHandle.restype = w.BOOL
    return system


# FILE_ATTRIBUTE_REPARSE_POINT, OFFLINE, RECALL_ON_OPEN and RECALL_ON_DATA_ACCESS.
_FORBIDDEN = 0x400 | 0x1000 | 0x40000 | 0x400000


def _pin(stack, system, path, *, directory):
    # Decline known placeholders before requesting any data access. Recheck
    # attributes on the handle in case a component changed during the open.
    attributes = system.GetFileAttributesW(str(path))
    if attributes == 0xFFFFFFFF:
        raise ctypes.WinError(ctypes.get_last_error())
    if attributes & _FORBIDDEN:
        raise OSError
    # Open the component itself, without following a reparse point. Withhold
    # delete sharing on every ancestor until the caller owns the source lock.
    flags = 0x00200000 | 0x00100000  # OPEN_REPARSE_POINT | OPEN_NO_RECALL
    if directory:
        flags |= 0x02000000  # BACKUP_SEMANTICS
    # Attribute-only handles do not participate in Windows share checks. Request
    # LIST_DIRECTORY as well to block renames. No directory contents are read.
    access = 0x81 if directory else 0x80000000  # READ_ATTRIBUTES | LIST_DIRECTORY or GENERIC_READ
    handle = system.CreateFileW(str(path), access, 3 if directory else 1, None, 3, flags, None)
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    stack.callback(system.CloseHandle, handle)
    info = (w.DWORD * 2)()  # FileAttributeTagInfo
    if not system.GetFileInformationByHandleEx(handle, 9, info, ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    if info[0] & _FORBIDDEN or bool(info[0] & 0x10) != directory:
        raise OSError


def _parents(stack, path):
    system = _volume(path)
    for parent in reversed(path.parents):
        _pin(stack, system, parent, directory=True)
    return system


def _import_parents(stack, path):
    """Retry brief Windows directory sharing conflicts only before reading any data."""
    for delay in (0.01, 0.03, 0.06, None):
        with ExitStack() as attempt:
            try:
                system = _parents(attempt, path)
            except OSError as exc:
                if exc.winerror != 32 or delay is None:
                    raise
            else:
                stack.enter_context(attempt.pop_all())
                return system
        # Release the entire chain before waiting. Recheck from the volume root.
        sleep(delay)


@_errors(_UNAVAILABLE)
def _open_local(stack, path):
    value = os.fspath(path)
    _require(allowed_path(value), _UNAVAILABLE)
    source = Path(value)
    system = _parents(stack, source)
    _pin(stack, system, source, directory=False)
    return source


@contextmanager
def read_local(path):
    """Pin a local file and its ancestors, refusing redirection and extra links."""
    from .storage import lock_source

    _require(_absolute(str(path)), "Choose a local file.")
    with ExitStack() as stack:
        system = _import_parents(stack, path)
        _pin(stack, system, path, directory=False)
        with lock_source(path) as stream:
            info = os.fstat(stream.fileno())
            if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
                raise OSError
            yield stream


@contextmanager
def hold_local(path):
    """Hold local, non-redirecting ancestors and a readable PDF during the worker open."""
    with ExitStack() as stack:
        yield _open_local(stack, path)


def check_local(path):
    """Preflight only. Repeat hold_local at actual use, including lazy tab activation."""
    with hold_local(path) as source:
        return source


class _Slot:
    def __init__(self, folder, system):
        self._system = system
        self._saved = folder / "saved-v1.bin"
        self._stage = folder / "saving-v1.bin"
        self._active = True

    def _record(self, path):
        _require(self._active, _STORAGE)
        attributes = self._system.GetFileAttributesW(str(path))
        if attributes == 0xFFFFFFFF and ctypes.get_last_error() == 2:  # ERROR_FILE_NOT_FOUND
            return None
        _require(not attributes & _FORBIDDEN, _STORAGE)
        info = path.lstat()
        _require(
            stat.S_ISREG(info.st_mode)
            and not info.st_file_attributes & _FORBIDDEN
            and info.st_nlink == 1,
            _STORAGE,
        )
        return info.st_dev, info.st_ino

    @_errors(_STORAGE)
    def exists(self):
        return any((self._record(self._saved), self._record(self._stage)))

    @_errors("Could not read the saved workspace.")
    def restore(self):
        saved = self._record(self._saved)
        _require(saved, "No saved workspace is available.")
        with ExitStack() as pins:
            _pin(pins, self._system, self._saved, directory=False)
            _require(self._record(self._saved) == saved, _STORAGE)
            with self._saved.open("rb") as source:
                return _decode(source.read(_MAX_SLOT + 1))

    @_errors("Could not save the workspace.")
    def save(self, snapshot):
        previous = self._record(self._saved)
        protected = _dpapi(_encode(snapshot))
        _require(0 < len(protected) <= _MAX_SLOT, _LIMIT)
        if self._record(self._stage):
            self._stage.unlink()
        # Only protected bytes reach the filesystem. A process death before
        # replacement leaves the previous slot readable and the stage inert.
        staged = None
        try:
            with self._stage.open("xb") as stream:
                info = os.fstat(stream.fileno())
                staged = info.st_dev, info.st_ino
                _require(stream.write(protected) == len(protected), _STORAGE)
                stream.flush()
                os.fsync(stream.fileno())
            _require(
                self._record(self._stage) == staged and self._record(self._saved) == previous,
                _STORAGE,
            )
            os.replace(self._stage, self._saved)
        except BaseException:
            if staged and self._record(self._stage) == staged:
                self._stage.unlink()
            raise

    @_errors("Could not forget the saved workspace.")
    def forget(self):
        staged, saved = self._record(self._stage), self._record(self._saved)
        if staged:
            self._stage.unlink()
        if saved:
            self._saved.unlink()


@_errors(_BUSY)
def _lease(stack, folder):
    # CREATE_NEW avoids adopting or deleting a pre-existing file. Windows
    # deletes this lease on last handle close, including abrupt process exit.
    flags = os.O_CREAT | os.O_EXCL | os.O_TEMPORARY | os.O_WRONLY | os.O_BINARY
    fd = os.open(folder / "operation.lock", flags, 0o600)
    stack.callback(os.close, fd)


@_errors(_STORAGE)
def _acquire(stack):
    local = os.environ.get("LOCALAPPDATA")
    _require(_absolute(local), _STORAGE)
    profile = Path(local)
    system = _parents(stack, profile)
    _pin(stack, system, profile, directory=True)
    folder = profile / "PDFToRuleThemAll" / "Workspace"
    for directory in (folder.parent, folder):
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            pass
        _pin(stack, system, directory, directory=True)
    _lease(stack, folder)
    return _Slot(folder, system)


@contextmanager
def exclusive():
    """Hold across one explicit action and its confirmation. Never queue later writes."""
    with ExitStack() as stack:
        slot = _acquire(stack)
        try:
            yield slot
        finally:
            slot._active = False
