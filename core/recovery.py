"""Per-user Windows recovery for a single document worker.

Only explicit discard and verified saves should clear a checkpoint. Losing
the process, closing a journal or dismissing a recovery prompt preserves it.
"""

import base64
import ctypes
import hashlib
import json
import os
import re
import tempfile
import uuid
from ctypes import wintypes as w
from io import BytesIO
from pathlib import Path

from .storage import _protected_staging, identity


class RecoveryError(RuntimeError):
    """Recovery could not proceed. Do not commit an unjournalled edit."""


class _Blob(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("data", w.LPVOID)]


def _dpapi(data: bytes, *, decrypt: bool = False) -> bytes:
    """Windows user scope, no prompts, no plaintext temporary file."""
    if not 0 < len(data) <= 0xFFFFFFFF:
        raise RecoveryError("The edit journal exceeds the Windows data size limit.")
    system = ctypes.WinDLL("kernel32", use_last_error=True)
    crypto = ctypes.WinDLL("crypt32", use_last_error=True)
    method = crypto.CryptUnprotectData if decrypt else crypto.CryptProtectData
    method.argtypes = (
        ctypes.POINTER(_Blob),
        ctypes.POINTER(w.LPWSTR) if decrypt else w.LPCWSTR,
        ctypes.POINTER(_Blob),
        w.LPVOID,
        w.LPVOID,
        w.DWORD,
        ctypes.POINTER(_Blob),
    )
    method.restype = w.BOOL
    system.LocalFree.argtypes = (w.HLOCAL,)
    system.LocalFree.restype = w.HLOCAL
    source = _Blob(len(data), ctypes.cast(ctypes.c_char_p(data), w.LPVOID))
    output = _Blob()
    ui_forbidden = 1
    if not method(ctypes.byref(source), None, None, None, None, ui_forbidden, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        if decrypt:
            ctypes.memset(output.data, 0, output.size)
        system.LocalFree(output.data)


def _lease(path: Path):
    """Acquire an exclusive, delete-on-close handle. A crashed owner releases it."""
    import msvcrt

    if path.is_symlink() or path.is_junction():
        raise RecoveryError("A recovery lock cannot redirect to a different location.")
    system = ctypes.WinDLL("kernel32", use_last_error=True)
    create = system.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    read_write = 0xC0000000
    open_always = 4
    delete_on_close = 0x04000000
    open_reparse_point = 0x00200000
    handle = create(
        str(path), read_write, 0, None, open_always, delete_on_close | open_reparse_point, None
    )
    if handle == w.HANDLE(-1).value:
        error = ctypes.get_last_error()
        if error == 32:  # ERROR_SHARING_VIOLATION
            return None
        raise ctypes.WinError(error)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_RDWR)
    except Exception:
        system.CloseHandle(w.HANDLE(handle))
        raise
    return os.fdopen(fd, "r+b")


