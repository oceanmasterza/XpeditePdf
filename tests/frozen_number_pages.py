"""Opt-in A12 packaged test of an undoable fixed page range."""

import hashlib
import os
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import ImageChops
from pypdf import PdfReader

from core.engine import Session
from core.storage import identity, lock_source
from tests.frozen_page_action import automate, exercise
from tests.frozen_recovery import ROOT, digest, require
from tests.test_shared_markup import visual
from tools.verify_bundle import check_folder

BASE = ROOT / "build/numbering-ui"
SETTINGS = dict(
    first=1, last=4, start=99, digits=4, prefix="REV-", suffix="/A", position="bottom-center"
)


def make_document(source):
    with pdf.open() as fixture:
        for index in range(5):
            page = fixture.new_page(width=612, height=792)
            page.draw_rect((122, 202, 480, 306), color=(0, 0.5, 0.5), fill=(0.9, 0.98, 1))
            page.insert_text((150, 258), f"Harbour report {index + 1}", fontsize=20)
            page.set_cropbox(pdf.Rect(30, 15, 580, 757))
            page.set_rotation(index % 4 * 90)
        fixture.save(source)


def inspect(source, result):
    changes = []
    with (
        PdfReader(source, strict=True) as before,
        PdfReader(result, strict=True) as after,
        closing(pdfium.PdfDocument(source)) as first,
        closing(pdfium.PdfDocument(result)) as second,
    ):
        require(len(after.pages) == len(second) == 5, "Wrong page count")
        for i, label in enumerate(["", "REV-0099/A", "REV-0100/A", "REV-0101/A", ""]):
            a, b = before.pages[i], after.pages[i]
            require(
                (a.rotation, tuple(a.mediabox), tuple(a.cropbox))
                == (b.rotation, tuple(b.mediabox), tuple(b.cropbox)),
                "Geometry changed",
            )
            require(
                b.extract_text().split() == (a.extract_text() + " " + label).split(),
                "Wrong page text or order",
            )
            with closing(first[i]) as left, closing(second[i]) as right:
                width, height = left.get_size()
                x, y = visual(left, True), visual(right, True)
                require(x.size == y.size, "Frame size changed")
                area = ImageChops.difference(x, y).getbbox()
                if label:
                    require(area, "No visible number")
                    x0, t, x1, bottom = area
                    scale = y.height / height
                    require(
                        (height - 46) * scale <= t < bottom <= (height - 26) * scale
                        and abs((x0 + x1) / scale - width) < 4,
                        "Number misplaced or unexpected pixels changed",
                    )
                else:
                    require(area is None, "An unselected page changed")
                changes.append(dict(label=label, changed_bounds=area))
    return changes


def inspect_running(source, result):
    changes = []
    with (
        PdfReader(source, strict=True) as before,
        PdfReader(result, strict=True) as after,
        closing(pdfium.PdfDocument(source)) as first,
        closing(pdfium.PdfDocument(result)) as second,
    ):
        require(len(after.pages) == len(second) == 5, "Wrong page count")
        for i, page in enumerate(after.pages):
            base = before.pages[i]
            require(
                (page.rotation, tuple(page.cropbox)) == (base.rotation, tuple(base.cropbox)),
                "Changed geometry",
            )
            extra = f" DRAFT Page {i + 1} of 5" if i else ""
            require(
                page.extract_text().split() == (base.extract_text() + extra).split(),
                "Wrong running text",
            )
            with closing(first[i]) as left, closing(second[i]) as right:
                a, b = visual(left, True), visual(right, True)
                delta = ImageChops.difference(a, b)
                if i:
                    edge = round(50 * b.height / right.get_size()[1])
                    require(delta.crop((0, 0, b.width, edge)).getbbox(), "Missing header")
                    require(
                        delta.crop((0, edge, b.width, b.height - edge)).getbbox(),
                        "Missing watermark",
                    )
                else:
                    require(delta.getbbox() is None, "First page pixels changed after removal")
                changes.append(
                    dict(
                        page=i + 1,
                        changed_bounds=delta.getbbox(),
                        render_sha256=hashlib.sha256(b.tobytes()).hexdigest(),
                        text_sha256=hashlib.sha256(page.extract_text().encode()).hexdigest(),
                    )
                )
    return changes


