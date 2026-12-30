"""Opt-in Windows UIA verification of packaged Editor crash recovery.

Only the generated OCR ledger is accepted. Never pass a user document or PID.
The interrupt uses the original creation handle of our own first Editor process.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zlib
from contextlib import closing, contextmanager
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "build/recovery-ui"
SCANS = (1, 3, 5, 9)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_pdf(path, expected, *, searchable):
    """Compare both readers to ground truth, returning page geometry and RGB hashes."""
    import pypdfium2 as pdfium
    from pypdf import PdfReader

    pages = []
    with path.open("rb") as stream, closing(pdfium.PdfDocument(path)) as doc:
        strict = PdfReader(stream, strict=True)
        require(len(strict.pages) == len(doc) == 9, "Unexpected number of pages")
        for i, page in enumerate(strict.pages, 1):
            truth = expected.get(i, "") if searchable or i not in SCANS else ""
            require(" ".join(page.extract_text().split()) == truth, f"pypdf text on page {i}")
            with closing(doc[i - 1]) as sheet, closing(sheet.get_textpage()) as text:
                actual = " ".join(text.get_text_range().split())
                require(actual == truth, f"PDFium text on page {i}")
                if searchable and i in SCANS:
                    with closing(text.search(f"Invoice number {8200 + i}")) as query:
                        require(query.get_next() and query.get_next() is None, f"Invoice {i}")
                with closing(sheet.render(scale=96 / 72, draw_annots=True)) as image:
                    pages.append(
                        dict(
                            size=sheet.get_size(),
                            rotation=sheet.get_rotation(),
                            pixels=hashlib.sha256(image.buffer).hexdigest(),
                        )
                    )
    return pages


def checkpoint(source, stamp, expected, *, active):
    """Read only this generated fixture's bound checkpoint. Never log its plaintext."""
    from core.recovery import _dpapi

    folder = source.parent / "PDFToRuleThemAll/Recovery"
    for path in (folder.parent, folder):
        require(
            path.is_dir() and not path.is_symlink() and not path.is_junction(),
            "Unexpected recovery path",
        )
    files = list(folder.glob("*.dpapi"))
    require(len(files) == 1, "Expected one recovery journal")
    path = files[0]
    name = os.path.normcase(source)
    prefix = hashlib.sha256(name.encode()).hexdigest()[:32]
    version = hashlib.sha256(json.dumps(stamp).encode()).hexdigest()[:32]
    match = re.fullmatch(prefix + "-" + version + r"-([0-9a-f]{32})\.dpapi", path.name)
    require(
        match and path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1,
        "Unexpected journal identity",
    )
    entries = {path, path.with_suffix(".lock")} if active else {path}
    require(0 < path.stat().st_size <= 2**20, "Unexpected checkpoint size")
    data = path.read_bytes()
    magic = b"AstraMedia\x02\n"
    sliced = data.startswith(magic)
    if sliced:
        offset = len(magic)
        size = int.from_bytes(data[offset : offset + 4], "big")
        offset += 4
        require(0 < size < len(data) - offset, "Bad manifest length")
        payload = json.loads(_dpapi(data[offset : offset + size], decrypt=True))
        offset += size
        require(payload["format"] == 3, "Expected stored OCR pages")
        if active:
            (store,) = folder.glob(".history-*")
            entries.add(store)
        records = []
        for size, digest, protected in payload["images"]:
            require(0 < size <= len(data) - offset, "Bad page length")
            block = data[offset : offset + size]
            offset += size
            require(hashlib.sha256(block).hexdigest() == protected, "Protected page mismatch")
            raw = _dpapi(block, decrypt=True)
            require(hashlib.sha256(raw).hexdigest() == digest, "Compressed page mismatch")
            unpack = zlib.decompressobj()
            words = unpack.decompress(raw, 2**20)
            require(unpack.eof and not unpack.unused_data, "Incomplete OCR page")
            records.append(json.loads(words))
        require(offset == len(data) and len(records) == len(SCANS), "Unexpected OCR record count")
    else:
        payload = json.loads(_dpapi(data, decrypt=True))
    require(set(folder.iterdir()) == entries, "Unexpected lease or temporary journal")
    require(
        payload["id"] == match[1] and payload["source"] == name and payload["stamp"] == list(stamp),
        "Wrong protected checkpoint",
    )
    (op,) = payload["past"]
    require(
        (op["kind"], op["page"], op["last"], op["language"]) == ("ocr_range", 0, 8, "eng"),
        "Expected one English OCR operation",
    )
    for page, layer in zip(SCANS, op["layers"], strict=True):
        words = layer["words"]
        if sliced:
            require(type(words) is int and 0 <= words < len(records), "Bad page reference")
            words = records[words]
        text = " ".join(word["text"] for word in words)
        require(layer["page"] == page - 1 and text == expected[page], "Unexpected OCR layer")
    return dict(
        format=payload["format"],
        token=match[1][:8],
        bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )


def isolated_environment(profile):
    env = dict(
        os.environ,
        LOCALAPPDATA=str(profile),
        APPDATA=str(profile),
        TMP=str(profile),
        TEMP=str(profile),
    )
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM", "SBK_EMBED"):
        env.pop(key, None)
    return env


