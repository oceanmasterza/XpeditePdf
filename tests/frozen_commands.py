"""Opt-in U02 packaged command palette test on a generated Reader document.

--fixtures-only independently checks the three sheets and the temporary
rotation checkpoint. No application windows or native automation are needed.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

from core.recovery import _dpapi, _history_digest
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tests.frozen_workspace import check_fixture, fixture
from tools.verify_bundle import check_folder

BASE = ROOT / "build/commands-ui"
SOURCE = "Station register.pdf"


def checkpoint(source, stamp):
    """Confirm the exact edit and page in this test's active, source-bound journal."""
    folder = source.parent / "PDFToRuleThemAll/Recovery"
    for path in (folder.parent, folder):
        require(
            path.is_dir() and not path.is_symlink() and not path.is_junction(),
            "Unexpected recovery directory",
        )
    (record,) = folder.glob("*.dpapi")
    name = os.path.normcase(source)
    prefix = hashlib.sha256(name.encode()).hexdigest()[:32]
    version = hashlib.sha256(json.dumps(stamp).encode()).hexdigest()[:32]
    token = re.fullmatch(f"{prefix}-{version}-" + r"([0-9a-f]{32})\.dpapi", record.name)
    require(
        token
        and record.is_file()
        and not record.is_symlink()
        and record.stat().st_nlink == 1
        and 0 < record.stat().st_size <= 65536
        and set(folder.iterdir()) == {record, record.with_suffix(".lock")},
        "Unexpected checkpoint or lease",
    )
    protected = record.read_bytes()
    data = json.loads(_dpapi(protected, decrypt=True))
    expected = [dict(kind="rotate", page=1, angle=90)]
    require(
        data["source"] == name
        and data["stamp"] == list(stamp)
        and data["id"] == token[1]
        and data["past"] == expected
        and data["history_sha256"] == _history_digest(expected),
        "Expected exactly one clockwise turn on page 2",
    )
    return dict(sha256=hashlib.sha256(protected).hexdigest(), page=2, degrees=90)


def check_oracle(source, stamp):
    """Generate a real checkpoint only in the fresh fixture profile."""
    from core.engine import Session

    with (
        patch.dict(os.environ, LOCALAPPDATA=str(source.parent)),
        closing(Session(source)) as session,
    ):
        session.edit("rotate", 1, Event(), None, angle=90)
        require([page.rotation for page in session.doc] == [0, 90, 0], "Unexpected rotation")
        proof = checkpoint(source, stamp)
        state = session.edit("undo", 1, Event(), None)
        require(not state["dirty"] and state["redo"], "Undo left a change pending")
        require([page.rotation for page in session.doc] == [0, 0, 0], "Unexpected undo result")
        return proof


def automate(app, gui, source, phase, sha, previous_window=None, *, links=False):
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
        sha,
        "-Phase",
        phase,
    ]
    if previous_window:
        command.extend(["-PreviousWindow", str(previous_window)])
    if links:
        command.append("-PageLinks")
    log = profile.parent / f"{phase}.log"
    require(gui.is_running() and os.path.samefile(gui.exe(), app), "Lost the owned Reader")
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
    match = re.search(rb"Confirmed " + phase.encode() + rb" palette handle=(\d+)", log.read_bytes())
    require(match and int(match[1]), "Incomplete command palette evidence")
    return int(match[1])


def follow_edited_link(bundle, output, report):
    """Use a fresh Reader profile so no Editor session can supply the destination."""
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    profile = folder / "profile"
    profile.mkdir()
    source = profile / SOURCE
    source.write_bytes(output.read_bytes())
    sha = digest(output)
    require(digest(source) == sha, "Reader input differs from saved edit")
    report.update(reader_run=folder.name, reader_input=sha)
    app = bundle / "Reader.exe"
    with lock_source(source):
        stamp = identity(source)
        with editor(app, source, report, "reader") as (proc, gui, _):
            report["window"] = automate(app, gui, source, "follow", sha)
            require(proc.wait(timeout=10) == 0, "Unexpected Reader exit")
        require(identity(source) == stamp and digest(source) == sha, "Reader changed input")
    require(
        not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*"))
        and set(profile.rglob("*.pdf")) == {source},
        "Reader left unexpected output",
    )
    print("Verified saved link in Reader, pages 1 -> 3 -> 1 -> 3.", flush=True)


def linked_fixture():
    from io import BytesIO

    from pypdf import PdfReader

    data = fixture(links=True)
    reader = PdfReader(BytesIO(data), strict=True)
    (link,) = reader.pages[0]["/Annots"]
    annotation = link.get_object()
    require(
        annotation["/Subtype"] == "/Link"
        and annotation["/Dest"][0] == reader.pages[1].indirect_reference
        and annotation["/Dest"][1] == "/Fit"
        and "/A" not in annotation,
        "Expected one internal destination to page two",
    )
    return data


def run(bundle, folder, report, *, links=False, reference=None):
    profile = folder / "profile"
    profile.mkdir()
    original = linked_fixture() if links else fixture()
    source = profile / SOURCE
    with source.open("xb") as stream:
        stream.write(original)
    stamp, sha = identity(source), digest(source)
    report.update(source_identity=stamp, source_sha256=sha, rgb_sha256=check_fixture(original))
    with lock_source(source):
        if bundle is None:
            report["checkpoint"] = check_oracle(source, stamp)
        else:
            if reference:
                from tests.frozen_bridge import installed_files

                files = installed_files(bundle, reference.resolve(strict=True))
            else:
                files = check_folder(bundle)
            app = bundle / "Reader.exe"
            report.update(
                reader_sha256=files[app.name],
                manifest_sha256=digest(bundle / "files.sha256.json"),
            )
            with editor(app, source, report, "reader") as (process, gui, worker):
                handle = report["window"] = automate(app, gui, source, "rotate", sha, links=links)
                report["checkpoint"] = checkpoint(source, stamp)
                require(identity(source) == stamp and digest(source) == sha, "Source changed")
                require(
                    worker.is_running() and gui.children() == [worker],
                    "Switching to Edit replaced the original document worker",
                )
                require(
                    automate(app, gui, source, "undo", sha, handle) == handle,
                    "Reader window changed",
                )
                require(process.wait(timeout=10) == 0, "Unexpected Reader exit")
        require(identity(source) == stamp and digest(source) == sha, "Source changed after Undo")
    with source.open("r+b") as unlocked:
        require(identity(source) == stamp and unlocked.read() == original, "Changed on close")
    journal = profile / "PDFToRuleThemAll/Recovery"
    require(
        not any(journal.iterdir())
        and not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*"))
        and set(profile.rglob("*.pdf")) == {source},
        "Unexpected output, recovery or staging data",
    )
    report.update(original_after=digest(source))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    parser.add_argument("--fixtures-only", action="store_true")
    parser.add_argument("--page-links", action="store_true")
    parser.add_argument("--installed-reference", type=Path)
    args = parser.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = {"fixtures_only": args.fixtures_only, "page_links": args.page_links}
    try:
        run(
            None if args.fixtures_only else args.bundle.resolve(strict=True),
            folder,
            report,
            links=args.page_links,
            reference=args.installed_reference,
        )
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
    name = "fixtures.json" if args.fixtures_only else "verified.json"
    (folder / name).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Verified command fixture." if args.fixtures_only else "Verified Reader command palette.")


if __name__ == "__main__":
    main()
