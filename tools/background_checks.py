"""Run the source suite on simulated Qt displays without taking desktop focus."""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DISPLAY_TEST = "tests/test_slide_displays.py"


def check(folder, displays):
    name = "displays" if displays else "suite"
    profile = folder / name
    profile.mkdir()
    env = dict(os.environ)
    for key in tuple(env):
        if key.startswith(("QT_", "PDF_TEST_", "PYTEST_")):
            del env[key]
    env.update(
        LOCALAPPDATA=str(profile),
        APPDATA=str(profile),
        QT_QPA_PLATFORM="offscreen",
        QT_SCALE_FACTOR="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    args = [sys.executable, "-B", "-X", "faulthandler", "-W", "error", "-m", "pytest"]
    args += ["-q", "-rs", "--tb=short", "-p", "no:cacheprovider"]
    if displays:
        env["QT_QPA_PLATFORM"] = "offscreen:configfile=tests/slide_displays.json"
        args.append(DISPLAY_TEST)
    else:
        args.extend(["tests", "--ignore=" + DISPLAY_TEST])

    # A hidden console can be inherited by console helpers spawned by the tests.
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    log = folder / f"{name}.log"
    print(log, flush=True)
    with log.open("xb") as stream, (folder / f"{name}.err").open("xb") as errors:
        result = subprocess.run(
            args,
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=errors,
            startupinfo=startup,
            creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
        )
    lines = log.read_text(encoding="utf8", errors="replace").splitlines()
    print(lines[-1] if lines else f"Exit {result.returncode}", flush=True)
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--displays-only", action="store_true", help="Only run virtual monitors.")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Use a Windows development environment.")
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="offscreen-", dir=build))
    suite = 0 if args.displays_only else check(folder, False)
    monitors = check(folder, True)
    return suite or monitors


if __name__ == "__main__":
    sys.exit(main())
