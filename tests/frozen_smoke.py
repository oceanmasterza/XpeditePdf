"""Windows-only smoke test for the local Reader.exe and Editor.exe packages.

Run python tests/frozen_smoke.py [directory containing both executables].
Only the processes started here receive window messages or capture requests.
"""

import argparse
import ctypes as c
import hashlib
import json
import math
import os
import struct
import subprocess
import tempfile
import time
from ctypes import wintypes as w
from pathlib import Path
from statistics import median

import psutil
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
MARKERS = ((212, 36, 128), (94, 54, 184), (228, 111, 22))
USER = c.WinDLL("user32", use_last_error=True)
GDI = c.WinDLL("gdi32", use_last_error=True)
VISITOR = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
GDI.CreateCompatibleDC.restype = w.HDC
GDI.CreateDIBSection.restype = w.HBITMAP
GDI.SelectObject.restype = w.HANDLE


def fixture(path):
    doc = Canvas(str(path), pagesize=(612, 792), invariant=True)
    doc.setTitle("Rendering checks")
    for page in (1, 2, 3):
        doc.setFillColorRGB(0.1, 0.18, 0.26)
        doc.setFont("Helvetica-Bold", 24)
        doc.drawString(68, 700, f"Colour reference {page}")
        doc.setFont("Helvetica", 13)
        doc.drawString(68, 673, "Reader and Editor   /   Generated verification sheet")
        if page == 1:
            for i, rgb in enumerate(MARKERS):
                doc.setFillColorRGB(*(value / 255 for value in rgb))
                doc.rect(68 + 160 * i, 560, 152, 80, stroke=0, fill=1)
        doc.showPage()
    doc.save()


def owns(hwnd, pid):
    owner = w.DWORD()
    USER.GetWindowThreadProcessId(w.HWND(hwnd), c.byref(owner))
    return owner.value == pid


def windows(pid):
    result = {}

    @VISITOR
    def visit(hwnd, _):
        if owns(hwnd, pid) and USER.IsWindowVisible(w.HWND(hwnd)):
            title = c.create_unicode_buffer(512)
            USER.GetWindowTextW(w.HWND(hwnd), title, len(title))
            result[hwnd] = title.value
        return True

    USER.EnumWindows(visit, 0)
    return result


def responsive(hwnd, pid):
    return owns(hwnd, pid) and USER.SendMessageTimeoutW(w.HWND(hwnd), 0, 0, 0, 2, 250, None)


def capture(hwnd, pid):
    """Capture the owned client into a top-down, 32-bit DIB without a screen grab."""
    rect = w.RECT()
    handle = w.HWND(hwnd)
    if not owns(hwnd, pid) or not USER.GetClientRect(handle, c.byref(rect)):
        raise RuntimeError("Test window unavailable")
    width, height = rect.right, rect.bottom
    if not 1 <= width * height <= 16_000_000:
        raise RuntimeError("Unexpected client dimensions")
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    dc = w.HDC(GDI.CreateCompatibleDC(None))
    pixels = c.c_void_p()
    bitmap = w.HBITMAP(GDI.CreateDIBSection(dc, header, 0, c.byref(pixels), None, 0))
    previous = w.HANDLE(GDI.SelectObject(dc, bitmap))
    try:
        if not previous or not pixels or not USER.PrintWindow(handle, dc, 3):
            raise c.WinError(c.get_last_error())
        GDI.GdiFlush()
        data = c.string_at(pixels, width * height * 4)
        return Image.frombytes("RGB", (width, height), data, "raw", "BGRX")
    finally:
        GDI.SelectObject(dc, previous)
        GDI.DeleteObject(bitmap)
        GDI.DeleteDC(dc)


def shows_page(image):
    # Exclude the thumbnail rail. Each swatch must occupy a substantial area.
    sample = image.resize((240, 160), Image.Resampling.NEAREST).crop((52, 0, 240, 160))
    colors = sample.getcolors(maxcolors=240 * 160)
    for marker in MARKERS:
        area = sum(
            count
            for count, rgb in colors
            if all(abs(x - y) <= 3 for x, y in zip(rgb, marker, strict=True))
        )
        if area < 75:
            return False
    return True


