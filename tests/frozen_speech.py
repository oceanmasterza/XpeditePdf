"""Opt-in packaged Reader check of opening and closing Read aloud, without playback.

The generated PDF contains only geometric shapes. No user document, speech text,
playback command, process ID or existing profile is accepted from callers.
"""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import ExitStack, closing
from io import BytesIO
from pathlib import Path

from core.speech_native import ADAPTER
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder


def fixture():
    """Even an unintended reading request must not have a passage to synthesize."""
    import pymupdf as pdf
    import pypdfium2 as pdfium
    from pypdf import PdfReader
    from reportlab.pdfgen.canvas import Canvas

    output = BytesIO()
    canvas = Canvas(output, pagesize=(360, 240), invariant=True)
    for x in (84, 246):
        canvas.setFillColorRGB(0.06, 0.35, 0.42)
        canvas.circle(x, 120, 45, stroke=0, fill=1)
        canvas.showPage()
    canvas.save()
    data = output.getvalue()
    with (
        closing(PdfReader(BytesIO(data), strict=True)) as reader,
        closing(pdfium.PdfDocument(data)) as native,
        pdf.open(stream=data, filetype="pdf") as document,
    ):
        require(len(reader.pages) == len(native) == len(document) == 2, "Unexpected page count")
        for i, sheet in enumerate(reader.pages):
            with closing(native[i]) as page, closing(page.get_textpage()) as text:
                require(
                    not sheet.extract_text()
                    and not text.count_chars()
                    and not document[i].get_text()
                    and "/Annots" not in sheet,
                    "The private sample must contain no words or annotations",
                )
    return data


def expected_voice():
    """The Reader offers the first supported installed Microsoft desktop profile."""
    import winreg

    for key, name in (("DAVID", "David"), ("ZIRA", "Zira")):
        location = rf"SOFTWARE\Microsoft\Speech\Voices\Tokens\TTS_MS_EN-US_{key}_11.0\Attributes"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, location) as attrs:
                values = [winreg.QueryValueEx(attrs, k)[0] for k in ("Name", "Vendor", "Language")]
        except OSError:
            continue
        if values == [f"Microsoft {name} Desktop", "Microsoft", "409"]:
            return name
    return None


def automate(phase, app, gui, profile):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    log = profile.parent / f"{phase}.log"
    require(gui.is_running(), "Owned Reader exited during dialog check")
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
                "-Phase",
                phase,
            ],
            cwd=profile,
            env=isolated_environment(profile),
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=65,
            check=True,
        )
    lines = log.read_bytes().splitlines()
    require(f"Confirmed {phase}".encode() in lines, "Incomplete UI Automation log")
    if phase == "open":
        (line,) = [line for line in lines if line.startswith(b"Voice profile ")]
        return line.removeprefix(b"Voice profile ").decode("ascii")


def inspect_dialog(app, gui, document, profile, report):
    import _winapi

    import psutil

    from tests.frozen_tab_ocr import retain

    expected = expected_voice()
    observed = automate("open", app, gui, profile)
    report.update(expected_voice=expected, observed_voice=observed)
    problems = []
    if expected is None or observed != expected:
        problems.append("No matching supported desktop voice was confirmed.")
    with ExitStack() as stack:
        children = [c for c in gui.children() if c != document]
        require(len(children) <= 1 and document.is_running(), "Unexpected worker count")
        handle = None
        if children:
            (speech,) = children
            handle = retain(stack, speech, gui, app)
            report["speech_pid"] = speech.pid
            try:
                images = {Path(item.path).name.lower() for item in speech.memory_maps()}
            except (psutil.AccessDenied, NotImplementedError):
                problems.append("Could not independently inspect the probe worker's modules.")
            else:
                require(
                    images.isdisjoint({"msttsengine.dll", "msttsengine_onecore.dll"}),
                    "A speech engine was loaded during the idle probe",
                )
                if "pdfspeech.dll" not in images:
                    problems.append("The packaged voice probe was not observed.")
                report["voice_engine_observed"] = False
        elif observed != "Unavailable":
            problems.append("No live voice probe worker was found.")

        report["phase"] = "close dialog and release voice worker"
        automate("close", app, gui, profile)
        if handle is not None:
            require(_winapi.WaitForSingleObject(handle, 12000) == 0, "Speech worker survived Close")
        require(
            gui.is_running() and gui.children() == [document], "Expected only the document worker"
        )
        report["speech_released_before_reader_exit"] = True
    return problems


def run(bundle, folder, report):
    files = check_folder(bundle)
    app = bundle / "Reader.exe"
    adapters = [name for name in files if Path(name).name.lower() == "pdfspeech.dll"]
    require(len(adapters) == 1 and files[adapters[0]] == ADAPTER, "Unexpected speech adapter")
    report.update(reader_sha256=files[app.name], adapter_sha256=ADAPTER, files_verified=len(files))
    profile = folder / "profile"
    profile.mkdir()
    source = profile / "Shapes.pdf"
    original = fixture()
    with source.open("xb") as stream:
        stream.write(original)
    report["phase"] = "open idle panel"
    with lock_source(source):
        before = identity(source)
        report["source_sha256"] = digest(source)
        with editor(app, source, report, "reader") as (process, gui, document):
            problems = inspect_dialog(app, gui, document, profile, report)
            report["phase"] = "close Reader"
            automate("exit", app, gui, profile)
            require(process.wait(timeout=10) == 0, "Reader did not exit normally")
        require(identity(source) == before and source.read_bytes() == original, "Original changed")
    with source.open("r+b"):  # An outstanding document lock prevents this reopen.
        pass
    recovery = profile / "PDFToRuleThemAll/Recovery"
    require(
        set(profile.rglob("*.pdf")) == {source}
        and not list(profile.rglob("*.wav"))
        and not list(profile.rglob("*.dpapi"))
        and not list(profile.rglob(".pdf-work-*"))
        and not list(recovery.glob("*")),
        "Unexpected output, staging or recovery residue",
    )
    report.update(phase="unverified" if problems else "verified", problems=problems)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    cli.add_argument("--fixtures-only", action="store_true", help="No process or desktop test.")
    args = cli.parse_args()
    if args.fixtures_only:
        fixture()
        print("Verified only the generated two-page text-free sample.")
        return
    base = ROOT / "build/speech-ui"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(folder, flush=True)
    report = {"phase": "verify package", "playback_tested": False}
    try:
        run(args.bundle.resolve(strict=True), folder, report)
    except BaseException as error:
        report.update(error=type(error).__name__, detail=str(error))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise
    (folder / f"{report['phase']}.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    if report["problems"]:
        print("Unverified.", *report["problems"])
        raise SystemExit(2)
    print("Verified idle Read aloud controls, worker exit and unchanged PDF. No playback test.")


if __name__ == "__main__":
    main()
