"""Verify packaged typography and artwork edits in isolated Windows profiles."""

import argparse
import json
import os
import tempfile
from pathlib import Path

from benchmarks.reflow import sheet
from core.storage import identity, lock_source
from tests.frozen_management import automate
from tests.frozen_recovery import ROOT, digest, editor, require
from tests.test_reflow_reference import compare
from tools.verify_bundle import check_folder

LAYOUT_PHASES = (
    "phraselink",
    "wordlink",
    "rowresize",
    "showlayers",
    "tint",
    "artpaint",
    "imagepaint",
    "retarget",
    "rowlines",
    "rowblank",
    "linked",
)
SIGN_PHASES = ("signature", "resign")
STACK_PHASES = ("bindpaths", "raisegroup", "shiftgroup", "releasepaths")
VECTOR_PHASES = ("group", "handle", "endpoint", "guides", "gauge", "corner")


def check_signature(phase, source, output):
    """Check synthetic ink via independent PDF structure and rendered differences."""
    from contextlib import closing

    import pypdfium2 as pdfium
    from PIL import ImageChops
    from pypdf import PdfReader

    def render(path, marks):
        with (
            closing(pdfium.PdfDocument(path)) as doc,
            closing(doc[0]) as page,
            closing(page.render(scale=3, draw_annots=marks)) as bitmap,
        ):
            return bitmap.to_pil().convert("RGB")

    count = SIGN_PHASES.index(phase) + 1
    with closing(PdfReader(output, strict=True)) as reader:
        require(
            len(reader.pages) == 1 and "/AcroForm" not in reader.trailer["/Root"],
            "Unexpected form or page",
        )
        refs = reader.pages[0]["/Annots"]
        require(len(refs) == count, "Unexpected annotation count")
        for i, ref in enumerate(refs):
            mark = ref.get_object()
            require(
                mark["/Subtype"] == "/Ink" and mark["/F"] == 4 and "/AP" in mark,
                "Expected printable ink",
            )
            require(
                mark["/Contents"]
                == "Visual signature only. Editable PDF ink provides no certificate or identity verification.",
                "Missing ink warning",
            )
            left, top, width = ((100, 95, 184), (320, 280, 148))[i]
            x, y = left + width / 2, top + width / 6
            step = (width - 4) / 360
            expected = [(x + j * step, 386 - y) for j in range(17)]
            expected.extend((x + 16 * step, 386 - y + j * step) for j in range(1, 13))
            (coords,) = mark["/InkList"]
            flat = [v for pt in expected for v in pt]
            require(
                len(coords) == len(flat)
                and all(abs(float(a) - b) < 0.005 for a, b in zip(coords, flat, strict=True)),
                "Incorrect signature placement",
            )
    require(
        ImageChops.difference(render(source, False), render(output, False)).getbbox() is None,
        "Underlying artwork changed",
    )
    box = ImageChops.difference(render(source, True), render(output, True)).getbbox()
    require(
        box
        and all(
            abs(a - b) <= 4
            for a, b in zip(
                box, (3 * x, 3 * (y - 12 * step), 3 * (x + 16 * step), 3 * y), strict=True
            )
        ),
        "Unexpected visible ink",
    )


def stack_sheet(phase):
    """Three overlapping fills in separate streams with independent reference order."""
    import pymupdf as pdf

    offset = 12 if phase in ("shiftgroup", "releasepaths") else 0
    paints = [
        f"q 1 0 0 rg {30 + offset} 120 95 70 re f Q",
        f"q 0 0 1 rg {90 + offset} 95 85 75 re f Q",
        "q 0 0.6 0 rg 55 85 95 60 re f Q",
    ]
    with pdf.open() as doc:
        page = doc.new_page(width=260, height=220)
        refs = []
        for i in (0, 1, 2) if phase == "bindpaths" else (2, 0, 1):
            ref = doc.get_new_xref()
            doc.update_object(ref, "<<>>")
            doc.update_stream(ref, (paints[i] + "\n").encode())
            refs.append(f"{ref} 0 R")
        doc.xref_set_key(page.xref, "Contents", "[" + " ".join(refs) + "]")
        return doc.tobytes()


def check_stack(phase, output):
    import pymupdf as pdf
    from PIL import ImageChops

    from tests.test_text_fidelity import pixels

    expected = stack_sheet(phase)
    with pdf.open(output) as actual, pdf.open(stream=expected) as reference:
        require(len(actual) == 1 and not actual[0].get_images(), "Unexpected page or image")
        markers = [
            b"%XpediteGroup1 " in actual.xref_stream(ref) for ref in actual[0].get_contents()
        ]
        require(
            markers
            == {"bindpaths": [True, True, False], "releasepaths": [False] * 3}.get(
                phase, [False, True, True]
            ),
            "Unexpected group membership",
        )

        def shapes(page):
            return [(tuple(d["rect"]), d["fill"]) for d in page.get_drawings()]

        require(shapes(actual[0]) == shapes(reference[0]), "Unexpected paint order or geometry")
    require(
        ImageChops.difference(pixels(expected, 0), pixels(output.read_bytes(), 0)).getbbox()
        is None,
        "Unexpected stack pixels",
    )


