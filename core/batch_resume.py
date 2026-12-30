"""Opt-in per-item receipts. Never open a file named by a receipt."""

import hashlib
import json
import os
import struct
import sys
from pathlib import Path

from .batch_worker import BatchError, _check_recovery
from .recovery import RecoveryError, _dpapi
from .storage import _receipt_digest, publish_export
from .workspace_store import _absolute
from .workspace_store import read_local as _read

_TAG = b"astra.batch.v1\0"
_COUNTS = struct.Struct(">II")
_SIZE = len(_TAG) + hashlib.sha256().digest_size + _COUNTS.size


def _packaged_id(executable):
    # Both hosts share the same embedded document modules. Fingerprint both
    # executables in a fixed order so a CLI watch can reuse an Editor result.
    if executable.name.lower() not in ("batch.exe", "editor.exe") or not _absolute(str(executable)):
        raise ValueError("Use a complete local application folder.")
    with (
        _read(executable.with_name("Batch.exe")) as console,
        _read(executable.with_name("Editor.exe")) as editor,
    ):
        return hashlib.sha256(
            hashlib.file_digest(console, "sha256").digest()
            + hashlib.file_digest(editor, "sha256").digest()
        ).hexdigest()


def engine_id():
    """Bind the packaged worker or the development engine and its model pins."""
    if getattr(sys, "frozen", False):
        return _packaged_id(Path(sys.executable))
    from importlib.metadata import version

    root = Path(__file__).resolve().parent
    # Only the development interpreter needs wheel versions. A literal
    # metadata.version call also bundles the host-specific pip launcher
    # RECORD in frozen builds, even though those never take this branch.
    libraries = {name: version(name) for name in ("pymupdf", "pypdf", "pillow")}
    digest = hashlib.sha256(json.dumps(libraries, sort_keys=True).encode("ascii"))
    for path in sorted(root.rglob("*.py")):
        if path.resolve(strict=True) != path:
            raise ValueError("Unexpected source tree redirect")
        digest.update(path.relative_to(root).as_posix().encode("utf8"))
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _exists(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


class Receipt:
    def __init__(self, source, target, operation, pair, language, engine):
        self.source = source
        self.target = target
        self.operation = operation
        self.path = target.with_name(f".astra-{target.stem}.receipt")
        self.settings = [str(source), str(target), operation, pair, language, engine]

    def _check(self, cancel):
        _check_recovery(self.source, cancel)
        if self.target.suffix == ".pdf":
            _check_recovery(self.target, cancel)

    def _proof(self, source_hash, output_hash):
        # Compare only fixed-size opaque bytes, even for a foreign DPAPI blob.
        data = json.dumps([*self.settings, source_hash, output_hash], ensure_ascii=True)
        return _TAG + hashlib.sha256(data.encode("ascii")).digest()

    def prepare(self, handle, cancel):
        """Return a source digest for a new item or verified prior counts."""
        output = _exists(self.target)
        receipt = _exists(self.path)
        if receipt and not output:
            raise BatchError("orphan")
        if output and not receipt:
            raise BatchError("occupied")
        _check_recovery(self.source, cancel)
        if not output:
            return _receipt_digest(handle, cancel), None
        try:
            with _read(self.path) as token, _read(self.target) as result:
                blob = token.read(4097)
                if not 0 < len(blob) <= 4096:
                    raise BatchError("occupied")
                proof = _dpapi(blob, decrypt=True)
                if len(proof) != _SIZE or not proof.startswith(_TAG):
                    raise BatchError("occupied")
                pages, recognized = _COUNTS.unpack(proof[-_COUNTS.size :])
                if not pages or recognized > pages:
                    raise BatchError("occupied")
                expected = self._proof(
                    _receipt_digest(handle, cancel), _receipt_digest(result, cancel)
                )
                if proof[: -_COUNTS.size] != expected:
                    raise BatchError("occupied")
                self._check(cancel)
                counts = dict(pages=pages)
                if self.operation == "ocr":
                    counts["recognized"] = recognized
                elif self.operation == "compress":
                    counts.update(
                        original=os.fstat(handle.fileno()).st_size,
                        written=os.fstat(result.fileno()).st_size,
                    )
                return None, counts
        except InterruptedError:
            raise
        except (OSError, ValueError, RecoveryError):
            raise BatchError("occupied") from None

    def record(self, source_hash, output_hash, info, cancel):
        """A failure after publication leaves the output intact and unverified."""
        try:
            with _read(self.target) as result:
                if _receipt_digest(result, cancel) != output_hash:
                    return False
                counts = _COUNTS.pack(info["pages"], info.get("recognized", 0))
                proof = _dpapi(self._proof(source_hash, output_hash) + counts)
                with publish_export(self.path, lambda: self._check(cancel)) as f:
                    f.write(proof)
                self._check(None)
                return True
        except (OSError, ValueError, RecoveryError, BatchError):
            return False
