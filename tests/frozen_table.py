"""Opt-in packaged Editor UIA proof for a ledger with two distinct tables."""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from benchmarks.ledger import CREWS, DISPATCH, sheet
from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

ORIGINAL = "Ledger.pdf"
OUTPUT = "Ledger - page 1 table 2.xlsx"
CSV_OUTPUT = "Ledger - page 1 table 1.csv"
# A fixed independent reference includes the BOM, quoting, CRLFs and leading zeros.
CSV_BYTES = (
    b'\xef\xbb\xbf"Crew","Station","Shift"\r\n'
    b'"North","West pier","05:00"\r\n'
    b'"South","Dock 4","06:30"\r\n'
)
SHEET = "xl/worksheets/sheet1.xml"
SST = "xl/sharedStrings.xml"


def verify(data):
    """Use only stdlib ZIP and XML readers, independent of the export implementation."""
    parts = {
        "[Content_Types].xml",
        "_rels/.rels",
        "xl/_rels/workbook.xml.rels",
        SHEET,
        SST,
        "xl/workbook.xml",
        "xl/styles.xml",
        "xl/theme/theme1.xml",
        "docProps/app.xml",
        "docProps/core.xml",
    }
    xml = {}
    excluded = {cell for row in CREWS for cell in row}
    with ZipFile(BytesIO(data)) as z:
        require(
            set(z.namelist()) == parts and len(z.namelist()) == len(parts),
            "Unexpected workbook parts",
        )
        require(sum(info.file_size for info in z.infolist()) < 1 << 20, "Unexpected workbook size")
        for path in parts:
            raw = z.read(path)
            require(b"<!" not in raw, "Unexpected XML declarations")
            xml[path] = node = ET.fromstring(raw)
            for item in node.iter():
                name = item.tag.rsplit("}", 1)[-1]
                require(
                    name not in {"f", "formula", "definedName", "hyperlink", "externalReference"},
                    "Unexpected workbook action",
                )
                require(
                    item.get("TargetMode") is None and item.get("hidden") is None,
                    "Hidden or external content",
                )
                require(
                    item.text not in excluded and "MORNING CREWS" not in (item.text or ""),
                    "First-table text leaked",
                )
        for path, targets in (
            ("_rels/.rels", {"xl/workbook.xml", "docProps/app.xml", "docProps/core.xml"}),
            (
                "xl/_rels/workbook.xml.rels",
                {"worksheets/sheet1.xml", "sharedStrings.xml", "styles.xml", "theme/theme1.xml"},
            ),
        ):
            require(
                {link.get("Target") for link in xml[path]} == targets
                and len(xml[path]) == len(targets),
                "Unexpected relationship",
            )
    sheets = xml["xl/workbook.xml"].findall(".//{*}sheet")
    require(
        len(sheets) == 1
        and sheets[0].get("name") == "Table"
        and sheets[0].get("state", "visible") == "visible",
        "Expected one visible Table sheet",
    )
    sst = xml[SST]
    require(
        sst.get("count") == "19" and sst.get("uniqueCount") == "19" and len(sst) == 19,
        "Unexpected string count",
    )
    values = []
    for item in sst:
        require(
            len(item) == 1 and item[0].tag.endswith("}t") and not len(item[0]),
            "Expected plain cell text",
        )
        values.append(item[0].text)
    require(
        set(values) == {value for row in DISPATCH for value in row if value},
        "Incorrect string inventory",
    )
    sheet_xml = xml[SHEET]
    require(sheet_xml.find("{*}dimension").get("ref") == "A1:D5", "Unexpected workbook extent")
    styles = xml["xl/styles.xml"]
    text_formats = {
        fmt.get("numFmtId") for fmt in styles.find("{*}numFmts") if fmt.get("formatCode") == "@"
    }
    formats = styles.find("{*}cellXfs")
    rows = sheet_xml.find("{*}sheetData")
    require(
        len(rows) == 5 and len(sheet_xml.findall(".//{*}c")) == 20, "Expected 5 rows and 20 cells"
    )
    for n, (record, truth) in enumerate(zip(rows, DISPATCH, strict=True), 1):
        require(record.get("r") == str(n) and len(record) == 4, f"Wrong row {n}")
        for letter, cell, expected in zip("ABCD", record, truth, strict=True):
            ref = f"{letter}{n}"
            require(cell.get("r") == ref and cell.tag.endswith("}c"), f"Wrong location {ref}")
            style = int(cell.get("s", "0"))
            require(
                0 < style < len(formats) and formats[style].get("numFmtId") in text_formats,
                f"Expected text format {ref}",
            )
            if not expected:
                require(
                    ref == "D4" and cell.get("t") is None and not len(cell) and not cell.text,
                    "Expected a real blank at D4",
                )
                continue
            require(
                cell.get("t") == "s" and len(cell) == 1 and cell[0].tag.endswith("}v"),
                f"Expected a literal string at {ref}",
            )
            index = int(cell[0].text)
            require(
                0 <= index < len(values) and values[index] == expected, f"Wrong cell text {ref}"
            )


