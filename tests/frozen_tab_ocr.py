"""Opt-in packaged Reader UIA check for the startup and later tab workers.

Run python -m tests.frozen_tab_ocr --bundle dist/XpeditePdf [--compare-environment].
No input PDF, process ID, or user profile is accepted. Without environment access
the two independent OCR searches, checkpoints, undo and exit remain mandatory.
"""

import _winapi
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path

import psutil

from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, identify_worker, require
from tools.verify_bundle import check_folder

SCANS = (("North ledger.pdf", 1), ("South ledger.pdf", 9))


def fixtures(profile, *, large=False, portfolio=False):
    """Reuse two ground-truth ledger images without any PDF text layer."""
    import pypdfium2 as pdfium
    from pypdf import PdfReader
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    from benchmarks.ocr_range import ledger

    documents = []
    scans = list(SCANS)
    if portfolio:
        scans.extend((f"Book {i}.pdf", i) for i in range(2, 6))
    for name, number in scans:
        path = profile / name
        require(not os.path.lexists(path), "Expected a fresh fixture")
        image, text = ledger(number)
        if large:
            image = image.resize((3060, 3960)).convert("RGB")
        require(text.count(str(8200 + number)) == 1, "Unexpected ledger text")
        pdf = Canvas(str(path), pagesize=(612, 792), invariant=True)
        pdf.drawImage(ImageReader(image), 0, 0, 612, 792)
        pdf.showPage()
        pdf.save()
        with (
            closing(PdfReader(path, strict=True)) as reader,
            closing(pdfium.PdfDocument(path)) as doc,
        ):
            require(len(reader.pages) == len(doc) == 1, "Expected a single sheet")
            page = reader.pages[0]
            (raster,) = page["/Resources"]["/XObject"].values()
            require(raster.get_object().get_data() == image.tobytes(), "Wrong scan pixels")
            with closing(doc[0]) as sheet, closing(sheet.get_textpage()) as words:
                require(not page.extract_text() and not words.count_chars(), "Existing text layer")
        documents.append(path)
    require(len(set(map(digest, documents))) == len(documents), "Scans must differ")
    return documents


def private_environment(profile):
    # Only the OS root is inherited. No developer paths, tokens or shell configuration.
    windows = Path(os.environ["SystemRoot"])
    system = windows / "System32"
    shell = system / "WindowsPowerShell/v1.0"
    return dict(
        SystemRoot=str(windows),
        WINDIR=str(windows),
        SystemDrive=windows.drive,
        ComSpec=str(system / "cmd.exe"),
        PATH=os.pathsep.join(map(str, (system, windows, shell))),
        PATHEXT=".COM;.EXE;.BAT;.CMD",
        USERPROFILE=str(profile),
        APPDATA=str(profile),
        LOCALAPPDATA=str(profile),
        HOME=str(profile),
        HOMEDRIVE=profile.drive,
        HOMEPATH=str(profile)[len(profile.drive) :],
        TEMP=str(profile),
        TMP=str(profile),
    )


def automate(phase, app, gui, profile):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    require(gui.is_running() and os.path.samefile(gui.exe(), app), "Lost the owned Reader")
    print(phase, flush=True)
    result = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            Path(__file__).with_suffix(".ps1"),
            "-TestProcessId",
            str(gui.pid),
            "-StartMillis",
            str(round(gui.create_time() * 1000)),
            "-Executable",
            app,
            "-Phase",
            phase,
        ],
        cwd=profile,
        env=private_environment(profile),
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=110,
    )
    for line in result.stdout.splitlines():
        if line.startswith(
            (
                b"Invoked ",
                b"Confirmed ",
                b"Found ",
                b"Missing ",
                b"SwitchMs ",
                b"ZoomReadyMs ",
                b"ZoomInvokeMs ",
            )
        ):
            print(line.decode("ascii", "replace"), flush=True)
    require(
        result.returncode == 0 and f"Confirmed {phase}".encode() in result.stdout.splitlines(),
        f"UI Automation failed during {phase}",
    )