def automate(phase, app, gui, profile, token=None):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    cmd = [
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
    ]
    if token:
        cmd.extend(["-Token", token])
    log = profile.parent / f"{phase}.log"
    require(gui.is_running(), "The test process stopped")
    with log.open("xb") as output:
        subprocess.run(
            cmd,
            cwd=profile,
            env=isolated_environment(profile),
            check=True,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=100,
        )
    require(f"Confirmed {phase}".encode() in log.read_bytes(), "Incomplete automation log")


def identify_worker(gui, app):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        children = gui.children()
        if children:
            (worker,) = children
            args = worker.cmdline()
            require(
                os.path.samefile(worker.exe(), app)
                and "--multiprocessing-fork" in args
                and f"parent_pid={gui.pid}" in args,
                "Unexpected Editor worker",
            )
            return worker
        time.sleep(0.05)
    raise TimeoutError("Editor did not start a document worker")


@contextmanager
def editor(app, source, report, stage, *, profile=None):
    profile = source.parent if profile is None else profile
    log = profile.parent / f"{stage}-editor.log"
    details = report[stage] = {}
    with log.open("xb") as diagnostics:
        proc = subprocess.Popen(
            [app, source],
            cwd=profile,
            env=isolated_environment(profile),
            stdout=diagnostics,
            stderr=subprocess.STDOUT,
        )
    worker = None
    try:
        gui = psutil.Process(proc.pid)
        details.update(pid=gui.pid, started=gui.create_time())
        require(
            os.path.samefile(gui.exe(), app) and gui.cmdline()[1:] == [str(source)],
            "Unexpected Editor command",
        )
        worker = identify_worker(gui, app)
        details.update(worker_pid=worker.pid, worker_started=worker.create_time())
        yield proc, gui, worker
    finally:
        if proc.poll() is None:
            # Only failure cleanup reaches this branch. Never terminate by name or PID.
            details["failure_cleanup"] = True
            proc.kill()
        details["exit"] = proc.wait(timeout=10)
        if worker:
            _, alive = psutil.wait_procs([worker], timeout=10)
            details["worker_released"] = not alive
            require(not alive, "Document worker survived its Editor")
    require(b"Traceback (most recent call last)" not in log.read_bytes(), "Editor raised")
    require(not details.get("failure_cleanup"), "Unexpectedly live Editor at end of phase")


def run(bundle, folder, report):
    from benchmarks.ocr_range import generate
    from core.storage import identity, lock_source
    from tools.verify_bundle import check_folder

    report["phase"] = "verify package"
    files = check_folder(bundle)
    app = bundle / "Editor.exe"
    report.update(
        editor_sha256=files["Editor.exe"],
        files_verified=len(files),
        manifest_sha256=digest(bundle / "files.sha256.json"),
    )
    profile = folder / "profile"
    profile.mkdir()
    source = profile / "Recovery ledger.pdf"
    copy = profile / "Searchable.pdf"
    report["phase"] = "generate"
    expected = generate(source)
    stamp, sha = identity(source), digest(source)
    report.update(source_sha256=sha, source_identity=stamp)
    original = check_pdf(source, expected, searchable=False)
    require(not os.path.lexists(copy), "Expected fresh destination")

    def unchanged():
        require(identity(source) == stamp and digest(source) == sha, "Original changed")

    report["phase"] = "recognize"
    with lock_source(source), editor(app, source, report, "first") as (proc, gui, worker):
        automate("ocr", app, gui, profile)
        journal = report["checkpoint"] = checkpoint(source, stamp, expected, active=True)
        unchanged()
        require(
            proc.poll() is None and gui.is_running() and gui.children(recursive=True) == [worker],
            "Expected just the original test Editor and its idle worker",
        )
        require(not os.path.lexists(copy), "Unexpected output before interruption")
        report["phase"] = "interrupt"
        proc.kill()
        require(proc.wait(timeout=10) != 0, "Editor did not exit abnormally")
    # A lingering source read-share lock must prevent this writable reopen.
    with source.open("r+b"):
        pass
    unchanged()
    require(
        checkpoint(source, stamp, expected, active=False) == journal,
        "Abandoned checkpoint or exclusive lease mismatch",
    )
    report["abandoned"] = True

    report["phase"] = "restore"
    with lock_source(source), editor(app, source, report, "second") as (proc, gui, worker):
        automate("restore", app, gui, profile, journal["token"])
        require(
            worker.is_running() and checkpoint(source, stamp, expected, active=True) == journal,
            "Restored checkpoint changed or not reclaimed",
        )
        report["reclaimed"] = True
        unchanged()
        report["phase"] = "save"
        automate("save", app, gui, profile)
        require(proc.wait(timeout=10) == 0, "Restored Editor did not close normally")
    report["phase"] = "independent verification"
    unchanged()
    require(
        not list(profile.rglob("*.dpapi"))
        and not list(profile.glob(".pdf-work-*"))
        and not list((profile / "PDFToRuleThemAll/Recovery").iterdir()),
        "Unexpected journal, lock or staging residue",
    )
    require(
        copy.is_file()
        and not copy.is_symlink()
        and copy.stat().st_nlink == 1
        and not copy.samefile(source),
        "Expected independent saved file",
    )
    saved = check_pdf(copy, expected, searchable=True)
    require(saved == original, "A page changed visually or geometrically")
    report.update(
        phase="verified",
        saved_sha256=digest(copy),
        original_after_sha256=digest(source),
        pages=saved,
        invoice_hits=list(SCANS),
        recovery_empty=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = {}
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified recovery, searchable text and all nine original page appearances.")


if __name__ == "__main__":
    main()
