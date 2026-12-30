"""Opt-in packaged Reader check for a generated protected original.

From a private Windows desktop with no other UI tests running, use
    .venv\\Scripts\\python -m tests.frozen_password --bundle dist\\XpeditePdf
Use --fixtures-only to validate just the in-memory example without launching anything.
No existing PDF, password, process ID or profile can be supplied.
"""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path
from secrets import token_hex

import psutil

from core.storage import identity, lock_source
from tests.frozen_recovery import (
    ROOT,
    digest,
    identify_worker,
    isolated_environment,
    require,
)
from tools.verify_bundle import check_folder


def fixture():
    """Generate once. Verify the exact user input with both engines before any UIA."""
    import pymupdf as pdf
    import pypdfium2 as pdfium

    password = f" {token_hex(16)} "
    words = ("Harbour", "Horizon")
    with pdf.open() as document:
        for word in words:
            page = document.new_page(width=360, height=240)
            page.insert_text((42, 60), word, fontsize=19)
        data = document.tobytes(
            encryption=pdf.PDF_ENCRYPT_AES_256,
            owner_pw=token_hex(20),
            user_pw=password,
            permissions=0,
        )
    require(password.encode() not in data, "Unexpected clear input in fixture")
    with pdf.open(stream=data, filetype="pdf") as document:
        require(document.needs_pass and document.is_encrypted, "Expected a protected fixture")
        require(document.authenticate(password) == 2, "Expected only user access")
        require(tuple(p.get_text().strip() for p in document) == words, "Unexpected fixture")
    with closing(pdfium.PdfDocument(data, password=password)) as independent:
        require(len(independent) == 2, "Unexpected page count")
        for i, word in enumerate(words):
            with closing(independent[i]) as page, closing(page.get_textpage()) as text:
                require(text.get_text_range().strip() == word, "PDFium fixture mismatch")
    return data, password


def automate(app, source, sha, phase, report, password=None):
    """Use the recovery harness's identity checks, with no diagnostic log files."""
    profile = source.parent
    env = isolated_environment(profile)
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    process = subprocess.Popen(
        [app, source],
        cwd=profile,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    worker = None
    try:
        gui = psutil.Process(process.pid)
        require(
            os.path.samefile(gui.exe(), app) and gui.cmdline()[1:] == [str(source)],
            "Unexpected Reader command",
        )
        worker = identify_worker(gui, app)
        require(gui.is_running() and digest(source) == sha, "Lost private Reader or fixture")
        status = subprocess.run(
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
                "-SourceDigest",
                sha,
                "-Phase",
                phase,
            ],
            cwd=profile,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
            input=password.encode("ascii") if password is not None else b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=90,
        )
        report["uia_exit"] = status.returncode
        require(
            status.returncode == 0 and status.stdout.strip() == b"Verified",
            "Incomplete protected Reader check",
        )
        require(process.wait(timeout=10) == 0, "Reader did not exit normally")
    finally:
        if process.poll() is None:
            process.kill()  # Only the launch handle for this failing test.
        report["exit"] = process.wait(timeout=10)
        if worker:
            _, alive = psutil.wait_procs([worker], timeout=10)
            report["worker_released"] = not alive
            require(not alive, "Reader left a document worker")


def run(bundle, folder, report):
    files = check_folder(bundle)
    app = bundle / "Reader.exe"
    report.update(reader_sha256=files[app.name], files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    source = profile / "Protected sample.pdf"
    report["phase"] = "generate"
    original, value = fixture()
    with source.open("xb") as stream:
        stream.write(original)
    with lock_source(source):
        before = identity(source)
        sha = report["source_sha256"] = digest(source)
        for phase in ("cancel", "read"):
            report["phase"] = phase
            details = report[phase] = {}
            automate(app, source, sha, phase, details, value if phase == "read" else None)
            require(
                identity(source) == before
                and digest(source) == sha
                and source.read_bytes() == original,
                "Original changed",
            )
            recovery = profile / "PDFToRuleThemAll/Recovery"
            require(
                {item for item in profile.rglob("*") if item.is_file()} == {source}
                and not list(recovery.glob("*"))
                and not list(profile.rglob(".pdf-work-*")),
                "Unexpected output, staging or recovery data",
            )
    with source.open("r+b"):  # Check that both workers released the source.
        pass
    report.update(phase="verified", protected_edit=True, read_only=True, match_page=2)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    cli.add_argument("--fixtures-only", action="store_true")
    args = cli.parse_args()
    report = {"phase": "verify package"}
    folder = None
    try:
        if args.fixtures_only:
            fixture()
            print("Verified only the generated protected PDF in memory with MuPDF and PDFium.")
            return
        base = ROOT / "build/password-ui"
        base.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
        print(folder, flush=True)
        run(args.bundle.resolve(strict=True), folder, report)
    except Exception:
        # Never render exceptions, subprocess output or local variables.
        if folder is not None:
            (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise SystemExit("Protected Reader check incomplete.") from None
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print("Confirmed cancel, read-only opening, page 2 search, unchanged input and clean exit.")


if __name__ == "__main__":
    main()