def verify_worker(worker, gui, app, started):
    require(
        gui.is_running()
        and worker.is_running()
        and worker.ppid() == gui.pid
        and worker.create_time() == started >= gui.create_time()
        and os.path.samefile(worker.exe(), app),
        "Unexpected document process identity",
    )
    args = worker.cmdline()
    require(
        args[1:2] == ["--multiprocessing-fork"] and f"parent_pid={gui.pid}" in args,
        "Not the expected direct Reader worker",
    )


def retain(stack, worker, gui, app):
    started = worker.create_time()
    verify_worker(worker, gui, app, started)
    # Keep this process object alive across the observation even on unexpected exit.
    handle = _winapi.OpenProcess(0x101000, False, worker.pid)  # query limited + synchronize
    stack.callback(_winapi.CloseHandle, handle)
    verify_worker(psutil.Process(worker.pid), gui, app, started)
    require(_winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT, "Worker exited")
    return handle


def compare_environment(workers, gui, app):
    keys = ("PATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH")

    def selected(worker):
        started = worker.create_time()
        verify_worker(worker, gui, app, started)
        # psutil has no single-key API. Only this test's allowlisted children
        # are eligible. Retain only the three requested values and never log them.
        try:
            env = worker.environ()
        except (psutil.AccessDenied, NotImplementedError, AttributeError):
            return None
        try:
            values = tuple(env.get(key) for key in keys)
        finally:
            env.clear()
        verify_worker(worker, gui, app, started)
        require(all(values), "A worker is missing its packaged runtime paths")
        return values

    first, second = map(selected, workers)
    if first is None or second is None:
        return "unavailable"
    require(first == second, "Worker runtime paths differ")
    return "equal"


def journals(profile, expected):
    """Check bound checkpoint names and leases without opening protected contents."""
    recovery = profile / "PDFToRuleThemAll/Recovery"
    require(recovery.resolve(strict=True) == recovery, "Unexpected recovery directory")
    entries = set(recovery.iterdir())
    active = []
    for path in expected:
        prefix = hashlib.sha256(os.path.normcase(path).encode()).hexdigest()[:32]
        stamp = hashlib.sha256(json.dumps(identity(path)).encode()).hexdigest()[:32]
        (item,) = recovery.glob(f"{prefix}-{stamp}-*.dpapi")
        lease = item.with_suffix(".lock")
        require(
            not item.is_symlink() and item.stat().st_size > 0 and lease in entries,
            "Missing active journal or lease",
        )
        entries.remove(item)
        entries.remove(lease)
        active.append(item)
    require(not entries, "Unexpected recovery residue")
    return active


def sample(gui, workers, phase, *, large=False):
    from time import sleep

    sleep(2.5 if large else 0.8)
    require(set(gui.children(recursive=True)) == set(workers), "Unexpected process tree")
    info = [p.memory_info() for p in (gui, *workers)]
    data = dict(phase=phase, rss=[p.rss for p in info], private=[p.private for p in info])
    if large:
        data["cpu_ms"] = [
            (times.user + times.system) * 1000 for times in (p.cpu_times() for p in (gui, *workers))
        ]
    print("Memory", json.dumps(data), flush=True)


