"""Exercise packaged F1 help on the private Windows desktop only."""

import argparse
import os
import subprocess
import tempfile
import time
from pathlib import Path

import psutil

from tests.frozen_bridge import installed_files
from tests.frozen_recovery import ROOT, isolated_environment, require
from tests.frozen_smoke import USER, capture, responsive, w, windows
from tests.private_desktop import confirm_window, current
from tools.verify_bundle import check_folder


def exercise(exe, folder, desktop):
    profile = folder / exe.stem
    profile.mkdir()
    proc = subprocess.Popen([exe], cwd=profile, env=isolated_environment(profile))
    try:
        gui = psutil.Process(proc.pid)
        require(Path(gui.exe()).samefile(exe), "Wrong application")
        confirm_window(desktop, gui)

        def wait(title, *, absent=False):
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                require(proc.poll() is None and current() == desktop, "Lost application")
                visible = windows(proc.pid)
                if absent and title not in visible.values():
                    return
                for hwnd, name in visible.items():
                    if not absent and name == title and responsive(hwnd, proc.pid):
                        return hwnd
                time.sleep(0.08)
            raise RuntimeError(f"Unexpected window state for {title}: {visible}")

        def post(hwnd, message, key=0, data=0):
            require(proc.poll() is None and current() == desktop, "Lost desktop")
            require(responsive(hwnd, proc.pid), "Lost window")
            require(USER.PostMessageW(w.HWND(hwnd), message, key, w.LPARAM(data)), "Post failed")

        main = wait(f"XpeditePdf {exe.stem}")
        # A visible Qt HWND can answer WM_NULL before the welcome view is
        # painted and its shortcuts are active. Wait for two matching frames.
        previous = None
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            require(proc.poll() is None and current() == desktop, "Lost welcome window")
            frame = capture(main, proc.pid).convert("L")
            if sum(bool(n) for n in frame.histogram()) > 20:
                sample = frame.resize((160, 90)).tobytes()
                if sample == previous:
                    break
                previous = sample
            time.sleep(0.15)
        else:
            raise RuntimeError("Welcome view did not finish painting")
        title = "XpeditePdf offline help"
        require(title not in windows(proc.pid).values(), "Unexpected guide on startup")
        post(main, 0x100, 0x70, 0x003B0001)
        post(main, 0x101, 0x70, 0xC03B0001)
        guide = wait(title)
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.run(
            [
                shell,
                "-NoProfile",
                "-NonInteractive",
                "-File",
                Path(__file__).with_suffix(".ps1"),
                "-TestProcessId",
                str(proc.pid),
                "-StartMillis",
                str(round(gui.create_time() * 1000)),
                "-Executable",
                exe,
                "-GuideHandle",
                str(guide),
            ],
            check=True,
            timeout=30,
            cwd=profile,
            env=isolated_environment(profile),
        )
        require(not gui.children(), "Opening help launched a child process")
        shot = capture(guide, proc.pid)
        require(sum(bool(n) for n in shot.convert("L").histogram()) > 20, "Blank guide")
        shot.save(folder / f"{exe.stem}.png")
        post(guide, 0x100, 0x1B, 0x00010001)
        wait(title, absent=True)
        post(main, 0x10)
        require(proc.wait(timeout=12) == 0, "Unexpected exit")
        print(f"Verified {exe.stem} F1 and Escape", flush=True)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--installed-reference", type=Path)
    args = parser.parse_args()
    desktop = os.environ.get("ASTRA_CHECK_DESKTOP", "")
    require(desktop.startswith("AstraCheck") and current() == desktop, "Private desktop required")
    bundle = args.bundle.resolve(strict=True)
    reference = args.installed_reference
    files = installed_files(bundle, reference.resolve()) if reference else check_folder(bundle)
    require("HELP.html" in files, "Missing guide")
    folder = Path(tempfile.mkdtemp(prefix="help-ui-", dir=ROOT / "build"))
    print(folder, flush=True)
    for name in ("Reader.exe", "Editor.exe"):
        require(name in files, "Missing launcher")
        exercise(bundle / name, folder, desktop)


if __name__ == "__main__":
    main()