def check_artwork(phase, output):
    import pymupdf as pdf
    from PIL import ImageChops

    from tests.test_text_fidelity import pixels

    old, new = {
        # Display center (39,32) + (30.25,55.5). After rotation the
        # rectangle is 7 by 28, so PDF bottom = 386 - (87.5 + 14).
        "guides": (b"32 347 14 14 re", b"65.75 284.5 7 28 re"),
        "handle": (b"278 127 m 290 138 298 116 310 127 c", b"278 127 m 284 151 298 116 310 127 c"),
        "endpoint": (
            b"278 127 m 290 138 298 116 310 127 c",
            b"278 127 m 290 138 298 116 315 118 c",
        ),
        "group": (b"32 347 14 14 re", b"62 288 14 14 re"),
        "gauge": (b"483 133 4 68 re", b"491 133 4 68 re"),
        "corner": (b"32 347 14 14 re", b"40 347 m 46 347 l 46 361 l 32 361 l h"),
    }[phase]
    with pdf.open(stream=sheet()) as reference, pdf.open(output) as actual:
        page = reference[0]
        (ref,) = page.get_contents()
        raw = reference.xref_stream(ref)
        require(raw.count(old) == 1, "Reference geometry missing")
        if phase == "group":
            require(raw.count(b"48 347 5 14 re") == 1, "Missing second group member")
            raw = raw.replace(b"48 347 5 14 re", b"78 288 5 14 re")
        reference.update_stream(ref, raw.replace(old, new))
        expected = reference.tobytes()
        require(len(actual) == 1 and not actual[0].get_images(), "Unexpected page or image")
        require(actual[0].get_text() == page.get_text(), "Changed labels")
        require(len(actual[0].get_drawings()) == len(page.get_drawings()), "Changed path count")
    require(
        ImageChops.difference(pixels(expected, 0), pixels(output.read_bytes(), 0)).getbbox()
        is None,
        "Unexpected artwork",
    )


def run(bundle, folder, report, phase="reflow", previous=None, portable=None):
    require(__debug__, "Independent assertions must be enabled")
    from tests.frozen_bridge import installed_files

    files = check_folder(bundle) if portable is None else installed_files(bundle, portable)
    report.update(editor_sha256=files["Editor.exe"], files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    source = profile / "Packet.pdf"
    output = profile / "Combined.pdf"
    if phase in LAYOUT_PHASES:
        from tests.frozen_layout import check, prepare

        prepare(phase, source)
    elif phase == "resign":
        source.write_bytes(previous.read_bytes())
    elif phase in STACK_PHASES:
        source.write_bytes(stack_sheet(phase) if phase == "bindpaths" else previous.read_bytes())
    elif phase in ("kerned", "reopened"):
        from tests.test_tracking_reference import notice, verify

        original = notice("Helvetica", 0, 0)[0]
        source.write_bytes(original if phase == "kerned" else previous.read_bytes())
    else:
        source.write_bytes(sheet())
    with lock_source(source):
        before = identity(source), digest(source)
        report["input"] = before[1]
        app = bundle / "Editor.exe"
        with editor(app, source, report, phase, profile=profile) as (proc, gui, _):
            automate(phase, app, gui, profile)
            require(proc.wait(timeout=10) == 0, "Unexpected Editor exit")
        require(before == (identity(source), digest(source)), "Source changed")
    require(set(profile.rglob("*.pdf")) == {source, output}, "Unexpected output")
    require(
        not list(profile.rglob("*.dpapi")) and not list(profile.rglob(".pdf-work-*")), "Residue"
    )
    if phase in LAYOUT_PHASES:
        check(phase, source, output)
        if phase in ("retarget", "linked", "wordlink", "phraselink"):
            from tests.frozen_commands import follow_edited_link

            report["reader_sha256"] = files["Reader.exe"]
            follow_edited_link(bundle, output, report)
    elif phase in SIGN_PHASES:
        check_signature(phase, source, output)
    elif phase in STACK_PHASES:
        check_stack(phase, output)
    elif phase in VECTOR_PHASES:
        check_artwork(phase, output)
    elif phase == "aligned":
        compare(sheet(revised=True, centered=True, leading=27), output.read_bytes())
    elif phase == "kerned":
        expected = notice("Helvetica", 0, 0, "October", 0, [[1, -0.5], [4, 0.5]])[0]
        verify(expected, output.read_bytes(), copy_reference=original)
    elif phase == "reopened":
        verify(original, output.read_bytes())
    else:
        compare(sheet(revised=True), output.read_bytes())
    report.update(output_sha256=digest(output), phase="verified")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--typography", action="store_true")
    modes.add_argument("--layout", action="store_true")
    modes.add_argument("--signature", action="store_true")
    modes.add_argument("--stacking", action="store_true")
    modes.add_argument("--vectors", action="store_true")
    parser.add_argument("--portable", type=Path)
    args = parser.parse_args()
    from tests.private_desktop import verify_runner

    require(os.getenv("ASTRA_CHECK_DESKTOP"), "Private desktop required")
    verify_runner()
    folder = Path(tempfile.mkdtemp(dir=ROOT / "build", prefix="reflow-ui-"))
    print(folder, flush=True)
    report = {}
    try:
        bundle = args.bundle.resolve(strict=True)
        if args.typography or args.vectors or args.stacking or args.signature or args.layout:
            previous = None
            phases = VECTOR_PHASES if args.vectors else ("aligned", "kerned", "reopened")
            if args.stacking:
                phases = STACK_PHASES
            if args.layout:
                phases = LAYOUT_PHASES
            if args.signature:
                phases = SIGN_PHASES
            for phase in phases:
                path = folder / phase
                path.mkdir()
                report[phase] = {}
                previous = run(bundle, path, report[phase], phase, previous, args.portable)
                print(
                    "Verified", phase, "Editor output, undo, redo and unchanged input.", flush=True
                )
        else:
            run(bundle, folder, report)
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=str(exc))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print("Verified packaged editing and Save Copy.")


if __name__ == "__main__":
    main()
