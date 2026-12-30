"""Read-only Windows x64 working set attribution for one idle process.

Use externally, after timed observations and before closing the app. This
tool reads only resident page metadata and mapped executable names. No app
imports, allocation in the target, working set changes or content capture.
Use psutil RSS for the budget. Resident entry totals can differ slightly.
Shareable pages are not guaranteed shared across processes. Never deduct
them from RSS or infer a proportional set from the ShareCount histogram.

https://learn.microsoft.com/windows/win32/api/psapi/ns-psapi-psapi_working_set_block
https://learn.microsoft.com/windows/win32/api/memoryapi/nf-memoryapi-virtualqueryex
"""

import ctypes as c
import mmap
import os
import time
from collections import Counter, defaultdict
from ctypes import wintypes as w

import psutil

PAGE = mmap.PAGESIZE
if os.name != "nt" or c.sizeof(c.c_void_p) != 8 or PAGE != 4096:
    raise RuntimeError("This diagnostic requires Windows x64 with 4 KiB pages.")


class Region(c.Structure):
    _fields_ = [
        ("base", c.c_size_t),
        ("allocation", c.c_size_t),
        ("allocation_protect", w.DWORD),
        ("partition", w.WORD),
        ("size", c.c_size_t),
        ("state", w.DWORD),
        ("protect", w.DWORD),
        ("kind", w.DWORD),
    ]


kernel = c.WinDLL("kernel32", use_last_error=True)


def api(name, result, *parameters):
    fn = getattr(kernel, name)
    fn.argtypes, fn.restype = parameters, result
    return fn


open_process = api("OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
close = api("CloseHandle", w.BOOL, w.HANDLE)
resident = api("K32QueryWorkingSet", w.BOOL, w.HANDLE, w.LPVOID, w.DWORD)
query = api("VirtualQueryEx", c.c_size_t, w.HANDLE, w.LPCVOID, c.POINTER(Region), c.c_size_t)
filename = api("K32GetMappedFileNameW", w.DWORD, w.HANDLE, w.LPVOID, w.LPWSTR, w.DWORD)
KINDS = {0x20000: "private", 0x40000: "mapped", 0x1000000: "image"}


def entries(handle, rss):
    # PSAPI_WORKING_SET_INFORMATION is one ULONG_PTR count followed by its rows.
    capacity = rss // PAGE + 1024
    for _ in range(4):
        if capacity > 1 << 20:
            raise ValueError("Expected a desktop working set under 4 GiB.")
        data = (c.c_size_t * (capacity + 1))()
        if resident(handle, data, c.sizeof(data)):
            rows = data[1 : data[0] + 1]
            rows.sort()
            return rows
        error = c.get_last_error()
        if error != 24:  # ERROR_BAD_LENGTH
            raise c.WinError(error)
        capacity = max(capacity * 2, data[0] + 1024)
    raise RuntimeError("Working set changing too quickly for one snapshot.")


def module(handle, addr, kind, buffer):
    if kind == "private":
        return "private allocations", "[private]"
    if kind == "unresolved" or not filename(handle, addr, buffer, len(buffer)):
        return kind, f"[unnamed {kind}]"
    path = buffer.value.lower()
    name = path.rsplit("\\", 1)[-1]
    if kind == "mapped":
        # Avoid storing user paths or data filenames.
        suffix = "fonts" if name.endswith((".ttf", ".ttc", ".otf")) else "data"
        return "mapped", f"[mapped {suffix}]"
    if name.startswith(("qt6", "qwindows", "qsvg", "qmodernwindowsstyle")):
        family = "Qt"
    elif name.startswith(("pyside", "shiboken")) or (
        name.startswith("qt") and name.endswith(".pyd")
    ):
        family = "Qt Python bindings"
    elif name.startswith(("python", "vcruntime")) or "\\dlls\\" in path:
        family = "Python and VC runtime"
    elif "mupdf" in name or name.startswith("_fitz"):
        family = "MuPDF"
    elif name in ("reader.exe", "editor.exe"):
        family = "app launcher"
    elif "\\windows\\" in path:
        family = "Windows"
    elif name.endswith(".pyd"):
        family = "other Python extensions"
    else:
        family = "other images"
    return family, name


def mib(value):
    return round(value / 2**20, 4)


def totals(counts):
    return {
        "resident": mib(sum(counts) * PAGE),
        "nonshareable": mib(counts[0] * PAGE),
        "shareable": mib(counts[1] * PAGE),
    }


def classify(handle, rows, top):
    # Resident entries are sorted. Query each continuous allocation region
    # once, and each backing file only once per allocation, never per page.
    by_type, by_group, by_name = (defaultdict(lambda: [0, 0]) for _ in range(3))
    allocations = Counter()
    share_counts = Counter()
    summary = [0, 0]
    region = Region()
    buffer = c.create_unicode_buffer(32768)
    names = {}
    stop = 0
    for flags in rows:
        address = flags & ~4095
        if address >= stop:
            if query(handle, address, c.byref(region), c.sizeof(region)) == c.sizeof(region):
                stop = region.base + region.size
                kind = KINDS.get(region.kind, "unresolved")
                key = kind, region.allocation
            else:
                stop = address + PAGE
                kind = "unresolved"
                key = kind, 0
            if key not in names:
                names[key] = module(handle, address, kind, buffer)
            family, name = names[key]
            bins = summary, by_type[kind], by_group[family], by_name[name]
        # Shared is the *shareable* bit, even if only this process uses a
        # mapped image. ShareCount is a different field and saturates at 7.
        index = (flags >> 8) & 1
        if index:
            share_counts[(flags >> 5) & 7] += 1
        for group in bins:
            group[index] += 1
        if kind in ("private", "mapped"):
            allocations[key] += 1

    def ranked(groups, limit=None):
        items = sorted(groups.items(), key=lambda x: -sum(x[1]))
        return {name: totals(counts) for name, counts in items[:limit]}

    def largest(kind):
        sizes = [mib(n * PAGE) for (k, _), n in allocations.most_common() if k == kind]
        return sizes[:8]

    return {
        "total": totals(summary),
        "by_mapping": ranked(by_type),
        "by_family": ranked(by_group),
        "by_module": ranked(by_name, top),
        "largest_private_allocations": largest("private"),
        "largest_mapped_allocations": largest("mapped"),
        "share_count_histogram_pages": dict(share_counts),
    }


def snapshot(pid, *, top=30):
    """All memory amounts in MiB. Unknown or changing regions stay in totals."""
    start = time.perf_counter()
    process = psutil.Process(pid)
    # PROCESS_QUERY_INFORMATION and PROCESS_VM_READ required by QueryWorkingSet.
    handle = open_process(0x0400 | 0x0010, False, pid)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        before = process.memory_info()
        rows = entries(handle, before.rss)
        breakdown = classify(handle, rows, top)
        after = process.memory_info()
        if not process.is_running():
            raise RuntimeError("Process exited or PID changed during observation.")
    finally:
        close(handle)
    return {
        "pid": pid,
        "units": "MiB",
        "rss_before": mib(before.rss),
        "rss_after": mib(after.rss),
        "private_commit": mib(before.private),
        "observed_pages": len(rows),
        "rss_before_minus_observed": mib(before.rss - len(rows) * PAGE),
        **breakdown,
        "observer_ms": round(1000 * (time.perf_counter() - start), 2),
    }
