"""Read a locked NTFS source or staged output through a pinned MuPDF stream.

Never expose a pointer or library path to document commands. The sole caller is
the document worker. On any mismatch or I/O fault the export must roll back.
"""

import ctypes
import hashlib
import sys
from contextlib import contextmanager
from ctypes import wintypes as w
from functools import cache
from pathlib import Path

import pymupdf as pdf

from .engine import _Document
from .storage import lock_source

ABI = 0x02011C02
ADAPTER = "4da75bf5fe54f96cc48688d867acc068b6732acb0928ad00740f48e7185aab86"
RUNTIME = {
    "mupdfcpp64.dll": "998184dce298f24a4c2b080a9173594c96c6f78796732bdd8e95ca0e557557cb",
    "_mupdf.pyd": "8b0a0a990523eaecf695ec7f9bb5660047b11948649a7e89369141c03dc589d9",
    "_extra.pyd": "43292c50f18dafa1d92dec67e076d2340a361a24e510edb6ccfe8de7364b6b10",
}


class _Address(ctypes.c_void_p):
    @classmethod
    def from_param(cls, value):
        # ctypes also accepts strings as pointers. Require our own integer.
        if type(value) is not int or not 0 <= value < 1 << 64:
            raise TypeError("Expected an internal 64-bit address.")
        return cls(value)


def _check(condition):
    if not condition:
        raise RuntimeError("Cannot verify this PDF export runtime. Check the application build.")


def _check_bytes(path, expected):
    with path.open("rb") as stream:
        _check(hashlib.file_digest(stream, "sha256").hexdigest() == expected)


def _module_path(kernel, handle):
    _check(handle)
    path = ctypes.create_unicode_buffer(32768)
    count = kernel.GetModuleFileNameW(handle, path, len(path))
    _check(0 < count < len(path))
    return Path(path.value).resolve(strict=True)


def _check_runtime():
    _check(sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8)
    _check(pdf.VersionBind == pdf.VersionFitz == pdf.mupdf.FZ_VERSION == "1.28.2")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetModuleHandleW.argtypes = (w.LPCWSTR,)
    kernel.GetModuleHandleW.restype = w.HMODULE
    kernel.GetModuleFileNameW.argtypes = (w.HMODULE, w.LPWSTR, w.DWORD)
    kernel.GetModuleFileNameW.restype = w.DWORD
    directory = Path(pdf.mupdf._mupdf.__file__).resolve(strict=True).parent
    for name, expected in RUNTIME.items():
        path = directory / name
        _check(_module_path(kernel, kernel.GetModuleHandleW(name)) == path)
        _check_bytes(path, expected)
    return kernel, directory


def _bind(kernel, path, expected):
    _check(path == path.resolve(strict=True))
    with lock_source(path) as stream:
        _check(hashlib.file_digest(stream, "sha256").hexdigest() == expected)
        # Search only the specified DLL folder and System32. The exact engine
        # DLL has already been loaded by the Python binding.
        library = ctypes.WinDLL(str(path), winmode=0x900)
        _check(_module_path(kernel, library._handle) == path)
    library.stream_abi.argtypes = ()
    library.stream_abi.restype = w.DWORD
    _check(library.stream_abi() == ABI)
    library.stream_open.argtypes = (_Address, _Address)
    library.stream_open.restype = w.DWORD
    library.stream_open_source.argtypes = (_Address, _Address)
    library.stream_open_source.restype = w.DWORD
    library.stream_status.argtypes = (_Address,)
    library.stream_status.restype = w.DWORD
    library.stream_finish.argtypes = (_Address,)
    library.stream_finish.restype = w.DWORD
    return library


@cache
def _library():
    # Retain callback code for the worker lifetime, including delayed drops.
    kernel, directory = _check_runtime()
    if not getattr(sys, "frozen", False):
        directory = Path(__file__).resolve().parents[1] / ".deps/stage"
    path = directory / "pdfstage.dll"
    if not path.is_file():
        raise RuntimeError("PDF export component missing. Rebuild or reinstall this version.")
    return _bind(kernel, path, ADAPTER)


def require_adapter():
    """Detect missing build inputs before grafting any pages."""
    _library()


@contextmanager
def _cursor(file, *, source=False):
    import msvcrt

    file.flush()
    library = _library()
    stream = pdf.mupdf.FzStream()
    _check(type(stream) is pdf.mupdf.FzStream and stream.thisown and not stream)
    address = int(stream.this)
    _check(address > 0 and address % ctypes.sizeof(ctypes.c_void_p) == 0)
    start = library.stream_open_source if source else library.stream_open
    status = start(address, msvcrt.get_osfhandle(file.fileno()))
    if status:
        raise ctypes.WinError(status)
    cancelled = False
    try:
        _check(stream)
        yield stream
    except InterruptedError:
        cancelled = True
        raise
    finally:
        # Close the independent OS cursor even if a traceback retains this
        # frame. A native decoder can turn I/O errors into apparent EOF.
        status = library.stream_finish(address)
        if status and (source or not cancelled):
            raise ctypes.WinError(status)


def check_source(stream):
    """A decoded page or search can look valid after an underlying read error."""
    _check(type(stream) is pdf.mupdf.FzStream and stream.thisown and stream)
    status = _library().stream_status(int(stream.this))
    if status:
        raise ctypes.WinError(status)


@contextmanager
def reopen(file):
    with _cursor(file) as stream, _Document() as doc:
        try:
            doc.this = pdf.mupdf.fz_open_document_with_stream("pdf", stream)
        except pdf.mupdf.FzErrorBase as exc:
            raise ValueError("Could not reopen the staged PDF.") from exc
        if not doc.is_pdf or doc.needs_pass or doc.is_repaired:
            raise ValueError("Invalid staged PDF.")
        doc.init_doc()
        yield doc
        if doc.is_repaired:
            raise ValueError("The staged PDF needed repair during verification.")
