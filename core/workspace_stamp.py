"""Supplement the original four-part identity for explicit Windows workspaces.

ChangeTime is the filesystem's metadata clock in 100 ns Windows units. It can
also change on a rename or an attribute update. This is a conservative signal
for reopening, not a content digest. The recovery identity stays unchanged.
"""

import ctypes
import os
import stat

from .storage import identity, lock_source

if os.name == "nt":
    import msvcrt
    from ctypes import wintypes as w

    _query = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    _query.argtypes = (w.HANDLE, w.INT, w.LPVOID, w.DWORD)
    _query.restype = w.BOOL

_ERROR = "Could not verify this PDF for workspace restoration."


class _BasicInfo(ctypes.Structure):
    # FILE_BASIC_INFO has four signed LARGE_INTEGER fields and a DWORD.
    _fields_ = [
        ("CreationTime", ctypes.c_int64),
        ("LastAccessTime", ctypes.c_int64),
        ("LastWriteTime", ctypes.c_int64),
        ("ChangeTime", ctypes.c_int64),
        ("FileAttributes", ctypes.c_uint32),
    ]


def _times(fd):
    info = _BasicInfo()
    native = msvcrt.get_osfhandle(fd)
    if not _query(native, 0, ctypes.byref(info), ctypes.sizeof(info)):  # FileBasicInfo
        raise OSError(_ERROR)
    if info.ChangeTime <= 0:
        raise OSError(_ERROR)
    return (info.LastWriteTime - 116444736000000000) * 100, info.ChangeTime


def stamp(handle, path):
    """Read a held lock_source file without seeking, closing or reopening it."""
    if os.name != "nt":
        raise OSError(_ERROR)
    try:
        fd = handle.fileno()
        before = _times(fd)
        info = os.fstat(fd)
        current = identity(path)
        if (
            stat.S_ISREG(info.st_mode)
            and info.st_ino
            and current == (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
            and before[0] == info.st_mtime_ns
            and _times(fd) == before
        ):
            return (*current, before[1])
    except (AttributeError, OSError, OverflowError, TypeError, ValueError):
        pass
    raise OSError(_ERROR)


def stamp_at(path):
    """Take a temporary read lock inside the caller's local-path preflight."""
    if os.name != "nt":
        raise OSError(_ERROR)
    try:
        with lock_source(path) as handle:
            return stamp(handle, path)
    except (OSError, OverflowError, TypeError, ValueError):
        pass
    raise OSError(_ERROR)
