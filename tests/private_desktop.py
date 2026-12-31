"""Isolate native Windows checks on a temporary desktop that is never switched to."""

import ctypes as c
import os
import subprocess
import sys
from contextlib import contextmanager
from ctypes import wintypes as w
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4


class _Startup(c.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("lpReserved", w.LPWSTR),
        ("lpDesktop", w.LPWSTR),
        ("lpTitle", w.LPWSTR),
        *((name, w.DWORD) for name in ("x", "y", "cx", "cy", "cols", "rows", "fill", "flags")),
        ("show", w.WORD),
        ("reserved", w.WORD),
        ("data", w.LPVOID),
        ("stdin", w.HANDLE),
        ("stdout", w.HANDLE),
        ("stderr", w.HANDLE),
    ]


class _Process(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


def _drain(api, job):
    class Accounting(c.Structure):
        _fields_ = [
            ("times", c.c_int64 * 4),
            ("faults", w.DWORD),
            ("total", w.DWORD),
            ("active", w.DWORD),
            ("terminated", w.DWORD),
        ]

    query = _function(
        api, "QueryInformationJobObject", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD, w.LPVOID
    )
    counts = Accounting()
    end = monotonic() + 5
    while True:
        _check(query(job, 1, c.byref(counts), c.sizeof(counts), None))
        if not counts.active:
            print(f"All {counts.total} job processes exited", flush=True)
            return
        if monotonic() >= end:
            raise RuntimeError(f"{counts.active} test processes still running")
        sleep(0.05)


def verify_runner():
    expected = os.getenv("ASTRA_CHECK_DESKTOP")
    if expected and (not expected.startswith("AstraCheck") or current() != expected):
        raise RuntimeError("Refusing to launch on an unexpected desktop")


def launch(name, command, timeout):
    from core import windows_job as jobs

    api = c.WinDLL("kernel32", use_last_error=True)
    create = _function(
        api,
        "CreateProcessW",
        w.BOOL,
        w.LPCWSTR,
        w.LPWSTR,
        w.LPVOID,
        w.LPVOID,
        w.BOOL,
        w.DWORD,
        w.LPVOID,
        w.LPCWSTR,
        c.POINTER(_Startup),
        c.POINTER(_Process),
    )
    close = _function(api, "CloseHandle", w.BOOL, w.HANDLE)
    si = _Startup(cb=c.sizeof(_Startup), lpDesktop=name)
    pi = _Process()
    args = c.create_unicode_buffer(subprocess.list2cmdline(command))
    _check(
        create(
            command[0],
            args,
            None,
            None,
            False,
            subprocess.CREATE_NO_WINDOW | 4,
            None,
            None,
            c.byref(si),
            c.byref(pi),
        )
    )
    assigned = False
    job = None
    try:
        job = _check(jobs._create(None, None))
        limits = jobs._ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = jobs._KILL_ON_JOB_CLOSE
        _check(jobs._set(job, jobs._EXTENDED_LIMIT_INFORMATION, c.byref(limits), c.sizeof(limits)))
        _check(jobs._assign(job, pi.process))
        assigned = True
        resume = _function(api, "ResumeThread", w.DWORD, w.HANDLE)
        if resume(pi.thread) != 1:
            raise RuntimeError("Could not start isolated checks")
        wait = _function(api, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
        if wait(pi.process, timeout * 1000):
            raise TimeoutError("Private desktop probe")
        code = w.DWORD()
        _check(
            _function(api, "GetExitCodeProcess", w.BOOL, w.HANDLE, c.POINTER(w.DWORD))(
                pi.process, c.byref(code)
            )
        )
        _drain(api, job)
        return code.value
    except BaseException:
        if assigned:
            _check(_function(api, "TerminateJobObject", w.BOOL, w.HANDLE, w.UINT)(job, 1))
            _drain(api, job)
        else:
            _function(api, "TerminateProcess", w.BOOL, w.HANDLE, w.UINT)(pi.process, 1)
        raise
    finally:
        if job:
            close(job)
        close(pi.thread)
        close(pi.process)


def _function(lib, name, result, *arguments):
    func = getattr(lib, name)
    func.argtypes = arguments
    func.restype = result
    return func


def _check(value):
    if not value:
        raise c.WinError(c.get_last_error())
    return value


def _windows():
    return c.WinDLL("user32", use_last_error=True)


def current():
    api = _windows()
    tid = _function(c.WinDLL("kernel32"), "GetCurrentThreadId", w.DWORD)()
    handle = _function(api, "GetThreadDesktop", w.HANDLE, w.DWORD)(tid)
    name = c.create_unicode_buffer(256)
    query = _function(
        api, "GetUserObjectInformationW", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD, w.LPVOID
    )
    _check(query(_check(handle), 2, name, c.sizeof(name), None))
    return name.value


def confirm_window(expected, process):
    """Require the real process window on this isolated desktop before driving it."""

    if not expected.startswith("AstraCheck") or current() != expected:
        raise RuntimeError("Test runner left its isolated desktop")
    api = _windows()
    tid = _function(c.WinDLL("kernel32"), "GetCurrentThreadId", w.DWORD)()
    handle = _check(_function(api, "GetThreadDesktop", w.HANDLE, w.DWORD)(tid))
    owner = _function(api, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
    visible = _function(api, "IsWindowVisible", w.BOOL, w.HWND)
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    windows = _function(api, "EnumDesktopWindows", w.BOOL, w.HANDLE, callback, w.LPARAM)
    found = False

    @callback
    def inspect(hwnd, unused):
        nonlocal found
        pid = w.DWORD()
        if owner(hwnd, c.byref(pid)) and pid.value == process.pid and visible(hwnd):
            found = True
        return True

    deadline = monotonic() + 15
    while process.is_running() and monotonic() < deadline:
        _check(windows(handle, inspect, 0))
        if found:
            print("Confirmed application window on isolated desktop", flush=True)
            return
        sleep(0.05)
    raise RuntimeError("No application window on isolated desktop")


_RUNNER_NAME = r"Local\XpeditePdf.PrivateDesktopRunner"


@contextmanager
def _single_runner():
    """Only one controller per Windows session, even across archived checkouts."""
    api = c.WinDLL("kernel32", use_last_error=True)
    create = _function(api, "CreateMutexW", w.HANDLE, w.LPVOID, w.BOOL, w.LPCWSTR)
    close = _function(api, "CloseHandle", w.BOOL, w.HANDLE)
    # Keep the name alive without acquiring ownership. Windows releases the
    # non-inherited handle even when a controller terminates unexpectedly.
    c.set_last_error(0)
    handle = _check(create(None, False, _RUNNER_NAME))
    try:
        if c.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            raise RuntimeError("Another private desktop check is running in this session")
        yield
    finally:
        _check(close(handle))


@contextmanager
def isolated():
    """Use one new desktop named explicitly in STARTUPINFO. No desktop switch."""
    api = _windows()
    create = _function(
        api, "CreateDesktopW", w.HANDLE, w.LPCWSTR, w.LPCWSTR, w.LPVOID, w.DWORD, w.DWORD, w.LPVOID
    )
    close = _function(api, "CloseDesktop", w.BOOL, w.HANDLE)
    name = "AstraCheck" + uuid4().hex
    original = current()
    # Read objects, create windows and menus, enumerate and write objects.
    handle = _check(create(name, None, None, 0, 0xC7, None))
    try:
        if current() != original:
            raise RuntimeError("Unexpected parent desktop assignment")
        yield name
    finally:
        _check(close(handle))


def workflow(args):
    if args[:1] in (
        ["--page-links-only"],
        ["--tab-memory"],
        ["--tab-scan"],
        ["--tab-portfolio"],
        ["--tab-ocr-only"],
        ["--form-handoff-only"],
        ["--form-json-only"],
        ["--editor-json-only"],
        ["--help-only"],
        ["--measure-only"],
        ["--dimensions-only"],
        ["--layout-only"],
        ["--installed-layout"],
        ["--signature-only"],
        ["--installed-signature"],
        ["--stacking-only"],
        ["--installed-stacking"],
        ["--vectors-only"],
        ["--installed-vectors"],
        ["--typography-only"],
        ["--installed-typography"],
        ["--installed-dimensions"],
        ["--installed-review"],
    ):
        import re

        if len(args) != 2 or not re.fullmatch(r"[0-9a-f]{7,40}", args[1]):
            raise ValueError("Choose one packaged revision.")
        bundle = f"dist/{args[1]}/XpeditePdf"
        if args[0] == "--tab-memory":
            return ["-m", "tests.frozen_tab_ocr", "--bundle", bundle, "--memory"], 240
        if args[0] == "--tab-portfolio":
            return ["-m", "tests.frozen_tab_ocr", "--bundle", bundle, "--portfolio"], 360
        if args[0] == "--tab-scan":
            return ["-m", "tests.frozen_tab_ocr", "--bundle", bundle, "--scan-memory"], 300
        if args[0] == "--tab-ocr-only":
            return ["-m", "tests.frozen_tab_ocr", "--bundle", bundle, "--compare-environment"], 480
        if args[0] == "--layout-only":
            return ["-m", "tests.frozen_reflow", "--bundle", bundle, "--layout"], 480
        if args[0] == "--installed-layout":
            return ["packaging/installer/review.py", args[1], "--layout"], 650
        if args[0] == "--signature-only":
            return ["-m", "tests.frozen_reflow", "--bundle", bundle, "--signature"], 480
        if args[0] == "--installed-signature":
            return ["packaging/installer/review.py", args[1], "--signature"], 650
        if args[0] == "--stacking-only":
            return ["-m", "tests.frozen_reflow", "--bundle", bundle, "--stacking"], 480
        if args[0] == "--installed-stacking":
            return ["packaging/installer/review.py", args[1], "--stacking"], 650
        if args[0] == "--vectors-only":
            return ["-m", "tests.frozen_reflow", "--bundle", bundle, "--vectors"], 480
        if args[0] == "--installed-vectors":
            return ["packaging/installer/review.py", args[1], "--vectors"], 650
        if args[0] == "--typography-only":
            return ["-m", "tests.frozen_reflow", "--bundle", bundle, "--typography"], 480
        if args[0] == "--installed-typography":
            return ["packaging/installer/review.py", args[1], "--typography"], 650
        if args[0] == "--dimensions-only":
            return ["-m", "tests.frozen_measurements", args[1], "--dimensions"], 420
        if args[0] == "--installed-dimensions":
            return ["packaging/installer/review.py", args[1], "--dimensions"], 1350
        if args[0] == "--installed-review":
            return ["packaging/installer/review.py", args[1]], 1100
        if args[0] == "--measure-only":
            return ["-m", "tests.frozen_measurements", args[1]], 180
        if args[0] == "--help-only":
            return ["-m", "tests.frozen_help", "--bundle", bundle], 120
        if args[0] in ("--form-handoff-only", "--form-json-only", "--editor-json-only"):
            exchange = args[0] != "--form-handoff-only"
            return [
                "-m",
                "tests.frozen_checkboxes",
                "--bundle",
                bundle,
                "--radio",
                "--dropdown",
                "--text",
                "--handoff",
                *(["--exchange"] if exchange else []),
                *(["--editor"] if args[0] == "--editor-json-only" else []),
            ], 300 if exchange else 200
        return ["-m", "tests.frozen_commands", "--bundle", bundle, "--page-links"], 250
    if args[:1] == ["--reader-startup"]:
        import re

        if len(args) != 2 or not re.fullmatch(r"[0-9a-f]{7,40}", args[1]):
            raise ValueError("Choose one packaged Reader revision.")
        return [
            "-m",
            "benchmarks.startup",
            "--private-build",
            args[1],
            "--samples",
            "10",
            "--idle",
            "1",
            "--working-set",
        ], 210
    if args[:1] == ["--recovery"]:
        if len(args) != 2:
            raise ValueError("Choose one packaged Editor directory.")
        return ["-m", "tests.frozen_recovery", "--bundle", args[1]], 225
    if args[:1] == ["--workflows"]:
        if "--checkpoint" not in args:
            raise ValueError("Choose the private checkpoint to verify")
        # Each extra format exercises import and export twice, once in
        # each package. Keep the individual workflow timeouts unchanged.
        extra = 5 if "--books" in args else 3 if "--opendocument" in args else int("--odp" in args)
        seconds = 1500 + 120 * extra + (500 if "--page-links" in args else 0)
        if "--offline-help" in args:
            seconds += 240
        return ["packaging/installer/workflows.py", *args[1:]], seconds
    return ["-m", "tests.frozen_ocr", *args], 180 if "--dense" in args else 115


def child(name, folder, args):
    if not name.startswith("AstraCheck") or current() != name:
        raise RuntimeError("Unexpected test desktop")
    env = dict(os.environ)
    env["ASTRA_CHECK_DESKTOP"] = name
    env["PSModuleAnalysisCachePath"] = str(folder / "ModuleAnalysisCache")
    env.pop("QT_QPA_PLATFORM", None)
    env.pop("QT_LOGGING_RULES", None)
    check = """import sys
from tests.private_desktop import current
if current()!=sys.argv[1]: raise RuntimeError("Unexpected nested desktop")
from PySide6.QtWidgets import QApplication
app = QApplication([])
if current()!=sys.argv[1] or app.platformName() != "windows": raise RuntimeError("Unexpected Qt desktop")
print("Verified native Qt on isolated desktop",flush=True)
"""
    with (folder / "runner.log").open("xb") as stream:

        def run(argv, timeout=15):
            return subprocess.run(
                [sys.executable, "-B", *argv],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=timeout,
            ).returncode

        if run(["-c", check, name]):
            return 5
        if args:
            script, timeout = workflow(args)
            return run(["-X", "faulthandler", "-W", "error", *script], timeout)
    return 0


def main():
    if os.name != "nt":
        raise SystemExit("Windows only")
    if sys.argv[1:2] == ["--child"]:
        return child(sys.argv[2], Path(sys.argv[3]), sys.argv[4:])
    import tempfile

    with _single_runner(), isolated() as name:
        folder = Path(tempfile.mkdtemp(dir="build", prefix="isolated-")).resolve()
        print(folder, flush=True)
        code = launch(
            name,
            [
                sys.executable,
                "-B",
                "-m",
                "tests.private_desktop",
                "--child",
                name,
                str(folder),
                *sys.argv[1:],
            ],
            workflow(sys.argv[1:])[1] + 25,
        )
    if (folder / "runner.log").exists():
        print((folder / "runner.log").read_text(errors="replace"))
    return code


if __name__ == "__main__":
    sys.exit(main())
