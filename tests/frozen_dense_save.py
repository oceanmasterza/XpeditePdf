"""Opt-in packaged Editor UIA save proof. Keeps the checked copy and evidence."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import psutil


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("survey", type=Path, help="Generated 1,280-page P05 PDF")
    cli.add_argument("--bundle", type=Path, default=Path("dist/XpeditePdf"))
    args = cli.parse_args()
    root = Path.cwd()
    sys.path.insert(0, str(root))
    from benchmarks.dense_verify import verify_pdf
    from benchmarks.verify_dense_copy import verify_dense_copy
    from core.storage import _protected_staging, identity, lock_source

    app = (args.bundle / "Editor.exe").resolve(strict=True)
    files = json.loads((app.parent / "files.sha256.json").read_text(encoding="utf-8"))
    require(digest(app) == files["Editor.exe"], "Editor does not match its packaged manifest")
    source = args.survey.resolve(strict=True)
    require(source.suffix.lower() == ".pdf", "Supply the generated survey PDF")
    base = root / "build/save-trial"
    base.mkdir(exist_ok=True, parents=True)
    require(_protected_staging(base), "Run from fixed NTFS with hard-link support")
    require(
        shutil.disk_usage(base).free > source.stat().st_size + 2 * 1024**3,
        "Reserve space for a full copy and 2 GiB extra",
    )
    folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(folder, flush=True)
    profile = folder / "profile"
    profile.mkdir()
    output = folder / "Rotated.pdf"
    env = dict(
        os.environ,
        LOCALAPPDATA=str(profile),
        APPDATA=str(profile),
        TEMP=str(profile),
        TMP=str(profile),
    )
    for key in ("PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM", "SBK_EMBED"):
        env.pop(key, None)
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with lock_source(source):
        before = identity(source)
        verify_pdf(source)
        sha = digest(source)
        require(not os.path.lexists(output), "Use a fresh destination")
        proc = subprocess.Popen([app, source], cwd=folder, env=env)
        print(f"Editor PID {proc.pid}", flush=True)
        gui = psutil.Process(proc.pid)
        require(os.path.samefile(gui.exe(), app), "Unexpected GUI process")
        # On any failure leave the isolated window and its recovery folder available.
        # Never accept Discard or issue a force-close to get a passing exit.
        with (folder / "actions.log").open("xb") as log:
            subprocess.run(
                [
                    shell,
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    Path(__file__).with_suffix(".ps1"),
                    "-TestProcessId",
                    str(proc.pid),
                    "-Fixture",
                    source.name,
                    "-Executable",
                    str(app),
                    "-CopyPath",
                    str(output),
                ],
                cwd=folder,
                env=env,
                timeout=900,
                check=True,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        status = proc.wait(timeout=15)
        print(f"Editor exit code {status}", flush=True)
        require(status == 0, "Abnormal Editor exit")
        require(not list(profile.rglob("*.dpapi")), "Unexpected recovery journal")
        require(not list(folder.glob(".pdf-work-*")), "Staging directory remained")
        require(
            output.is_file() and not output.is_symlink() and output.stat().st_nlink == 1,
            "Expected one independent saved file",
        )
        report = verify_dense_copy(source, output, all_images=True)
        require(identity(source) == before and digest(source) == sha, "Source changed")
        report.update(
            original_sha256=sha,
            editor_sha256=files["Editor.exe"],
            pid=proc.pid,
            saved_sha256=digest(output),
            saved_identity=identity(output),
        )
        with (folder / "verified.json").open("x", encoding="utf-8") as result:
            json.dump(report, result, indent=2)
    print("Verified Editor Save Copy and clockwise rotation of page 1,280 only.", flush=True)


if __name__ == "__main__":
    main()