def fixtures(*, csv=False):
    from pypdf import PdfReader

    from core.xlsx import write

    with closing(PdfReader(BytesIO(sheet()), strict=True)) as pdf:
        require(len(pdf.pages) == 1, "Unexpected ledger page count")
        text = pdf.pages[0].extract_text().splitlines()
        for grid in (CREWS, DISPATCH):
            expected = [" ".join(row).rstrip() for row in grid]
            start = text.index(expected[0])
            require(text[start : start + len(grid)] == expected, "Unexpected synthetic table")
    if csv:
        from core import table_csv

        buf = BytesIO()
        try:
            table_csv.write(buf, DISPATCH, Event())
        except ValueError as error:
            require("C2" in str(error) and not buf.getvalue(), "Expected CSV refusal at C2")
        else:
            raise RuntimeError("Formula-like second table was accepted for CSV")
        table_csv.write(buf, CREWS, Event())
        require(buf.getvalue() == CSV_BYTES, "Unexpected first table CSV bytes")
        return
    buf = BytesIO()
    write(buf, DISPATCH, Event())
    good = buf.getvalue()
    verify(good)

    def refuse(data):
        try:
            verify(data)
        except RuntimeError:
            return
        raise RuntimeError("The independent check accepted an incorrect workbook")

    for wrong in (CREWS, DISPATCH[::-1], [*DISPATCH, CREWS[0] + [""]]):
        buf = BytesIO()
        write(buf, wrong, Event())
        refuse(buf.getvalue())
    # Exercise the independent verifier against structurally intact ZIPs.
    for path, old, new in (
        (SHEET, b"<v>", b"<f>1+2</f><v>"),
        (SHEET, b'<c r="D4"', b'<c t="s" r="D4"'),
        (SST, b"00123", b"123"),
        (SST, b"Equipment", b"West pier"),
    ):
        buf = BytesIO()
        with ZipFile(BytesIO(good)) as source, ZipFile(buf, "w") as target:
            for name in source.namelist():
                raw = source.read(name)
                if name == path:
                    require(old in raw, "Unexpected fixture XML")
                    raw = raw.replace(old, new, 1)
                target.writestr(name, raw)
        refuse(buf.getvalue())


def automate(app, gui, profile, checksum, *, csv=False):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    log = profile.parent / "table.log"
    require(gui.is_running(), "The owned Editor exited before export")
    with log.open("xb") as stream:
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
                "-SourceSHA256",
                checksum,
                *(["-Csv"] if csv else []),
            ],
            cwd=profile,
            env=isolated_environment(profile),
            stdout=stream,
            stderr=subprocess.STDOUT,
            timeout=110,
            check=True,
        )
    marker = (
        b"Confirmed C2 blocked and first table CSV" if csv else b"Confirmed second table export"
    )
    require(marker in log.read_bytes(), "Incomplete UIA proof")


def run(bundle, folder, report, *, csv=False):
    files = check_folder(bundle)
    app = bundle / "Editor.exe"
    report.update(editor_sha256=files[app.name], files_verified=len(files), phase="export")
    profile = folder / "profile"
    profile.mkdir()
    source, output = profile / ORIGINAL, profile / (CSV_OUTPUT if csv else OUTPUT)
    raw = sheet()
    with source.open("xb") as stream:
        stream.write(raw)
    with lock_source(source):
        stamp, checksum = identity(source), digest(source)
        report["input"] = checksum
        with editor(app, source, report, "table", profile=profile) as (process, gui, _):
            automate(app, gui, profile, checksum, csv=csv)
            require(process.wait(timeout=10) == 0, "Abnormal Editor exit")
        require(
            identity(source) == stamp and digest(source) == checksum and source.read_bytes() == raw,
            "Source changed",
        )
    report["phase"] = "verify CSV" if csv else "verify workbook"
    recovery = profile / "PDFToRuleThemAll/Recovery"
    require(
        list(profile.rglob("*.pdf")) == [source]
        and [*profile.rglob("*.xlsx"), *profile.rglob("*.csv")] == [output]
        and not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*"))
        and not any(recovery.glob("*")),
        "Unexpected output or recovery residue",
    )
    for path in (source, output):
        require(
            path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1,
            "Unexpected link",
        )
        with path.open("r+b"):
            pass
    with lock_source(output) as stream:
        require(0 < output.stat().st_size < 1 << 20, "Unexpected export size")
        if csv:
            require(stream.read() == CSV_BYTES, "Expected only the exact first ledger table")
            report.update(
                phase="verified",
                output_sha256=digest(output),
                source_unchanged=True,
                table=1,
                rows=3,
                columns=3,
                blocked_table=2,
                blocked_cell="C2",
            )
            return
        verify(stream.read())
        report.update(
            phase="verified",
            output_sha256=digest(output),
            source_unchanged=True,
            table=2,
            rows=5,
            columns=4,
            literal_cells=19,
            blank="D4",
        )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    cli.add_argument(
        "--csv", action="store_true", help="Check blocked table 2 and export table 1 to CSV."
    )
    cli.add_argument(
        "--fixtures-only",
        action="store_true",
        help="Check the reference output without launching Editor.",
    )
    args = cli.parse_args()
    if args.fixtures_only:
        fixtures(csv=args.csv)
        if args.csv:
            print("Verified ledger, CSV refusal at C2 and exact first-table bytes only.")
        else:
            print("Verified synthetic ledger and workbook references only.")
        return
    base = ROOT / "build/table-ui"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(folder, flush=True)
    report = {"phase": "verify package"}
    try:
        run(args.bundle.resolve(strict=True), folder, report, csv=args.csv)
    except BaseException as error:
        report.update(error=type(error).__name__, detail=str(error))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    if args.csv:
        print("Verified blocked C2, first table CSV, unchanged PDF and clean exit.")
    else:
        print("Verified second table, 19 literal cells, D4 blank, unchanged PDF and clean exit.")


if __name__ == "__main__":
    main()
