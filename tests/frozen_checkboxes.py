"""Opt-in packaged Windows UI Automation for a checkbox and optional form choices."""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import ExitStack, closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
from pypdf import PdfReader
from pypdf.generic import NameObject, NumberObject, TextStringObject

from benchmarks.equipment import sheet
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder


def _artwork(artwork, ref, on):
    obj = ref.get_object()
    require(set(obj["/AP"]) == {"/N", "/D", "/R"}, "Missing appearances")
    for role, states in obj["/AP"].items():
        require(set(states) == {on, "/Off"}, "Unexpected appearance states")
        for state, art in states.items():
            artwork[ref.idnum, role, state] = (
                art.idnum,
                sha256(art.get_object().get_data()).digest(),
            )


def structure(data, *, case, desk=None, equipment="Survey tripod", borrower="Sam Rivera"):
    """Check field names, page ownership and values. Keep only hashes for artwork."""
    with closing(PdfReader(BytesIO(data), strict=True)) as reader:
        require(not reader.is_encrypted and len(reader.pages) == 2, "Unexpected PDF or page count")
        fields = list(reader.trailer["/Root"]["/AcroForm"]["/Fields"])
        artwork, kids = {}, []
        if desk:
            group = fields.pop(5)
            parent = group.get_object()
            kids = list(parent["/Kids"])
            require(
                parent["/T"] == "desk"
                and parent["/FT"] == "/Btn"
                and parent["/Ff"] == 49154
                and isinstance(parent["/V"], NameObject)
                and parent["/V"] == "/" + desk
                and len(kids) == 2,
                "Return desk field mismatch",
            )
            for ref, choice in zip(kids, ("West landing", "Main workshop"), strict=True):
                child = ref.get_object()
                require(
                    child.raw_get("/Parent") == group
                    and child.raw_get("/P") == reader.pages[1].indirect_reference
                    and child["/Subtype"] == "/Widget"
                    and not {"/V", "/DV", "/Ff", "/T"}.intersection(child)
                    and isinstance(child["/AS"], NameObject)
                    and child["/AS"] == ("/" + choice if choice == desk else "/Off"),
                    "Unexpected radio selection or owner",
                )
                _artwork(artwork, ref, "/" + choice)
        names = ["borrower", "record", "equipment", "case_included", "plate_included", "returned"]
        require([ref.get_object()["/T"] for ref in fields] == names, "Form fields changed")
        values = (
            borrower,
            "HW-0018",
            equipment,
            "/Yes" if case else "/Off",
            "/Off",
            "/Off",
        )
        for i, page in enumerate(reader.pages):
            require(tuple(page.cropbox) == (0, 0, 540, 530) and page.rotation == 0, "Page geometry")
            require(
                page["/Annots"] == (fields[:5] if not i else kids + fields[5:]),
                "Unexpected widgets",
            )
        for i, (ref, value) in enumerate(zip(fields, values, strict=True)):
            obj = ref.get_object()
            require(obj["/Subtype"] == "/Widget" and obj["/V"] == value, "Unexpected field value")
            require(obj.raw_get("/P") == reader.pages[int(i == 5)].indirect_reference, "Wrong page")
            if i < 3:
                require(obj["/FT"] == ("/Ch" if i == 2 else "/Tx"), "Non-checkbox type changed")
                require(bool(obj["/Ff"] & 1) == (i == 1), "Read-only flag changed")
                if i == 2:
                    options = ["Survey tripod", "Range pole", "Field case"]
                    require(
                        obj["/Ff"] == 131072
                        and obj["/Opt"] == options
                        and obj["/I"] == [options.index(equipment)]
                        and isinstance(obj["/I"][0], NumberObject)
                        and isinstance(obj["/V"], TextStringObject)
                        and isinstance(obj["/DV"], TextStringObject)
                        and obj["/DV"] == "Survey tripod",
                        "Equipment options, index or reset value changed unexpectedly",
                    )
                else:
                    require(
                        obj["/Ff"] == (2 if i == 0 else 1)
                        and obj["/MaxLen"] == (28 if i == 0 else 14)
                        and isinstance(obj["/V"], TextStringObject)
                        and isinstance(obj["/DV"], TextStringObject)
                        and obj["/DV"] == ("Sam Rivera" if i == 0 else "HW-0018"),
                        "Text field flags, limit or reset value changed",
                    )
                normal = obj["/AP"].raw_get("/N")
                drawing = normal.get_object().get_data()
                label = b"(" + value.encode("ascii") + b") Tj"
                require(drawing.count(label) == 1, "Wrong text or dropdown appearance")
                artwork[ref.idnum, "/N", names[i]] = (
                    normal.idnum,
                    sha256(drawing.replace(label, b"")).digest(),
                )
                continue
            require(
                obj["/FT"] == "/Btn"
                and obj["/Ff"] == 0
                and obj["/AS"] == value
                and all(isinstance(obj[key], NameObject) for key in ("/V", "/AS")),
                "Expected matching checkbox names",
            )
            _artwork(artwork, ref, "/Yes")
        return artwork


