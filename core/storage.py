"""New-file publication. Never open a user-selected destination for writing."""

import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import TemporaryDirectory

_RECEIPT = ContextVar("publication_receipt", default=None)


@contextmanager
def publication_receipt(target, cancel, *, allow_unpublished=False):
    """Collect one digest for this command, only after its protected link succeeds."""
    if _RECEIPT.get() is not None:
        raise ValueError("Publication receipts cannot be nested.")
    result = {}
    token = _RECEIPT.set((Path(target).absolute(), cancel, result))
    try:
        yield result
        if not result and not allow_unpublished:
            raise OSError("No publication was confirmed.")
    finally:
        _RECEIPT.reset(token)


def _receipt_digest(file, cancel):
    from hashlib import sha256

    digest = sha256()
    file.seek(0)
    while True:
        if cancel.is_set():
            raise InterruptedError("Publication cancelled.")
        chunk = file.read(1024 * 1024)
        if not chunk:
            return digest.hexdigest()
        digest.update(chunk)


def lock_source(path):
    """Hold a read-sharing handle. Windows can defer mtime changes until close."""
    if os.name != "nt":
        return open(path, "rb")
    import ctypes
    import msvcrt
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    handle = create(str(path), 0x80000000, 1, None, 3, 0, None)
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(w.HANDLE(handle))
        raise
    return os.fdopen(fd, "rb")


def identity(path):
    info = Path(path).stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def publish(filename, *, verify=None):
    """Stage privately on the same volume. Rename without replacing, even in a race."""
    final = Path(filename).absolute()
    if os.path.lexists(final):
        raise FileExistsError("Choose a new filename. Existing files are never replaced.")
    with TemporaryDirectory(dir=final.parent, prefix=".pdf-work-") as folder:
        temp = Path(folder) / ("copy" + final.suffix)
        yield temp
        with temp.open("r+b") as file:
            os.fsync(file.fileno())
        if verify is not None:
            verify()
        if os.name == "nt":
            os.rename(temp, final)
        else:
            os.link(temp, final)


def _protected_staging(directory):
    """Select the hard link path only for local, fixed NTFS volumes."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    root = ctypes.create_unicode_buffer(32768)
    volume = kernel.GetVolumePathNameW
    volume.argtypes = (w.LPCWSTR, w.LPWSTR, w.DWORD)
    volume.restype = w.BOOL
    if not volume(str(directory.resolve(strict=True)), root, len(root)):
        raise ctypes.WinError(ctypes.get_last_error())
    if kernel.GetDriveTypeW(root) != 3:  # DRIVE_FIXED
        return False
    info = kernel.GetVolumeInformationW
    info.argtypes = (w.LPCWSTR, w.LPWSTR, w.DWORD, w.LPVOID, w.LPVOID, w.LPVOID, w.LPWSTR, w.DWORD)
    info.restype = w.BOOL
    kind = ctypes.create_unicode_buffer(64)
    flags = w.DWORD()
    if not info(root, None, 0, None, None, ctypes.byref(flags), kind, len(kind)):
        raise ctypes.WinError(ctypes.get_last_error())
    return kind.value == "NTFS" and bool(flags.value & 0x00400000)  # FILE_SUPPORTS_HARD_LINKS


@contextmanager
def publish_pdf(filename, verify):
    """Preserve the PDF writer's path fallback for unsupported volumes."""
    with _staged(filename, verify, allow_empty=False) as staged:
        yield staged


@contextmanager
def publish_export(filename, verify, *, allow_empty=False):
    """Yield a borrowed binary stream on every volume. Do not reopen by path."""
    with _staged(filename, verify, allow_empty=allow_empty) as staged:
        if isinstance(staged, Path):
            with staged.open("x+b") as stream:
                yield stream
                stream.flush()
                if not allow_empty and not os.fstat(stream.fileno()).st_size:
                    raise OSError("The export contains no data.")
        else:
            yield staged


@contextmanager
def publish_text(filename, verify, *, allow_empty=False):
    """Borrow the descriptor without closing it before the publisher commits."""
    with publish_export(filename, verify, allow_empty=allow_empty) as staged:
        with open(staged.fileno(), "w", encoding="utf-8", newline="\n", closefd=False) as text:
            yield text


@contextmanager
def _staged(filename, verify, *, allow_empty):
    """Yield a seekable protected stream on local NTFS, otherwise a staged path.

    Windows drops the temporary link when the last handle closes, even on
    worker death. Only the checked copy gets a second name. Creating that link
    cannot replace an existing destination. Never retry a failed publication.
    """
    final = Path(filename).absolute()
    receipt = _RECEIPT.get()
    if receipt is not None:
        target, cancel, result = receipt
        if str(target) != str(final) or result:
            raise ValueError("Unexpected publication target.")
    if os.path.lexists(final):
        raise FileExistsError("Choose a new filename. Existing files are never replaced.")
    if not _protected_staging(final.parent):
        if receipt is not None:
            raise OSError("Publication receipts require protected staging.")
        with publish(final, verify=verify) as path:
            yield path
        return
    from contextlib import suppress
    from tempfile import NamedTemporaryFile, mkdtemp

    folder = Path(mkdtemp(dir=final.parent, prefix=".pdf-work-"))
    try:
        with NamedTemporaryFile(dir=folder, suffix=final.suffix, delete_on_close=True) as file:
            yield file
            file.flush()
            os.fsync(file.fileno())
            verify()
            if receipt is not None:
                digest = _receipt_digest(file, cancel)
                # Hashing can take time. Recheck the source and cancellation
                # before the existing held-file and destination checks.
                verify()
                if cancel.is_set():
                    raise InterruptedError("Publication cancelled.")
            held = os.fstat(file.fileno())
            if (not held.st_size and not allow_empty) or not os.path.samestat(
                held, os.lstat(file.name)
            ):
                raise OSError("The temporary file changed before publication.")
            os.link(file.name, final)
            if receipt is not None:
                result["output_sha256"] = digest
    finally:
        # The last open handle owns removal of the staged file. Never recurse
        # into the directory, including after a successful commit.
        with suppress(OSError):
            folder.rmdir()
