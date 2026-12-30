"""Paired Windows Reader and SumatraPDF document launches on a synthetic colour sheet.

Run from the checkout. Supply the executable of an existing verified SumatraPDF
installation. No private PDFs, keyboard input, or installation steps.
"""

import argparse
import ctypes as c
import hashlib
import json
import math
import os
import platform
import subprocess
import tempfile
import time
from ctypes import wintypes as w
from pathlib import Path
from statistics import median

import psutil

from benchmarks.startup import memory
from tests.frozen_smoke import MARKERS, USER, capture, fixture, owns, responsive, windows

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def swatches(frame):
    """Find three large solid colour patches, excluding small sidebar thumbnails."""
    width, height = frame.size
    # The interior of each 152 x 80 pt rectangle at 100% should cover ~21,000
    # physical pixels at 96 dpi. Scan the same sparse grid for both viewers.
    found = [0 for _ in MARKERS]
    by_red = {r + d: (n, g, b) for n, (r, g, b) in enumerate(MARKERS) for d in range(-2, 3)}
    pix = frame.load()
    for y in range(0, height, 5):
        for x in range(0, width, 5):
            red, green, blue = pix[x, y]
            candidate = by_red.get(red)
            if candidate is None:
                continue
            n, g, b = candidate
            if abs(green - g) > 2 or abs(blue - b) > 2:
                continue
            found[n] += 1
    if min(found) < 510:
        return None
    return [n * 25 for n in found]


