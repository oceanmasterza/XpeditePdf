"""Own one Windows kill-on-close job per document worker.

Attach immediately after Process.start(), before publishing the worker or
sending it any document commands. Only the GUI process owns the job handle.
Close after orderly shutdown or on transport loss. Never close it to cancel
ordinary work. Job membership alone grants no sandbox isolation.
"""

import sys
from weakref import finalize

if sys.platform == "win32":
    import ctypes as c
    from ctypes import wintypes as w

    class _BasicLimits(c.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", c.c_longlong),
            ("PerJobUserTimeLimit", c.c_longlong),
            ("LimitFlags", w.DWORD),
            ("MinimumWorkingSetSize", c.c_size_t),
            ("MaximumWorkingSetSize", c.c_size_t),
            ("ActiveProcessLimit", w.DWORD),
            ("Affinity", c.c_size_t),
            ("PriorityClass", w.DWORD),
            ("SchedulingClass", w.DWORD),
        ]

    class _ExtendedLimits(c.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", c.c_ulonglong * 6),  # IO_COUNTERS
            ("ProcessMemoryLimit", c.c_size_t),
            ("JobMemoryLimit", c.c_size_t),
            ("PeakProcessMemoryUsed", c.c_size_t),
            ("PeakJobMemoryUsed", c.c_size_t),
        ]

    _KILL_ON_JOB_CLOSE = 0x2000
    _EXTENDED_LIMIT_INFORMATION = 9
    _kernel = c.WinDLL("kernel32", use_last_error=True)
    _create = _kernel.CreateJobObjectW
    _create.argtypes = (w.LPVOID, w.LPCWSTR)
    _create.restype = w.HANDLE
    _set = _kernel.SetInformationJobObject
    _set.argtypes = (w.HANDLE, c.c_int, c.POINTER(_ExtendedLimits), w.DWORD)
    _set.restype = w.BOOL
    _assign = _kernel.AssignProcessToJobObject
    _assign.argtypes = (w.HANDLE, w.HANDLE)
    _assign.restype = w.BOOL
    _in_job = _kernel.IsProcessInJob
    _in_job.argtypes = (w.HANDLE, w.HANDLE, c.POINTER(w.BOOL))
    _in_job.restype = w.BOOL
    _release = _kernel.CloseHandle
    _release.argtypes = (w.HANDLE,)
    _release.restype = w.BOOL


class WorkerJob:
    """Restrictive Windows hosts can forbid another level of nesting.

    In that case leave the existing job intact and expose the Win32 error in
    restriction. The caller retains its ordinary stop/join/terminate path.
    Other setup errors propagate so that startup can be unwound explicitly.
    """

    def __init__(self, process):
        self.restriction = None
        self._finalizer = None
        if sys.platform != "win32":
            return
        # CPython's spawn backend exposes the actual CreateProcess handle.
        # It belongs to the Process object. Do not reopen a PID or close it.
        child = process.sentinel
        job = _create(None, None)  # Private, unnamed and non-inheritable.
        if not job:
            raise c.WinError(c.get_last_error())
        try:
            limits = _ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
            if not _set(job, _EXTENDED_LIMIT_INFORMATION, c.byref(limits), c.sizeof(limits)):
                raise c.WinError(c.get_last_error())
            if not _assign(job, child):
                error = c.WinError(c.get_last_error())
                inherited = w.BOOL()
                if (
                    error.winerror in (5, 50, 87)  # Access denied, unsupported, invalid parameter
                    and _in_job(child, None, c.byref(inherited))
                    and inherited.value
                    and process.is_alive()
                ):
                    self.restriction = error
                    return
                raise error
            self._finalizer = finalize(self, _release, job)
        finally:
            if self._finalizer is None:
                _release(job)

    def close(self):
        """Release only our own job handle. Repeated calls are harmless."""
        if self._finalizer is not None:
            self._finalizer()
