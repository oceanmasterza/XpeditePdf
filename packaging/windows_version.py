"""Deterministic private Windows version resources for the three packaged entry points."""

import ctypes
import re
from ctypes import wintypes as w

from PyInstaller.utils.win32 import versioninfo as vi

_APPS = ("Reader", "Editor", "Batch")
_LANG = 0x0409
_UNICODE = 1200
_TABLE = f"{_LANG:04X}{_UNICODE:04X}"


def _fields(name, revision):
    if name not in _APPS or not re.fullmatch(
        r"(?:[0-9a-f]{7,40}(?:-dirty)?|source-tree)", revision
    ):
        raise ValueError("Expected a known application and local build revision.")
    return {
        "ProductName": "XpeditePdf",
        "FileDescription": f"XpeditePdf {name}",
        "OriginalFilename": f"{name}.exe",
        "InternalName": name,
        "FileVersion": revision,
        "ProductVersion": revision,
        "PrivateBuild": f"Private engineering build {revision}",
    }


def resource(name, revision):
    """Pass the structure directly to PyInstaller. No dates or public release numbers."""
    strings = [vi.StringStruct(key, value) for key, value in _fields(name, revision).items()]
    return vi.VSVersionInfo(
        # VS_FF_PRIVATEBUILD. The required numeric versions stay at zero.
        ffi=vi.FixedFileInfo(flags=0x08),
        kids=[
            vi.StringFileInfo([vi.StringTable(_TABLE, strings)]),
            vi.VarFileInfo([vi.VarStruct("Translation", [_LANG, _UNICODE])]),
        ],
    )


def verify(folder, revision):
    """Ask Windows to read each newly built file without running it."""
    api = ctypes.WinDLL("version")
    size = api.GetFileVersionInfoSizeW
    size.argtypes = (w.LPCWSTR, w.LPDWORD)
    size.restype = w.DWORD
    read = api.GetFileVersionInfoW
    read.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID)
    read.restype = w.BOOL
    query = api.VerQueryValueW
    query.argtypes = (w.LPCVOID, w.LPCWSTR, ctypes.POINTER(w.LPVOID), ctypes.POINTER(w.UINT))
    query.restype = w.BOOL
    for name in _APPS:
        path = str(folder / f"{name}.exe")
        length = size(path, None)
        data = ctypes.create_string_buffer(length)
        if not length or not read(path, 0, length, data):
            raise ValueError(f"Missing Windows version resource in {name}.exe.")
        result = w.LPVOID()
        count = w.UINT()
        if (
            not query(data, r"\VarFileInfo\Translation", ctypes.byref(result), ctypes.byref(count))
            or not result.value
            or count.value != 4
            or ctypes.string_at(result, 4) != bytes((w.WORD * 2)(_LANG, _UNICODE))
        ):
            raise ValueError(f"Unexpected version language or code page in {name}.exe.")
        for key, expected in _fields(name, revision).items():
            field = f"\\StringFileInfo\\{_TABLE}\\{key}"
            if (
                not query(data, field, ctypes.byref(result), ctypes.byref(count))
                or not result.value
                or count.value != len(expected) + 1
                or ctypes.wstring_at(result, count.value - 1) != expected
            ):
                raise ValueError(f"Unexpected Windows {key} in {name}.exe.")
