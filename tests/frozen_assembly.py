"""Verify selected insertion, undo, redo and uneven splits on the private desktop."""

import argparse
import json
import os
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path

import pypdfium2 as pdfium

from core.storage import identity, lock_source
from tests.frozen_bridge import installed_files
from tests.frozen_management import BASE, TITLES, automate, generate, snapshot
from tests.frozen_recovery import digest, editor, require
from tests.private_desktop import current
from tools.verify_bundle import check_folder


def run(bundle, folder, reference, report):
    files = installed_files(bundle, reference) if reference else check_folder(bundle)
    report.update(editor_sha256=files["Editor.exe"], installed=bool(reference))
    profile = folder / "profile"
    profile.mkdir()
    primary, extra = generate(profile)
    with ExitStack() as stack:

        def stamps():
            return [(identity(p), digest(p)) for p in (primary, extra)]

        for path in (primary, extra):
            stack.enter_context(lock_source(path))
        before = stamps()
        original = snapshot(primary, TITLES[:3]) + snapshot(extra, TITLES[3:])
        expected = [original[i] for i in (0, 4, 1, 2)]
        names = [p["title"] for p in expected]
        app = bundle / "Editor.exe"
        with editor(app, primary, report, "assembly") as (proc, gui, _):
            automate("assembly", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Editor exit")
        created = {p: (identity(p), digest(p)) for p in (profile / "Packet - split").iterdir()}
        require(len(created) == 3, "Expected three new PDFs before collision")
        with editor(app, primary, report, "collision") as (proc, gui, _):
            automate("collision", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Collision Editor exit")
        require(
            all((identity(p), digest(p)) == record for p, record in created.items()),
            "Existing part replaced",
        )
        require(stamps() == before, "Input files changed")
    result = profile / "Combined.pdf"
    require(snapshot(result, names) == expected, "Inserted copy differs")
    parts = profile / "Packet - split"
    outputs = {
        "Pages-001.pdf": (0, 1),
        "Pages-002-003.pdf": (1, 3),
        "Pages-004.pdf": (3, 4),
    }
    require({p.name for p in parts.iterdir()} == set(outputs), "Unexpected split contents")
    for name, (start, stop) in outputs.items():
        require(
            snapshot(parts / name, names[start:stop]) == expected[start:stop],
            f"Changed pages in {name}",
        )
    require(
        set(profile.rglob("*.pdf"))
        == {primary, extra, result, *(parts / name for name in outputs)},
        "Unexpected PDF",
    )
    require(
        not list(profile.rglob("*.dpapi")) and not list(profile.rglob(".pdf-work-*")),
        "Journal or staging residue",
    )
    report.update(
        inputs=before,
        pages=expected,
        outputs={p.name: digest(p) for p in (result, *parts.iterdir())},
    )


def organise(bundle, folder, reference, report):
    files = installed_files(bundle, reference) if reference else check_folder(bundle)
    report.update(editor_sha256=files["Editor.exe"], installed=bool(reference))
    profile = folder / "profile"
    profile.mkdir()
    primary, extra = generate(profile)
    app = bundle / "Editor.exe"
    with lock_source(primary), lock_source(extra):
        before = [(identity(p), digest(p)) for p in (primary, extra)]
        original = snapshot(primary, TITLES[:3])
        with editor(app, primary, report, "organise") as (proc, gui, _):
            automate("organise", app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Editor exit")
        require(before == [(identity(p), digest(p)) for p in (primary, extra)], "Changed input")
    result = profile / "Organised.pdf"
    pages = snapshot(result, [TITLES[i] for i in (1, 0, 2)])
    require(pages[0] == original[1] and pages[2] == original[2], "Changed unselected page")
    resized = pages[1]
    require(resized["rotation"] == 0 and resized["size"] == (434, 358), "Wrong paper")
    require(resized["boxes"][:2] == [(0, 0, 434, 358)] * 2, "Wrong media or crop")
    with (
        closing(pdfium.PdfDocument(result)) as doc,
        closing(doc[1]) as page,
        closing(page.render()) as raster,
    ):
        image = raster.to_pil().convert("RGB")
        for point, expected in (
            ((25, 120), (255, 255, 255)),
            ((200, 120), (42, 89, 140)),
            ((148, 240), (204, 77, 26)),
        ):
            require(
                max(abs(a - b) for a, b in zip(image.getpixel(point), expected, strict=True)) <= 2,
                "Resized artwork or margins changed",
            )
    require(set(profile.rglob("*.pdf")) == {primary, extra, result}, "Unexpected PDF")
    require(
        not list(profile.rglob("*.dpapi")) and not list(profile.rglob(".pdf-work-*")),
        "Staging residue",
    )
    report.update(inputs=before, pages=pages, output=digest(result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--installed-reference", type=Path)
    parser.add_argument("--organise", action="store_true")
    args = parser.parse_args()
    desktop = os.environ.get("ASTRA_CHECK_DESKTOP", "")
    require(desktop.startswith("AstraCheck") and current() == desktop, "Private desktop required")
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="organise-" if args.organise else "assembly-"))
    print(folder, flush=True)
    report = {}
    try:
        check = organise if args.organise else run
        check(args.bundle.resolve(strict=True), folder, args.installed_reference, report)
    except Exception as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    if args.organise:
        print("Verified moved page, resized sheet, text, unchanged neighbours and markup.")
        return
    print("Verified inserted page, undo, redo, three unequal parts, pixels, boxes and markup.")


if __name__ == "__main__":
    main()
