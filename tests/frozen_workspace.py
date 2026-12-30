"""Opt-in packaged Reader workspace check on one generated three-page document.

The second launch opens that same PDF normally. An explicit Restore must add a
separate Reader window at page 2 while preserving the first view at page 1.
Use --fixtures-only for a headless independent PDF and position check.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from contextlib import closing
from io import BytesIO
from pathlib import Path

import psutil
import pypdfium2 as pdfium
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from core.storage import identity, lock_source
from core.workspace_stamp import stamp as workspace_stamp
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/workspace-ui"
SOURCE = "Coastal survey.pdf"
LABELS = ("North pier 318", "South quay 425", "Harbour mouth 561")


def fixture(*, links=False):
    data = BytesIO()
    canvas = Canvas(data, pagesize=(360, 260), invariant=True)
    for i, label in enumerate(LABELS):
        if links and i == 0:
            canvas.linkRect("", "south", (20, 192, 280, 234), thickness=0)
        if links and i == 1:
            canvas.bookmarkPage("south")
        canvas.setFillColorRGB(0.03, 0.2 + i / 10, 0.33)
        canvas.rect(0, 166, 360, 94, fill=1, stroke=0)
        canvas.setFillColorRGB(1, 1, 1)
        canvas.setFont("Helvetica-Bold", 24)
        canvas.drawString(25, 204, label)
        canvas.setFillColorRGB(0.91, 0.35, 0.14)
        canvas.circle(70 + i * 110, 85, 32, fill=1, stroke=0)
        canvas.showPage()
    canvas.save()
    return data.getvalue()


def check_fixture(raw):
    parsed = PdfReader(BytesIO(raw), strict=True)
    hashes = []
    with closing(pdfium.PdfDocument(raw)) as doc:
        require(len(doc) == len(parsed.pages) == 3, "Page count")
        for index, label in enumerate(LABELS):
            require(parsed.pages[index].extract_text().strip() == label, "pypdf page label")
            with closing(doc[index]) as page, closing(page.get_textpage()) as text:
                require(text.get_text_range().strip() == label, "PDFium page label")
                with closing(page.render(scale=2)) as raster:
                    image = raster.to_pil().convert("RGB")
                    require(image.size == (720, 520), "Unexpected fixture size")
                    hashes.append(hashlib.sha256(image.tobytes()).hexdigest())
    require(len(set(hashes)) == 3, "Expected three distinct sheets")
    return hashes


def check_view(view, source, stamp):
    require(
        view
        == dict(
            path=str(source),
            stamp=list(stamp),
            count=3,
            index=1,
            flow=False,
            zoom=4 / 3,
            anchor=view["anchor"],
        ),
        "Unexpected file, position or private fields in the saved view",
    )
    anchor = view["anchor"]
    require(
        len(anchor) == 2
        and all(len(pair) == 2 for pair in anchor)
        and all(type(v) in (int, float) and 0 <= v <= 1 for pair in anchor for v in pair),
        "Invalid position",
    )


def check_slot(source, stamp):
    """Read only the generated profile's protected payload. Never log decrypted data."""
    from core.recovery import _dpapi

    directory = source.parent / "PDFToRuleThemAll/Workspace"
    for folder in (directory.parent, directory):
        require(
            folder.is_dir() and not folder.is_symlink() and not folder.is_junction(),
            "Unexpected workspace directory",
        )
    path = directory / "saved-v1.bin"
    require(
        list(directory.iterdir()) == [path]
        and path.is_file()
        and not path.is_symlink()
        and path.stat().st_nlink == 1
        and 0 < path.stat().st_size <= 320 * 1024,
        "Expected one saved workspace without a lease or staging file",
    )
    blob = path.read_bytes()
    require(
        all(SOURCE.encode(codec) not in blob for codec in ("utf-8", "utf-16-le")),
        "Unprotected fixture name",
    )
    payload = _dpapi(blob, decrypt=True)
    require(0 < len(payload) <= 256 * 1024, "Unexpected workspace payload size")
    snapshot = json.loads(payload)
    view = snapshot["windows"][0]["tabs"][0]
    check_view(view, source, stamp)
    require(
        snapshot
        == dict(schema="reader.workspace.v1", window=0, windows=[dict(tab=0, tabs=[view])]),
        "Expected a single saved tab in one window",
    )
    return hashlib.sha256(blob).hexdigest()