def rasters(data, *, selected=None, borrower=None):
    """Initialize PDFium's forms environment before loading either page."""
    with closing(pdfium.PdfDocument(data)) as doc:
        doc.init_forms()
        require(len(doc) == 2, "PDFium page count")
        frames = []
        for i in range(2):
            with (
                closing(doc[i]) as page,
                closing(page.render(scale=2, may_draw_forms=True)) as image,
            ):
                require((image.width, image.height) == (1080, 1060), "PDFium geometry")
                if i == 0 and selected is not None:
                    api = pdfium.raw
                    annot = api.FPDFPage_GetAnnot(page, 2)
                    try:
                        require(
                            api.FPDFAnnot_GetFormFieldType(doc.formenv, annot)
                            == api.FPDF_FORMFIELD_COMBOBOX
                            and api.FPDFAnnot_GetOptionCount(doc.formenv, annot) == 3
                            and all(
                                bool(api.FPDFAnnot_IsOptionSelected(doc.formenv, annot, n))
                                == (n == selected)
                                for n in range(3)
                            ),
                            "Unexpected active equipment option",
                        )
                    finally:
                        api.FPDFPage_CloseAnnot(annot)
                if i == 0 and borrower is not None:
                    from ctypes import c_uint16, sizeof

                    api = pdfium.raw
                    annot = api.FPDFPage_GetAnnot(page, 0)
                    try:
                        value = (c_uint16 * (len(borrower) + 1))()
                        require(
                            api.FPDFAnnot_GetFormFieldType(doc.formenv, annot)
                            == api.FPDF_FORMFIELD_TEXTFIELD
                            and api.FPDFAnnot_GetFormFieldValue(
                                doc.formenv, annot, value, sizeof(value)
                            )
                            == sizeof(value)
                            and bytes(value) == (borrower + "\0").encode("utf-16-le"),
                            "Unexpected active borrower value",
                        )
                    finally:
                        api.FPDFPage_CloseAnnot(annot)
                frames.append(sha256(image.buffer).hexdigest())
        return frames


def reference(radio, dropdown=False, text=False):
    from unittest.mock import patch

    from reportlab.pdfbase.acroform import AcroForm
    from reportlab.pdfbase.pdfdoc import PDFString

    def changed(original, name, value):
        def author(form, *args, **kwargs):
            if kwargs["name"] != name:
                return original(form, *args, **kwargs)
            # ReportLab independently draws the new value but resets /DV too.
            # Retain the synthetic original's reset value for this field.
            reset, kwargs["value"] = kwargs["value"], value
            original(form, *args, **kwargs)
            widget = form.canv._doc.idToObject[form.fields[-1].name]
            widget["DV"] = PDFString(reset)

        return author

    with ExitStack() as stack:
        if dropdown:
            stack.enter_context(
                patch.object(
                    AcroForm, "choice", changed(AcroForm.choice, "equipment", "Range pole")
                )
            )
        if text:
            stack.enter_context(
                patch.object(
                    AcroForm, "textfield", changed(AcroForm.textfield, "borrower", "Morgan Lee")
                )
            )
        if radio:
            from tests.test_radio_choices import workshop

            return workshop(case=False)
        return sheet(flat=True, case=False)