def run(bundle, folder, report):
    running = os.environ.get("ASTRA_RUNNING_TEXT") == "1"
    if running and bundle is not None:
        from tests.private_desktop import verify_runner

        require(os.environ.get("ASTRA_CHECK_DESKTOP"), "Run on the isolated desktop only")
        verify_runner()
    profile = folder / "profile"
    profile.mkdir()
    source, copy = profile / "Harbour.pdf", profile / "Numbered.pdf"
    make_document(source)
    original, stamp = source.read_bytes(), identity(source)
    report.update(source_sha256=digest(source), source_identity=stamp)
    with lock_source(source):
        if bundle is None:
            with patch.dict(os.environ, LOCALAPPDATA=str(profile)), closing(Session(source)) as doc:
                if running:
                    doc.edit(
                        "number_pages",
                        0,
                        Event(),
                        None,
                        first=0,
                        last=5,
                        watermark="DRAFT",
                        angle=30,
                        opacity=20,
                    )
                    doc.edit("number_pages", 0, Event(), None, first=0, last=1, remove="watermark")
                    doc.edit(
                        "number_pages",
                        0,
                        Event(),
                        None,
                        first=1,
                        last=5,
                        position="top-left",
                        template="Page {page} of {pages}",
                    )
                else:
                    doc.edit("number_pages", 0, Event(), None, **SETTINGS)
                require(doc.edit("undo", 0, Event(), None)["dirty"] == running, "Undo failed")
                require(doc.edit("redo", 0, Event(), None)["dirty"], "Redo failed")
                if running and os.getenv("ASTRA_EDIT_HISTORY") == "1":
                    for step in (0, 3):
                        state = doc.edit(
                            "restore_step", 0, Event(), None, revision=doc.revision, step=step
                        )
                        require(state["dirty"] == bool(step), "History restore failed")
                if running and os.getenv("ASTRA_SAVED_VERSIONS") == "1":
                    from core.versions import manage

                    manage(
                        doc, Event(), revision=doc.revision, command="keep", label="Harbour issue"
                    )
                doc.save(copy, Event())
        else:
            reference = os.environ.get("ASTRA_NUMBERING_REFERENCE")
            if reference:
                from tests.frozen_bridge import installed_files

                files = installed_files(bundle, Path(reference).resolve(strict=True))
            else:
                files = check_folder(bundle)
            report.update(editor_sha256=files["Editor.exe"], files_verified=len(files))
            automate(bundle / "Editor.exe", source, report, __file__, "numbering")
        require(identity(source) == stamp and source.read_bytes() == original, "Original changed")
        require(
            set(profile.glob("*.pdf")) == {source, copy}
            and copy.is_file()
            and not copy.is_symlink()
            and copy.stat().st_nlink == 1
            and not copy.samefile(source),
            "Expected a single new independent PDF",
        )
        with lock_source(copy):
            report.update(
                changes=(inspect_running if running else inspect)(source, copy),
                copy_sha256=digest(copy),
            )
    if running and os.getenv("ASTRA_SAVED_VERSIONS") == "1":
        saved = profile / "PDFToRuleThemAll/Versions"
        (version,) = saved.glob("*.dpapi")
        require(
            not version.is_symlink() and version.stat().st_nlink == 1, "Unexpected version file"
        )
        require(b"Harbour issue" not in version.read_bytes(), "Version name in plain text")
        restored = profile / "Restored.pdf"
        with lock_source(source):
            if bundle is None:
                from core.compare import scan

                with (
                    patch.dict(os.environ, LOCALAPPDATA=str(profile)),
                    closing(Session(source)) as reopened,
                ):
                    (item,) = manage(reopened, Event(), revision=reopened.revision)["rows"]
                    selection = dict(token=item["id"], label=item["label"])
                    if os.getenv("ASTRA_COMPARE_VERSION") == "1":
                        summary = scan(
                            reopened,
                            Event(),
                            None,
                            revision=reopened.revision,
                            path=dict(version=item["id"], label=item["label"]),
                        )
                        require(
                            summary["codes"] == "=DDDD" and not reopened.state()["dirty"],
                            "Expected four visible differences",
                        )
                        report["version_codes"] = summary["codes"]
                    manage(
                        reopened,
                        Event(),
                        revision=reopened.revision,
                        command="restore",
                        **selection,
                    )
                    manage(
                        reopened, Event(), revision=reopened.revision, command="remove", **selection
                    )
                    reopened.save(restored, Event())
            else:
                automate(
                    bundle / "Editor.exe",
                    source,
                    report,
                    Path(__file__).with_name("frozen_versions.ps1"),
                    "versions",
                    log_name="restore.log",
                )
                if os.getenv("ASTRA_COMPARE_VERSION") == "1":
                    require(
                        b"Confirmed comparison with four visible differences before restore"
                        in (folder / "restore.log").read_bytes(),
                        "Version comparison was not verified",
                    )
            require(not any(saved.iterdir()), "Unexpected version residue")
            require(
                set(profile.glob("*.pdf")) == {source, copy, restored}
                and not restored.is_symlink()
                and restored.stat().st_nlink == 1,
                "Unexpected restore files",
            )
            with lock_source(restored):
                report["restored_changes"] = inspect_running(source, restored)
                require(
                    report["restored_changes"] == report["changes"], "Saved version looks different"
                )
    for path in (copy, source):
        with path.open("r+b"):
            pass
    journal = profile / "PDFToRuleThemAll/Recovery"
    require(
        not any(journal.iterdir()) and not any(profile.glob(".pdf-work-*")), "Unexpected residue"
    )
    require(
        identity(source) == stamp and source.read_bytes() == original, "Original changed on exit"
    )


if __name__ == "__main__":
    exercise(
        __doc__,
        BASE,
        run,
        "running text" if os.environ.get("ASTRA_RUNNING_TEXT") == "1" else "page numbering",
    )