def timed_case(exe, source, folder, idle, label):
    args = [str(exe)] + ([str(source)] if source else [])
    brand = f"XpeditePdf {exe.stem}"
    title = f"{source.name} — {brand}" if source else brand
    info = subprocess.STARTUPINFO()
    info.dwFlags = subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 4  # SW_SHOWNOACTIVATE
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM"):
        env.pop(key, None)
    if os.getenv("ASTRA_CHECK_DESKTOP"):
        from private_desktop import verify_runner

        verify_runner()
    start = time.perf_counter()
    proc = subprocess.Popen(args, cwd=folder, startupinfo=info, env=env)
    hwnd = ready = frame = None
    try:
        while time.perf_counter() - start < 20:
            if proc.poll() is not None:
                raise RuntimeError(f"{exe.name} exited early with code {proc.returncode}")
            titles = windows(proc.pid)
            for candidate, text in titles.items():
                if text in (brand, title) and responsive(candidate, proc.pid):
                    hwnd = candidate
                    if ready is None:
                        ready = time.perf_counter()
                    if text == title:
                        frame = capture(hwnd, proc.pid)
                        if not source or shows_page(frame):
                            break
            else:
                time.sleep(0.015)
                continue
            break
        else:
            if frame:
                frame.save(folder / f"{label}-failed.png")
            raise TimeoutError(f"No verified frame for {exe.name}, {titles!r}")
        painted = time.perf_counter()
        frame.save(folder / f"{label}.png")
        main = psutil.Process(proc.pid)
        tree = [main, *main.children(recursive=True)]

        def cpu_seconds():
            totals = [p.cpu_times() for p in tree]
            return sum(t.user + t.system for t in totals)

        cpu_start = cpu_seconds()
        idle_start = time.perf_counter()
        time.sleep(idle)
        duration = time.perf_counter() - idle_start
        busy_percent = (cpu_seconds() - cpu_start) * 100 / duration if idle else 0
        memory = [p.memory_info().rss for p in tree]
        if source and len(tree) < 2:
            raise RuntimeError("Document process is missing")
        before_ping = time.perf_counter()
        if not responsive(hwnd, proc.pid):
            raise RuntimeError("Window stopped responding")
        ping = time.perf_counter() - before_ping
        settled = capture(hwnd, proc.pid)
        if source and not shows_page(settled):
            raise RuntimeError("Rendered document disappeared")
        settled.save(folder / f"{label}-settled.png")
        if source:
            if len(tree) != 2 or not tree[1].is_running():
                raise RuntimeError("Expected one active PDF worker.")
            # Inspect only the document process started for this fixture,
            # outside the timed interval. A packaging hook can pull Qt into
            # the child even when no worker module requests it.
            modules = {Path(item.path).name.lower() for item in tree[1].memory_maps()}
            if "mupdfcpp64.dll" not in modules:
                raise RuntimeError("Document engine absent from worker.")
            if any(name.startswith(("qt6", "shiboken6", "pyside6")) for name in modules):
                raise RuntimeError("Unexpected GUI runtime in document worker.")
        return {
            "responsive_ms": round((ready - start) * 1000, 2),
            "frame_ms": round((painted - start) * 1000, 2),
            "ping_ms": round(ping * 1000, 2),
            "main_mib": round(memory[0] / 2**20, 2),
            "tree_mib": round(sum(memory) / 2**20, 2),
            "processes": len(memory),
            "cpu_percent_one_core": round(busy_percent, 3),
        }
    finally:
        if proc.poll() is None:
            children = psutil.Process(proc.pid).children(recursive=True)
            if hwnd and owns(hwnd, proc.pid):
                USER.PostMessageW(w.HWND(hwnd), 0x0010, 0, 0)  # WM_CLOSE
            try:
                proc.wait(timeout=5 if hwnd else 0.2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            _, alive = psutil.wait_procs(children, timeout=3)
            for child in alive:
                child.kill()
            if proc.returncode or alive:
                raise RuntimeError(f"{exe.name} failed to exit normally")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=ROOT / "dist/XpeditePdf")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--idle", type=float, default=2)
    parser.add_argument("--empty", action="store_true", help="Launch without a document")
    args = parser.parse_args()
    if args.samples < 1 or not 0 <= args.idle <= 600:
        parser.error("Use at least one sample and idle seconds in 0..600.")
    USER.SetProcessDpiAwarenessContext(c.c_void_p(-4))
    directory = args.directory.resolve(strict=True)
    output = ROOT / "build" / "frozen"
    output.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(dir=output, prefix="smoke-"))
    print(folder, flush=True)
    source = folder / "Colour checks — résumé.pdf"
    fixture(source)
    original = source.read_bytes()
    for app in ("Reader", "Editor"):
        exe = directory / f"{app}.exe"
        runs = []
        for i in range(args.samples + 1):
            label = f"{app}-{i}"
            result = timed_case(
                exe,
                None if args.empty else source,
                folder,
                args.idle if i else min(1, args.idle),
                label,
            )
            if source.read_bytes() != original:
                raise RuntimeError("The source changed")
            print(label, result, flush=True)
            runs.append(result)
        summary = {}
        for metric in runs[0]:
            values = sorted(row[metric] for row in runs[1:])
            summary[metric] = [
                median(values),
                values[math.ceil(len(values) * 0.95) - 1],
            ]
        report = {
            "executable": str(exe),
            "sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
            "idle_seconds": args.idle,
            "empty": args.empty,
            "warmup": runs[0],
            "samples": runs[1:],
            "median_p95": summary,
        }
        (folder / f"{app}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(app, "median/p95", summary, flush=True)


if __name__ == "__main__":
    main()