def verify_copy(original, candidate, *, radio=False, dropdown=False, text=False):
    require(
        structure(original, case=True, desk="West landing" if radio else None)
        == structure(
            candidate,
            case=False,
            desk="Main workshop" if radio else None,
            equipment="Range pole" if dropdown else "Survey tripod",
            borrower="Morgan Lee" if text else "Sam Rivera",
        ),
        "Existing form artwork changed",
    )
    if radio:
        from tests.test_radio_choices import radio_states

        require(
            radio_states(original) == [True, False] and radio_states(candidate) == [False, True],
            "PDFium reported the wrong active return desk",
        )
    before = rasters(original, selected=0, borrower="Sam Rivera")
    expected = rasters(reference(radio, dropdown, text), selected=int(dropdown))
    actual = rasters(
        candidate, selected=int(dropdown), borrower="Morgan Lee" if text else "Sam Rivera"
    )
    if text:
        require(
            expected[0] != rasters(reference(radio, dropdown))[0],
            "Borrower change was invisible in the reference",
        )
    require(
        before[0] != expected[0] and (before[1] != expected[1]) == radio, "Inconclusive reference"
    )
    require(actual == expected, "The checked copy does not match both independent reference pages")
    return actual


def automate(
    app, gui, profile, *, radio=False, dropdown=False, text=False, handoff=False, exchange=False
):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    log = profile.parent / "checkboxes.log"
    toolbar = handoff and os.getenv("ASTRA_TOOLBAR_LAYOUT") == "1"
    require(gui.is_running(), "The owned application exited before inspection")
    with log.open("xb") as output:
        subprocess.run(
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
                *(["-Radio"] if radio else []),
                *(["-Dropdown"] if dropdown else []),
                *(["-Text"] if text else []),
                *(["-Handoff"] if handoff else []),
                *(["-Exchange"] if exchange else []),
                *(["-Editor"] if app.name == "Editor.exe" else []),
            ],
            cwd=profile,
            env=isolated_environment(profile),
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=250 if exchange else 150 if toolbar else 110,
            check=True,
        )
    marker = b"Confirmed radio export" if radio else b"Confirmed checkbox export"
    if dropdown:
        marker = b"Confirmed dropdown export"
    if text:
        marker = b"Confirmed text export"
    if handoff:
        require(
            b"Confirmed four unsaved choices across both mode changes and pages"
            in log.read_bytes(),
            "Missing draft handoff",
        )
    if exchange:
        require(log.read_bytes().count(b"Verified JSON round trip") == 2, "Missing JSON review")
        original, changed = [
            json.loads((profile / name).read_bytes()) for name in ("Original.json", "Changed.json")
        ]
        require(
            original["format"] == changed["format"] == "XpeditePdf.form.v1"
            and original["layout"] == changed["layout"],
            "Wrong JSON form schema",
        )
        a, b = original["fields"], changed["fields"]
        require(
            len(a) == 6
            and a.keys() == b.keys()
            and {k for k in a if a[k] != b[k]} == {"borrower", "equipment", "case_included", "desk"}
            and a["borrower"] == "Sam Rivera"
            and b["borrower"] == "Morgan Lee"
            and b["equipment"] == "Range pole",
            "Unexpected JSON values",
        )
    if toolbar:
        from apps.toolbars import defaults

        expected = defaults()
        expected["tools"].insert(1, expected["tools"].pop(0))
        stored = profile / "PDFToRuleThemAll/toolbars-v1.json"
        require(
            b"Confirmed toolbar move while preserving form draft" in log.read_bytes()
            and json.loads(stored.read_bytes()) == expected,
            "Unexpected toolbar layout after native save",
        )
    require(marker in log.read_bytes(), "Incomplete UI Automation log")