def _guard(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Edit cancelled before recovery checkpoint.")


def _atomic_write(destination: Path, payload, cancel):
    # Let Windows reclaim a partial stream even if the worker dies during a
    # large write or flush. Only publish a second name after the final guard.
    _guard(cancel)
    protected = _protected_staging(destination.parent)
    staged = tempfile.NamedTemporaryFile(
        dir=destination.parent, prefix=".checkpoint-", suffix=".tmp", delete=protected
    )
    pending = None if protected else Path(staged.name)
    try:
        with staged:
            chunks = (payload,) if isinstance(payload, bytes) else payload
            # A protected manifest can arrive as one large byte string, even
            # when its associated images are already streamed.
            limit = 1024 * 1024
            for chunk in chunks:
                view = memoryview(chunk)
                for offset in range(0, len(view), limit):
                    _guard(cancel)
                    block = view[offset : offset + limit]
                    if staged.write(block) != len(block):
                        raise OSError("Incomplete recovery checkpoint.")
                _guard(cancel)
            staged.flush()
            _guard(cancel)
            os.fsync(staged.fileno())
            _guard(cancel)
            if protected:
                held = os.fstat(staged.fileno())
                if not os.path.samestat(held, os.lstat(staged.name)):
                    raise OSError("Recovery staging file changed.")
                link = destination.with_name(f".checkpoint-{uuid.uuid4().hex}.tmp")
                os.link(staged.name, link)
                pending = link
        _guard(cancel)
        os.replace(pending, destination)
    except BaseException:
        if pending is not None:
            pending.unlink(missing_ok=True)
        raise


def _ops(past, *, decode: bool, media=None, cancel=None):
    if not isinstance(past, list) or not past:
        raise ValueError("Missing edit history")
    result = []
    for index, record in enumerate(past):
        if index % 256 == 0:
            _guard(cancel)
        if not isinstance(record, dict) or type(record.get("page")) is not int:
            raise ValueError("Invalid edit record")
        op = record.copy()
        if op["page"] < 0 or op["kind"] not in (
            "rotate",
            "highlight",
            "markup",
            "note",
            "freehand",
            "comment",
            "remove_mark",
            "delete",
            "move",
            "reverse",
            "reorder",
            "number_pages",
            "duplicate",
            "append",
            "insert_pdf",
            "image",
            "table_row",
            "edit_link",
            "image_paint",
            "crop_image",
            "background",
            "visibility",
            "vector",
            "crop_page",
            "resize_page",
            "deskew",
            "replace",
            "ocr",
            "ocr_range",
            "correct_ocr",
        ):
            raise ValueError("Unsupported edit")
        if op["kind"] == "ocr":
            from .ocr.word_store import convert

            op = convert([op], media, decode)[0]
        if op["kind"] == "ocr_range":
            from .ocr.batch import validate
            from .ocr.word_store import convert

            if not decode:
                validate(op)
            op["layers"] = convert(op["layers"], media, decode)
            if decode:
                validate(op)
        if op["kind"] == "correct_ocr":
            from .ocr.history import check_changes

            check_changes(op["changes"])
        if op["kind"] == "freehand":
            from .freehand import validate

            validate(op)
        if op["kind"] == "note":
            from .sticky import validate

            validate(op)
        if op["kind"] == "number_pages":
            from .number_options import validate

            validate(op)
        if op["kind"] == "reorder":
            from .reorder import validate

            validate(op)
        if op["kind"] == "reverse":
            from .reverse import validate

            validate(op)
        if op["kind"] == "deskew":
            from .deskew import validate

            validate(op)
        if op["kind"] == "resize_page":
            from .page_resize import validate

            validate(op)
        if op["kind"] == "crop_page":
            from .page_crop import validate

            validate(op)
        if op["kind"] == "background":
            from .background import validate

            validate(op)
        if op["kind"] == "visibility":
            from .visibility import validate

            validate(op)
        if op["kind"] == "vector":
            from .vectors import validate

            validate(op)
        if op["kind"] == "table_row":
            from .table_row import validate

            validate(op)
        if op["kind"] == "edit_link":
            from .edit_link import validate

            validate(op)
        if op["kind"] == "image_paint":
            from .image_paint import validate

            validate(op)
        if op["kind"] == "crop_image":
            from .crop import validate

            validate(op)
        if op["kind"] == "image":
            from .history_media import Image

            value = op["image"]
            if decode:
                if type(value) is int and media is not None:
                    if not 0 <= value < len(media):
                        raise ValueError("Invalid image reference.")
                    op["image"] = media[value]
                else:
                    op["image"] = base64.b64decode(value, validate=True)
            elif isinstance(value, Image) and media is not None:
                op["image"] = media.setdefault(value, len(media))
            else:
                op["image"] = base64.b64encode(value).decode("ascii")
        if op["kind"] == "insert_pdf":
            from .insertion import validate

            validate(op)
        if op["kind"] in ("append", "insert_pdf"):
            if len(op["stamp"]) != 4 or not all(type(x) is int for x in op["stamp"]):
                raise ValueError("Invalid document identity")
            op["path"] = os.fspath(op["path"])
            op["stamp"] = tuple(op["stamp"])
        result.append(op)
    return result


def _history_digest(records, cancel=None, *, output=None) -> str:
    """Additional corruption check inside the user-protected envelope."""
    digest = hashlib.sha256()
    # Keep the exact v1 byte stream, including one newline per record.
    encode = json.JSONEncoder(sort_keys=True, allow_nan=False, separators=(",", ":")).encode
    for index, record in enumerate(records):
        if index % 256 == 0:
            _guard(cancel)
        encoded = encode(record).encode()
        digest.update(encoded)
        digest.update(b"\n")
        if output is not None:
            if index:
                output.write(b",")
            output.write(encoded)
    return digest.hexdigest()


def _manifest(metadata, records, cancel):
    """Write the same canonical records used by the v1 digest exactly once."""
    _guard(cancel)
    prefix = json.dumps(metadata, allow_nan=False, separators=(",", ":")).encode()
    with BytesIO() as output:
        output.write(prefix[:-1])
        if metadata:
            output.write(b",")
        output.write(b'"past":[')
        checksum = _history_digest(records, cancel, output=output)
        _guard(cancel)
        output.write(b'],"history_sha256":"' + checksum.encode("ascii") + b'"}')
        return output.getvalue()


def _read_manifest(stream, length, cancel):
    """Bound each disk read and stop before decryption if cancelled."""
    with BytesIO() as protected:
        while length:
            _guard(cancel)
            block = stream.read(min(length, 1024 * 1024))
            if not block:
                raise ValueError("Incomplete recovery header.")
            protected.write(block)
            length -= len(block)
        _guard(cancel)
        plaintext = _dpapi(protected.getvalue(), decrypt=True)
    _guard(cancel)
    return json.loads(plaintext)


class Journal:
    """Single-owner, single-threaded journal. Construction never touches the disk."""

    def __init__(self, source: str | Path, stamp: tuple[int, int, int, int]):
        self._source = Path(source).absolute()
        self._name = os.path.normcase(self._source)
        self._stamp = tuple(stamp)
        self._prefix = hashlib.sha256(self._name.encode("utf-8")).hexdigest()[:32]
        self._version = hashlib.sha256(json.dumps(self._stamp).encode()).hexdigest()[:32]
        self._owner = None
        self._file = None

    @staticmethod
    def _directory():
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        if os.name != "nt" or not local.is_absolute() or local.drive.startswith("\\\\"):
            raise RecoveryError("A local Windows profile is required for edit recovery.")
        folder = local / "PDFToRuleThemAll" / "Recovery"
        for parent in (folder.parent, folder):
            if parent.is_symlink() or parent.is_junction():
                raise RecoveryError("The recovery directory must not redirect to another location.")
        return folder

    def _path(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token):
            raise RecoveryError("Invalid recovery identifier.")
        return self._directory() / f"{self._prefix}-{self._version}-{token}.dpapi"

    def _binding(self, token):
        return dict(format=1, id=token, source=self._name, stamp=list(self._stamp))

    def _unchanged(self):
        if identity(self._source) != self._stamp:
            raise RecoveryError("The source changed. Recovery cannot safely continue.")

    def scan(self) -> list[dict]:
        """List abandoned checkpoints only. The newest is first. Never decrypt here."""
        found = []
        try:
            folder = self._directory()
            if not folder.exists():
                return []
            pattern = re.compile(self._prefix + r"-([0-9a-f]{32})-([0-9a-f]{32})\.dpapi")
            for path in folder.iterdir():
                match = pattern.fullmatch(path.name)
                if not match or path.is_symlink():
                    continue
                lease = _lease(path.with_suffix(".lock"))
                if lease is None:
                    continue
                with lease:
                    try:
                        modified = path.stat().st_mtime_ns
                    except FileNotFoundError:
                        continue
                    found.append(
                        dict(id=match[2], modified_ns=modified, changed=match[1] != self._version)
                    )
        except OSError as exc:
            raise RecoveryError("Could not check for interrupted edits.") from exc
        return sorted(found, key=lambda item: item["modified_ns"], reverse=True)

    def _read_header(self, stream, token):
        """Ordinary crash checkpoints start directly with their payload."""

    def _commit(self, token, protected, cancel):
        _atomic_write(self._file, protected, cancel)

    def claim(self, token: str, *, store=None, cancel=None) -> list[dict]:
        """Acquire and read an abandoned journal. Close on failed replay to preserve it."""
        if self._owner:
            raise RecoveryError("Finish the current edits before restoring another session.")
        path = self._path(token)
        try:
            self._unchanged()
            lease = _lease(path.with_suffix(".lock"))
            if lease is None:
                raise RecoveryError("Another window is already using this recovery file.")
            try:
                from .history_media import MAGIC, load

                if path.is_symlink() or not path.is_file():
                    raise ValueError("Invalid journal file")
                with path.open("rb") as stream:
                    size = os.fstat(stream.fileno()).st_size
                    self._read_header(stream, token)
                    start = stream.tell()
                    sliced = stream.read(len(MAGIC)) == MAGIC
                    if sliced:
                        length = int.from_bytes(stream.read(4), "big")
                        if not 0 < length < size - stream.tell():
                            raise ValueError("Invalid recovery header.")
                    else:
                        stream.seek(start)
                        length = size - start
                    if not 0 < length <= 0xFFFFFFFF:
                        raise ValueError("Invalid journal file")
                    _guard(cancel)
                    payload = _read_manifest(stream, length, cancel)
                    past = payload.pop("past")
                    if payload.pop("history_sha256") != _history_digest(past, cancel):
                        raise ValueError("Damaged history")
                    binding = self._binding(token)
                    records = None
                    if sliced:
                        binding["format"] = 3 if payload.get("format") == 3 else 2
                        records = payload.pop("images")
                    if payload != binding:
                        raise ValueError("Journal binding mismatch")
                    images = load(stream, records, store, cancel) if sliced else None
                    restored = _ops(past, decode=True, media=images, cancel=cancel)
                self._unchanged()
            except BaseException:
                lease.close()
                raise
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError) as exc:
            if isinstance(exc, InterruptedError):
                raise
            raise RecoveryError(
                "Could not read this recovery file. It has been preserved."
            ) from exc
        self._owner, self._file = lease, path
        return restored

    def write(self, past: list[dict], cancel=None):
        """Checkpoint before committing edits. Fail closed if protection or storage fails."""
        _guard(cancel)
        if not past:
            self.clear()
            return
        try:
            self._unchanged()
            if self._owner is None:
                path = self._path(uuid.uuid4().hex)
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                lease = _lease(path.with_suffix(".lock"))
                if lease is None or path.exists():
                    if lease is not None:
                        lease.close()
                    raise RecoveryError("A recovery file already uses this identifier.")
                self._owner, self._file = lease, path
            token = self._file.stem.rsplit("-", 1)[1]
            payload = self._binding(token)
            images = {}
            records = _ops(past, decode=False, media=images, cancel=cancel)
            if images:
                payload["format"] = (
                    3
                    if any(
                        (op["kind"] == "ocr" and type(op["words"]) is int)
                        or (
                            op["kind"] == "ocr_range"
                            and any(type(layer["words"]) is int for layer in op["layers"])
                        )
                        for op in records
                    )
                    else 2
                )
                payload["images"] = [
                    [image.size, image.digest, image.protected_digest] for image in images
                ]
            plaintext = _manifest(payload, records, cancel)
            _guard(cancel)
            protected = _dpapi(plaintext)
            _guard(cancel)
            self._unchanged()
            if images:
                from .history_media import encode

                protected = encode(protected, images, cancel)
            self._commit(token, protected, cancel)
        except InterruptedError:
            raise
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            raise RecoveryError(
                "Could not protect the edits. Check your Windows profile and free disk space."
            ) from exc

    def clear(self):
        """Remove only this owner's checkpoint. A failed removal retains ownership."""
        if self._owner:
            try:
                self._file.unlink(missing_ok=True)
            except OSError as exc:
                raise RecoveryError("Could not remove this session's recovery file.") from exc
            self.close()

    def close(self):
        """Release ownership without deleting anything. This object can be reused."""
        if self._owner:
            self._owner.close()
            self._owner = self._file = None
