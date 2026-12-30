"""Opt-in B05 packaged Editor reversal of two linked sheets across page-tree branches."""

import hashlib
import os
from contextlib import closing
from threading import Event
from unittest.mock import patch

import pypdfium2 as pdfium

from core.engine import Session
from core.storage import identity, lock_source
from tests.frozen_page_action import automate, exercise
from tests.frozen_recovery import ROOT, digest, require
from tests.test_reverse_navigation import independent, register
from tests.test_shared_markup import visual
from tools.verify_bundle import check_folder

BASE = ROOT / "build/reverse-ui"
ORDER = [0, 2, 1, 3]


def inspect(path, order):
    # Strict pypdf checks the station labels, bookmarks, targets, page backlinks,
    # attachment and catalog. PDFium independently paints the rotated sheets.
    independent(path, order, legacy=False)
    frames = []
    with closing(pdfium.PdfDocument(path)) as doc:
        require(len(doc) == 4, "Expected four sheets")
        for index in range(4):
            with closing(doc[index]) as page:
                rgb = visual(page, True)
                frames.append(dict(size=rgb.size, sha256=hashlib.sha256(rgb.tobytes()).hexdigest()))
    require(len({f["sha256"] for f in frames}) == 4, "Expected visually distinct sheets")
    return frames


def run(bundle, folder, report):
    require(__debug__, "This test requires Python assertions")
    profile = folder / "profile"
    profile.mkdir()
    source, copy = profile / "Stations.pdf", profile / "Reversed.pdf"
    register(source, legacy=False, nested=True)
    original, stamp = source.read_bytes(), identity(source)
    report.update(source_sha256=digest(source), source_identity=stamp)
    with lock_source(source):
        before = report["before"] = inspect(source, [0, 1, 2, 3])
        if bundle is None:
            with patch.dict(os.environ, LOCALAPPDATA=str(profile)), closing(Session(source)) as doc:
                doc.edit("reverse", 0, Event(), None, first=1, last=2)
                require(not doc.edit("undo", 0, Event(), None)["dirty"], "Undo failed")
                require(doc.edit("redo", 0, Event(), None)["dirty"], "Redo failed")
                doc.save(copy, Event())
        else:
            files = check_folder(bundle)
            report.update(
                editor_sha256=files["Editor.exe"],
                manifest_sha256=digest(bundle / "files.sha256.json"),
            )
            automate(bundle / "Editor.exe", source, report, __file__, "reverse")
        require(identity(source) == stamp and source.read_bytes() == original, "Source changed")
    with source.open("r+b"):  # The worker's source lock should now be gone.
        pass
    require(
        identity(source) == stamp and source.read_bytes() == original, "Original changed on exit"
    )
    require(
        set(profile.glob("*.pdf")) == {source, copy}
        and copy.is_file()
        and not copy.is_symlink()
        and copy.stat().st_nlink == 1
        and not copy.samefile(source),
        "Expected one independent Save copy",
    )
    journal = profile / "PDFToRuleThemAll/Recovery"
    require(
        not any(journal.iterdir()) and not any(profile.glob(".pdf-work-*")),
        "Recovery or staging residue",
    )
    after = inspect(copy, ORDER)
    require(after == [before[i] for i in ORDER], "Wrong order or changed PDFium pixels")
    report.update(after=after, original_after=digest(source), copy_sha256=digest(copy))


def main():
    exercise(__doc__, BASE, run, "reversal")


if __name__ == "__main__":
    main()