def probe(exe, name, source, run, idle):
    profile = run / "profile"
    profile.mkdir(parents=True)
    args = [str(exe)]
    if name == "SumatraPDF":
        args.extend(
            [
                "-restrict",
                "-appdata",
                str(profile),
                "-new-window",
                "-view",
                "singlepage",
                "-zoom",
                "100",
            ]
        )
    args.append(str(source))
    info = subprocess.STARTUPINFO()
    info.dwFlags = subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 4
    env = dict(os.environ, LOCALAPPDATA=str(profile), APPDATA=str(profile))
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM"):
        env.pop(key, None)
    start = time.perf_counter()
    proc = subprocess.Popen(args, cwd=run, startupinfo=info, env=env)
    try:
        hwnd = ready = frame = marks = None
        captures = 0
        while time.perf_counter() - start < 10:
            if proc.poll() is not None:
                raise RuntimeError(f"{name} exited early with {proc.returncode}.")
            for handle, title in windows(proc.pid).items():
                if name == "Reader" and title not in (
                    "XpeditePdf Reader",
                    f"{source.name} — XpeditePdf Reader",
                ):
                    continue
                if name not in title or not responsive(handle, proc.pid):
                    continue
                rect = w.RECT()
                if (
                    not USER.GetClientRect(w.HWND(handle), c.byref(rect))
                    or rect.right < 400
                    or rect.bottom < 340
                ):
                    continue
                if ready is None:
                    ready = time.perf_counter()
                if source.name not in title:
                    continue
                hwnd = handle
                capture_start = time.perf_counter()
                frame = capture(hwnd, proc.pid)
                captured = time.perf_counter()
                captures += 1
                marks = swatches(frame)
                if marks:
                    break
            if marks:
                break
            time.sleep(0.010)
        if not marks:
            if frame is not None:
                frame.save(run / "failed.png")
            raise TimeoutError(f"Missing first sheet for {name}, owned windows {windows(proc.pid)}")
        seen = time.perf_counter()
        parent = psutil.Process(proc.pid)
        time.sleep(0.25)
        tree = [parent, *parent.children(recursive=True)]
        before = [memory(p) for p in tree]
        begin = time.perf_counter()
        time.sleep(idle)
        after = [memory(p) for p in tree]
        elapsed = time.perf_counter() - begin
        if not responsive(hwnd, proc.pid):
            raise RuntimeError("Window stopped responding.")
        settled = capture(hwnd, proc.pid)
        settled_marks = swatches(settled)
        if not settled_marks or len(tree) != (2 if name == "Reader" else 1):
            raise RuntimeError("Unexpected settled frame or process tree.")
        settled.save(run / "settled.png")
        cpu_ms = sum(p["cpu_ms"] for p in after) - sum(p["cpu_ms"] for p in before)
        metrics = dict(
            responsive_ms=round((ready - start) * 1000, 2),
            detected_ms=round((seen - start) * 1000, 2),
            working_set_mib=round(sum(p["rss_mib"] for p in after), 2),
            private_mib=round(sum(p["private_mib"] for p in after), 2),
            idle_cpu_pct=round(cpu_ms / (elapsed * 10), 3),
            capture_start_ms=round((capture_start - start) * 1000, 2),
            capture_cost_ms=round((captured - capture_start) * 1000, 2),
            scan_cost_ms=round((seen - captured) * 1000, 2),
            dpi=USER.GetDpiForWindow(w.HWND(hwnd)),
            frame_size=frame.size,
            captures=captures,
            marks=marks,
            settled_marks=settled_marks,
            tree=after,
        )
        if not owns(hwnd, proc.pid) or not USER.PostMessageW(w.HWND(hwnd), 0x0010, 0, 0):
            raise RuntimeError("Could not close the owned benchmark window.")
        if proc.wait(timeout=5) or psutil.wait_procs(tree[1:], timeout=3)[1]:
            raise RuntimeError("Expected a clean exit.")
        return metrics
    finally:
        if proc.poll() is None:
            children = psutil.Process(proc.pid).children(recursive=True)
            proc.kill()
            proc.wait(timeout=5)
            for child in psutil.wait_procs(children, timeout=2)[1]:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("sumatra", type=Path)
    cli.add_argument("--reader", type=Path, default=ROOT / "dist/XpeditePdf/Reader.exe")
    cli.add_argument("--samples", type=int, default=8)
    cli.add_argument("--idle", type=float, default=1)
    args = cli.parse_args()
    USER.SetProcessDpiAwarenessContext(w.HANDLE(-4))
    if not 1 <= args.samples <= 50 or not 0.25 <= args.idle <= 60:
        cli.error("Expected 1–50 pairs and 0.25–60 seconds idle.")
    if any(
        p.info["name"] and p.info["name"].lower() == "sumatrapdf.exe"
        for p in psutil.process_iter(["name"])
    ):
        raise RuntimeError("SumatraPDF already running. No benchmark attempted.")
    apps = {
        "Reader": args.reader.resolve(strict=True),
        "SumatraPDF": args.sumatra.resolve(strict=True),
    }
    if any(exe.name.lower() != f"{name.lower()}.exe" for name, exe in apps.items()):
        cli.error("Supply Reader.exe and SumatraPDF.exe.")
    folder = ROOT / "build" / "paired-startup"
    folder.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(dir=folder, prefix="pair-"))
    source = out / "Colour check.pdf"
    fixture(source)
    measurements = []
    artifacts = {
        **apps,
        "Reader manifest": apps["Reader"].parent / "files.sha256.json",
        "Reader build": apps["Reader"].parent / "BUILD.txt",
        "SumatraPDF renderer": apps["SumatraPDF"].parent / "libmupdf.dll",
    }
    hashes = {name: digest(file) for name, file in artifacts.items() if file.is_file()}
    report = dict(
        hashes=hashes,
        source=digest(source),
        platform=platform.platform(),
        idle_seconds=args.idle,
        samples=args.samples,
        measurements=measurements,
    )
    print(out, flush=True)

    def save():
        (out / "results.json").write_text(json.dumps(report, indent=2), encoding="utf8")

    save()
    for index in range(args.samples + 1):
        for name in list(reversed(apps)) if index % 2 else list(apps):
            result = probe(apps[name], name, source, out / f"{index}-{name}", args.idle)
            if digest(source) != report["source"]:
                raise RuntimeError("Fixture changed.")
            measurements.append(dict(index=index, app=name, **result))
            print(
                index,
                name,
                result["responsive_ms"],
                result["detected_ms"],
                result["settled_marks"],
                flush=True,
            )
            save()
    if hashes != {name: digest(file) for name, file in artifacts.items() if file.is_file()}:
        raise RuntimeError("Executable changed during measurement.")
    report["median_p95"] = {}
    for name in apps:
        summary = {}
        for key in (
            "responsive_ms",
            "detected_ms",
            "working_set_mib",
            "private_mib",
            "idle_cpu_pct",
        ):
            vals = sorted(r[key] for r in measurements if r["index"] and r["app"] == name)
            summary[key] = [round(median(vals), 2), vals[math.ceil(len(vals) * 0.95) - 1]]
        print(name, summary)
        report["median_p95"][name] = summary
    pairs = {(r["app"], r["index"]): r for r in measurements}
    differences = {}
    for metric in report["median_p95"]["Reader"]:
        deltas = [
            pairs["Reader", i][metric] - pairs["SumatraPDF", i][metric]
            for i in range(1, args.samples + 1)
        ]
        differences[metric] = round(median(deltas), 2)
    print("Median paired differences, Reader minus SumatraPDF", differences)
    report["median_paired_differences"] = differences
    save()


if __name__ == "__main__":
    main()
