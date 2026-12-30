"""Silent, per-folder install tests. No Start menu or registry integration."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic, sleep

from build import DIST, MANIFEST, ROOT, WORK, build, digest, inventory


def silent(exe, target=None):
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    command = subprocess.list2cmdline([str(exe), "/S"])
    if target is not None:
        if not target.resolve().is_relative_to(WORK.resolve()):
            raise ValueError("Installer test must target the private scratch folder")
        # NSIS requires a final, unquoted /D even when the path contains spaces.
        command += f" /D={target}"
    return subprocess.run(
        command,
        executable=str(exe),
        shell=False,
        check=False,
        cwd=WORK,
        creationflags=subprocess.CREATE_NO_WINDOW,
        startupinfo=startup,
        timeout=120,
    ).returncode


def uninstall(target):
    # NSIS copies itself to a temporary folder to remove its original executable.
    assert silent(target / "Uninstall.exe") == 0
    deadline = monotonic() + 30
    while (target / "Uninstall.exe").exists() and monotonic() < deadline:
        sleep(0.1)
    assert not (target / "Uninstall.exe").exists()


def smoke(root, installer, expected, *, launch=False):
    target = root / "user space" / "Lecteur — privé"
    assert silent(installer, target) == 0
    for rel, sha in expected.items():
        assert digest(target / rel) == sha, rel
    marker = target / (
        ".pdfsuite.ini" if installer.name == "PDFSuite-Setup.exe" else ".xpeditepdf.ini"
    )
    assert b"Registered=0" in marker.read_bytes()
    print("Silent installation and complete payload digest comparison passed.")
    if launch:
        profile = root / "profile"
        profile.mkdir()
        env = os.environ.copy()
        for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
            env[key] = str(profile)
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tests/frozen_smoke.py"),
                str(target),
                "--samples",
                "1",
                "--idle",
                "1",
            ],
            env=env,
            cwd=WORK,
            check=True,
            timeout=150,
        )

    foreign = target / "_internal" / "private.txt"
    foreign.write_text("user data")
    changed = target / "LICENSE"
    changed.write_text("locally changed")
    assert silent(installer, target) != 0
    assert changed.read_text() == "locally changed"
    print("Existing destination refused.")
    uninstall(target)
    assert changed.read_text() == "locally changed"
    assert foreign.read_text() == "user data"
    assert {p for p in target.rglob("*") if p.is_file()} == {foreign, changed}
    print("Uninstaller removed only unchanged packaged files.")

    clean = root / "clean"
    assert silent(installer, clean) == 0
    uninstall(clean)
    assert not clean.exists()
    print("Clean install and uninstall passed.")


def main():
    if not __debug__:
        raise RuntimeError("The smoke checks require Python assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", action="store_true", help="test the installer built in dist")
    parser.add_argument(
        "--launch", action="store_true", help="run the installed application checks"
    )
    args = parser.parse_args()
    if args.launch and not args.suite:
        parser.error("--launch requires --suite")
    WORK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        root = Path(tmp)
        if args.suite:
            smoke(
                root,
                DIST / "XpeditePdf-Setup.exe",
                inventory(DIST / "XpeditePdf")[0],
                launch=args.launch,
            )
            return
        source = root / "portable"
        (source / "_internal" / "ocr").mkdir(parents=True)
        for name in ("Reader.exe", "Editor.exe", "LICENSE", "_internal/ocr/ü.txt"):
            (source / name).write_bytes(f"Installer test payload: {name}".encode())
        (source / "_internal/empty").touch()
        manifest = {str(p.relative_to(source)): digest(p) for p in source.rglob("*") if p.is_file()}
        (source / MANIFEST).write_text(json.dumps(manifest))
        installer = root / "setup.exe"
        build(source, installer)
        smoke(root, installer, inventory(source)[0])


if __name__ == "__main__":
    main()