def run(
    bundle,
    folder,
    report,
    *,
    radio=False,
    dropdown=False,
    text=False,
    handoff=False,
    exchange=False,
    start_editor=False,
):
    reference = os.environ.get("ASTRA_FORM_REFERENCE")
    if reference:
        from tests.frozen_bridge import installed_files

        files = installed_files(bundle, Path(reference).resolve(strict=True))
        report["installed"] = True
    else:
        files = check_folder(bundle)
    app = bundle / ("Editor.exe" if start_editor else "Reader.exe")
    report[app.stem.lower() + "_sha256"] = files[app.name]
    report["files_verified"] = len(files)
    profile = folder / "profile"
    profile.mkdir()
    source = profile / "Equipment.pdf"
    copy = profile / ("Equipment - filled.pdf" if radio else "Equipment - checked.pdf")
    original = sheet(flat=not radio)
    with source.open("xb") as stream:
        stream.write(original)
    report["phase"] = "review and save"
    with lock_source(source):
        stamp = identity(source)
        report["source_sha256"] = digest(source)
        with editor(app, source, report, app.stem.lower()) as (process, gui, _):
            automate(
                app,
                gui,
                profile,
                radio=radio,
                dropdown=dropdown,
                text=text,
                handoff=handoff,
                exchange=exchange,
            )
            require(process.wait(timeout=10) == 0, "Application did not exit normally")
        require(identity(source) == stamp and source.read_bytes() == original, "Source changed")
    report["phase"] = "verify copy"
    recovery = profile / "PDFToRuleThemAll/Recovery"
    require(
        set(profile.rglob("*.pdf")) == {source, copy}
        and not list(profile.rglob("*.dpapi"))
        and not list(profile.rglob(".pdf-work-*"))
        and not list(recovery.glob("*")),
        "Unexpected output, recovery or staging residue",
    )
    for path in (source, copy):
        require(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1, "Bad PDF")
        with path.open("r+b"):  # A surviving document lock denies this writable reopen.
            pass
    with lock_source(copy) as stream:
        frames = verify_copy(original, stream.read(), radio=radio, dropdown=dropdown, text=text)
        report.update(
            phase="verified",
            changed=1 + int(radio) + int(dropdown) + int(text),
            copy_sha256=digest(copy),
            pdfium_144dpi=frames,
        )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    cli.add_argument(
        "--radio", action="store_true", help="Also switch the return-desk radio group."
    )
    cli.add_argument(
        "--dropdown", action="store_true", help="With --radio, also change the equipment dropdown."
    )
    cli.add_argument(
        "--text", action="store_true", help="With --radio --dropdown, also update the borrower."
    )
    cli.add_argument(
        "--handoff",
        action="store_true",
        help="Switch between Reader and Editor with all four changes before saving.",
    )
    cli.add_argument("--fixtures-only", action="store_true", help="No desktop or process test.")
    cli.add_argument(
        "--exchange", action="store_true", help="Exercise JSON in both modes during handoff."
    )
    cli.add_argument("--editor", action="store_true", help="Start the JSON handoff in Editor.")
    args = cli.parse_args()
    if args.editor and not args.exchange:
        cli.error("--editor requires --exchange")
    if args.exchange and not args.handoff:
        cli.error("--exchange requires --handoff")
    if args.dropdown and not args.radio:
        cli.error("--dropdown requires --radio")
    if args.text and not args.dropdown:
        cli.error("--text requires --radio --dropdown")
    if args.handoff:
        if not args.text or args.fixtures_only or not os.getenv("ASTRA_CHECK_DESKTOP"):
            cli.error("--handoff needs --text on a private test desktop")
        from tests.private_desktop import verify_runner

        verify_runner()
    if args.fixtures_only:
        verify_copy(
            sheet(flat=not args.radio),
            reference(args.radio, args.dropdown, args.text),
            radio=args.radio,
            dropdown=args.dropdown,
            text=args.text,
        )
        print("Verified synthetic references only.")
        return
    base = ROOT / "build/checkboxes-ui"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(folder, flush=True)
    report = {"phase": "verify package", "radio": args.radio}
    if args.dropdown:
        report["dropdown"] = True
    if args.text:
        report["text"] = True
    if args.handoff:
        report["handoff"] = True
    if args.exchange:
        report["exchange"] = True
    try:
        run(
            args.bundle.resolve(strict=True),
            folder,
            report,
            radio=args.radio,
            dropdown=args.dropdown,
            text=args.text,
            handoff=args.handoff,
            exchange=args.exchange,
            start_editor=args.editor,
        )
    except BaseException as error:
        report.update(error=type(error).__name__, detail=str(error))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    action = "one checkbox and one radio change" if args.radio else "one checkbox change"
    if args.dropdown:
        action = "one checkbox, one radio and one dropdown change"
    if args.text:
        action = "one checkbox, one radio, one dropdown and one text change"
    print(f"Verified {action}, both pages, unchanged original and clean application exit.")


if __name__ == "__main__":
    main()