def automate(app, gui, source, phase, handles=()):
    profile = source.parent
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = [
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
        digest(source),
        "-Phase",
        phase,
    ]
    if handles:
        command.extend(["-PrimaryHandle", str(handles[0]), "-RestoredHandle", str(handles[1])])
    log = profile.parent / f"{phase}.log"
    require(gui.is_running() and os.path.samefile(gui.exe(), app), "Reader identity changed")
    with log.open("xb") as output:
        subprocess.run(
            command,
            cwd=profile,
            env=isolated_environment(profile),
            check=True,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=95,
        )
    matched = re.search(
        rb"Confirmed " + phase.encode() + rb" windows=(\d+),(\d+)", log.read_bytes()
    )
    require(matched, "Incomplete window evidence")
    first, second = map(int, matched.groups())
    require(
        first > 0 and first != second and (second > 0) == (phase != "save"),
        "Expected separate Reader windows",
    )
    return first, second


def packaged(bundle, source, stamp, report):
    files = check_folder(bundle)
    app = bundle / "Reader.exe"
    report.update(
        reader_sha256=files[app.name], manifest_sha256=digest(bundle / "files.sha256.json")
    )
    with editor(app, source, report, "save") as (process, gui, _worker):
        report["save"]["window"] = automate(app, gui, source, "save")[0]
        require(process.wait(timeout=10) == 0, "Unexpected first Reader exit")
    saved = report["slot_sha256"] = check_slot(source, stamp)
    with editor(app, source, report, "restore") as (process, gui, worker):
        require(check_slot(source, stamp) == saved, "Starting Reader rewrote the saved workspace")
        handles = automate(app, gui, source, "restore")
        details = report["restore"]
        details.update(windows=handles, positions=[1, 2])
        children = gui.children()
        require(len(children) == 2 and worker in children, "Expected two document workers")
        other = next(child for child in children if child != worker)
        args = other.cmdline()
        require(
            os.path.samefile(other.exe(), app)
            and "--multiprocessing-fork" in args
            and f"parent_pid={gui.pid}" in args,
            "Unexpected process for the additional Reader",
        )
        details.update(second_worker_pid=other.pid, second_worker_started=other.create_time())
        require(check_slot(source, stamp) == saved, "Restoration replaced the saved workspace")
        require(automate(app, gui, source, "forget", handles) == handles, "Reader windows changed")
        require(process.wait(timeout=10) == 0, "Unexpected second Reader exit")
        _, alive = psutil.wait_procs([other], timeout=10)
        require(not alive, "Restored document worker survived Reader")
        details.update(second_worker_released=True)


def check_private_slot(source, stamp):
    """Exercise the record oracle on the generated profile only, without starting Reader."""
    from unittest.mock import patch

    from core.workspace_store import exclusive

    view = dict(
        path=str(source),
        stamp=list(stamp),
        count=3,
        index=1,
        zoom=4 / 3,
        flow=False,
        anchor=[[0.5, 0.5], [0.5, 0.5]],
    )
    with patch.dict(os.environ, LOCALAPPDATA=str(source.parent)):
        with exclusive() as slot:
            require(not slot.exists(), "Expected a fresh profile")
            slot.save(
                dict(schema="reader.workspace.v1", window=0, windows=[dict(tab=0, tabs=[view])])
            )
        check_slot(source, stamp)
        with exclusive() as slot:
            slot.forget()


def run(bundle, folder, report):
    profile = folder / "profile"
    profile.mkdir()
    source = profile / SOURCE
    original = fixture()
    with source.open("xb") as stream:
        stream.write(original)
    sha = digest(source)
    with lock_source(source) as held:
        stamp = workspace_stamp(held, source)
        report.update(source_stamp=stamp, source_sha256=sha, rgb_sha256=check_fixture(original))
        if bundle is not None:
            packaged(bundle, source, stamp, report)
        else:
            check_private_slot(source, stamp)
        require(workspace_stamp(held, source) == stamp and digest(source) == sha, "Source changed")
    with source.open("r+b") as file:
        require(identity(source) == stamp[:4] and file.read() == original, "Source changed on exit")
    for name in ("Workspace", "Recovery"):
        container = profile / "PDFToRuleThemAll" / name
        require(not container.exists() or not any(container.iterdir()), f"{name} residue")
    require(
        set(profile.rglob("*.pdf")) == {source}
        and not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*")),
        "Unexpected document output",
    )
    report.update(original_after=digest(source))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument("--fixtures-only", action="store_true")
    args = parser.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = {"fixtures_only": args.fixtures_only}
    try:
        run(None if args.fixtures_only else args.bundle.resolve(strict=True), folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    name = "fixtures.json" if args.fixtures_only else "verified.json"
    (folder / name).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified workspace fixture." if args.fixtures_only else "Verified Reader workspace.")


if __name__ == "__main__":
    main()
