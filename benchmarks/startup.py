"""Measure an actual Reader/Editor launch outside the Windows GUI process.

Usage: python -m benchmarks.startup [--bundle dist/XpeditePdf] [--samples 5]
Use --source-root to compare a separate checkout with the same Python runtime.
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from statistics import median

import psutil

from tests.frozen_smoke import USER, capture, fixture, owns, responsive, shows_page, w, windows

ROOT = Path(__file__).resolve().parents[1]


def memory(proc):
    info = proc.memory_info()
    usage = proc.cpu_times()
    return {
        "rss_mib": round(info.rss / 2**20, 3),
        "private_mib": round(info.private / 2**20, 3),
        "peak_rss_mib": round(info.peak_wset / 2**20, 3),
        "cpu_ms": round(1000 * (usage.user + usage.system), 3),
    }


def observe(process, name, source, start, idle, *, working_set=False):
    brand = f"XpeditePdf {name}"
    title = f"{source.name} — {brand}" if source else brand
    pid = process.pid
    # A Windows venv's python.exe can be a redirector that owns no window.
    # Include its launch time, then measure the GUI process and its descendants.
    parent = psutil.Process(pid)
    possible = [pid]
    ready = frame = None
    while time.perf_counter() - start < 20:
        if process.poll() is not None:
            raise RuntimeError(f"Unexpected exit with code {process.returncode}")
        if len(possible) == 1:
            possible.extend(child.pid for child in parent.children())
        for candidate, hwnd, text in ((p, h, t) for p in possible for h, t in windows(p).items()):
            if text not in (brand, title) or not responsive(hwnd, candidate):
                continue
            pid = candidate
            if ready is None:
                ready = time.perf_counter()
            if text == title:
                frame = capture(hwnd, pid)
                if not source or shows_page(frame):
                    break
        else:
            time.sleep(0.010)
            continue
        break
    else:
        raise TimeoutError(f"No verified {name} frame")
    painted = time.perf_counter()
    parent = psutil.Process(pid)
    time.sleep(0.25)
    tree = [parent, *parent.children(recursive=True)]
    if len(tree) != (2 if source else 1):
        raise RuntimeError(f"Unexpected number of processes: {len(tree)}")
    before = [memory(p) for p in tree]
    begin = time.perf_counter()
    time.sleep(idle)
    after = [memory(p) for p in tree]
    elapsed = time.perf_counter() - begin
    if not responsive(hwnd, pid):
        raise RuntimeError("Window stopped responding")
    cpu = sum(p["cpu_ms"] for p in after)
    result = {
        "responsive_ms": round(1000 * (ready - start), 2),
        "frame_ms": round(1000 * (painted - start), 2),
        "tree_mib": round(sum(p["rss_mib"] for p in after), 2),
        "tree_cpu_ms": round(cpu, 2),
        "idle_cpu_pct_one_core": round(
            (cpu - sum(p["cpu_ms"] for p in before)) / (10 * elapsed), 3
        ),
        "processes": after,
    }
    if working_set:
        # Collect module residency after timing and CPU counters, only on
        # the processes whose ownership and rendered frame we just verified.
        from benchmarks.working_set import snapshot

        if not owns(hwnd, pid):
            raise RuntimeError("Lost the test window before memory observation")
        result["resident_pages"] = [snapshot(proc.pid) for proc in tree]
    if not owns(hwnd, pid) or not USER.PostMessageW(w.HWND(hwnd), 0x0010, 0, 0):
        raise RuntimeError("Could not close the test window")
    if process.wait(timeout=5) or psutil.wait_procs(tree[1:], timeout=3)[1]:
        raise RuntimeError("The app or worker failed to exit normally")
    return result, frame


def probe(args, source):
    if args.bundle:
        command = [str((args.bundle / f"{args.app}.exe").resolve(strict=True))]
    else:
        command = [sys.executable, "-m", f"apps.{args.app.lower()}.main"]
    if source:
        command.append(str(source))
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM"):
        env.pop(key, None)
    info = subprocess.STARTUPINFO()
    info.dwFlags = subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 4
    start = time.perf_counter()
    process = subprocess.Popen(command, cwd=args.source_root, env=env, startupinfo=info)
    try:
        return observe(
            process,
            args.app,
            source,
            start,
            args.idle,
            working_set=getattr(args, "working_set", False),
        )
    finally:
        if process.poll() is None:
            children = psutil.Process(process.pid).children(recursive=True)
            process.kill()
            process.wait(timeout=5)
            for child in psutil.wait_procs(children, timeout=1)[1]:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--bundle", type=Path)
    source.add_argument(
        "--private-build", help="Measure a verified local package on a hidden test desktop."
    )
    parser.add_argument("--source-root", type=Path, default=ROOT)
    parser.add_argument("--app", choices=("Reader", "Editor"), default="Reader")
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--idle", type=float, default=0.5)
    parser.add_argument("--case", choices=("empty", "document", "both"), default="both")
    parser.add_argument(
        "--working-set", action="store_true", help="Attribute resident pages after timing."
    )
    args = parser.parse_args()
    if not 1 <= args.samples <= 100 or not 0.1 <= args.idle <= 600:
        parser.error("Expected 1..100 samples and 0.1..600 idle seconds")
    USER.SetProcessDpiAwarenessContext(w.HANDLE(-4))
    root = ROOT / "build" / "startup"
    root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=root, prefix="run-"))
    print(folder, flush=True)
    if args.private_build is not None:
        import re

        from tests.private_desktop import verify_runner
        from tools.local_kit import _release
        from tools.verify_bundle import check_folder

        if not os.getenv("ASTRA_CHECK_DESKTOP") or not re.fullmatch(
            "[0-9a-f]{7,40}", args.private_build
        ):
            parser.error("Use tests.private_desktop --reader-startup REV")
        verify_runner()
        args.bundle, _ = _release(ROOT / "dist" / args.private_build, args.private_build)
        if args.bundle.name != "XpeditePdf":
            parser.error("Use a branded XpeditePdf build.")
        check_folder(args.bundle)
        profile = folder / "profile"
        profile.mkdir()
        os.environ.update(
            LOCALAPPDATA=str(profile), APPDATA=str(profile), TEMP=str(profile), TMP=str(profile)
        )
    document = folder / "Colour checks — résumé.pdf"
    fixture(document)
    original = document.read_bytes()
    if args.bundle:
        files = [args.bundle / f"{args.app}.exe", args.bundle / "files.sha256.json"]
    else:
        files = [
            args.source_root / p
            for p in (
                f"apps/{args.app.lower()}/main.py",
                "apps/__init__.py",
                "apps/bridge.py",
                "apps/window.py",
                "apps/theme.py",
                "core/worker.py",
                "core/engine.py",
            )
        ]
        workspace = args.source_root / "apps/workspace.py"
        if workspace.is_file():
            files.append(workspace)
    digest = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    for label, source in (("empty", None), ("document", document)):
        if args.case not in ("both", label):
            continue
        rows = []
        for index in range(args.samples + 1):
            row, frame = probe(args, source)
            if document.read_bytes() != original:
                raise RuntimeError("The input was changed")
            if index == 1:
                frame.save(folder / f"{label}.png")
            rows.append(row)
        summary = {}
        for metric in rows[0].keys() - {"processes", "resident_pages"}:
            values = sorted(row[metric] for row in rows[1:])
            summary[metric] = [median(values), values[math.ceil(0.95 * len(values)) - 1]]
        data = {
            "hashes": digest,
            "idle_seconds": args.idle,
            "warmup": rows[0],
            "samples": rows[1:],
            "median_p95": summary,
        }
        (folder / f"{label}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(label, summary, flush=True)


if __name__ == "__main__":
    main()