def exercise(app, profile, documents, compare, *, memory=False, large=False):
    with ExitStack() as stack:
        for source in documents:
            stack.enter_context(lock_source(source))
        proc = subprocess.Popen(
            [app, *documents],
            cwd=profile,
            env=private_environment(profile),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        handles = []
        try:
            gui = psutil.Process(proc.pid)
            require(
                proc.poll() is None
                and gui.ppid() == os.getpid()
                and os.path.samefile(gui.exe(), app)
                and gui.cmdline()[1:] == list(map(str, documents)),
                "Unexpected Reader launch",
            )
            first = identify_worker(gui, app)
            handles.append(retain(stack, first, gui, app))
            automate("northZoom" if memory else "first", app, gui, profile)
            require(gui.children(recursive=True) == [first], "Expected only the first worker")
            if memory:
                sample(gui, [first], "northZoom", large=large)
            else:
                (original,) = journals(profile, documents[:1])

            automate("southOpen" if memory else "second", app, gui, profile)
            workers = gui.children()
            require(len(workers) == 2 and first in workers, "Independent tab workers missing")
            second = next(p for p in workers if p != first)
            handles.append(retain(stack, second, gui, app))
            require(set(gui.children(recursive=True)) == {first, second}, "Unexpected subprocess")
            if memory:
                workers = [first, second]
                sample(gui, workers, "southOpen", large=large)
                phases = ["southZoom", "northReturn"]
                if len(documents) == 6:
                    automate("portfolioOpen", app, gui, profile)
                    others = sorted(
                        set(gui.children()) - set(workers), key=lambda p: p.create_time()
                    )
                    require(len(others) == 4, "Missing portfolio workers")
                    for worker in others:
                        handles.append(retain(stack, worker, gui, app))
                    workers.extend(others)
                    sample(gui, workers, "portfolioOpen", large=True)
                    phases = ["portfolioSwitch"]
                if large:
                    phases.append("northResume")
                for phase in phases:
                    automate(phase, app, gui, profile)
                    sample(gui, workers, phase, large=large)
                automate("finish", app, gui, profile)
            else:
                require(journals(profile, documents)[0] == original, "First checkpoint replaced")
                if compare:
                    status = compare_environment((first, second), gui, app)
                    print(f"Three worker runtime paths: {status}", flush=True)

                automate("undoSecond", app, gui, profile)
                require(
                    _winapi.WaitForSingleObject(handles[1], 10000) == 0, "Second worker survived"
                )
                require(gui.children(recursive=True) == [first], "First worker was not retained")
                require(journals(profile, documents[:1]) == [original], "Wrong checkpoint cleared")
                automate("undoFirst", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Reader did not exit cleanly")
        finally:
            if proc.poll() is None:
                proc.kill()  # Failure only. Use our original Popen handle, never a PID lookup.
                proc.wait(timeout=10)
            for handle in handles:
                require(_winapi.WaitForSingleObject(handle, 10000) == 0, "Worker did not exit")
    if not memory or os.path.lexists(profile / "PDFToRuleThemAll/Recovery"):
        journals(profile, [])
    require(not list(profile.rglob("*.dpapi")), "Orphaned checkpoint")
    require(set(profile.glob("*.pdf")) == set(documents), "Unexpected output PDF")
    for source in documents:
        with source.open("r+b"):  # A surviving document lock denies this writable reopen.
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument("--compare-environment", action="store_true")
    parser.add_argument("--memory", action="store_true")
    parser.add_argument("--portfolio", action="store_true")
    parser.add_argument("--scan-memory", action="store_true")
    parser.add_argument("--fixtures-only", action="store_true", help="No process or UI test.")
    args = parser.parse_args()
    args.scan_memory = args.scan_memory or args.portfolio
    args.memory = args.memory or args.scan_memory
    if args.memory:
        from tests.private_desktop import verify_runner

        require(os.getenv("ASTRA_CHECK_DESKTOP"), "Private desktop required")
        verify_runner()
    if not args.fixtures_only:
        bundle = args.bundle.resolve(strict=True)
        files = check_folder(bundle)
        app = bundle / "Reader.exe"
        require(files[app.name] == digest(app), "Unexpected private Reader")
    work = ROOT / "build/frozen"
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work, prefix="TabOCR-") as folder:
        profile = Path(folder) / "profile"
        profile.mkdir()
        documents = fixtures(profile, large=args.scan_memory, portfolio=args.portfolio)
        if args.fixtures_only:
            print("Verified independent generated ledger rasters with no text layer.")
            return
        originals = [(identity(path), digest(path)) for path in documents]
        if args.memory:
            print("Inputs", [item[1] for item in originals], flush=True)
        exercise(
            app,
            profile,
            documents,
            args.compare_environment,
            memory=args.memory,
            large=args.scan_memory,
        )
        require(originals == [(identity(p), digest(p)) for p in documents], "Original changed")
        if args.memory:
            print("Verified tab switches, zoom restoration, clean exit and unchanged inputs.")
            return
        print("Verified startup and later tab OCR, search, undo, clean exit and original bytes.")


if __name__ == "__main__":
    main()
