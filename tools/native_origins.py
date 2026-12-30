"""Audit the binary inputs of a trusted local Windows build without running the apps.

Run from the checkout using the exact Python environment that built each archive.
Only logical source names appear in the report. Keep compiler paths local.
"""

import argparse
import ast
import base64
import hashlib
import json
import sys
from collections import Counter
from importlib.metadata import distribution, version
from pathlib import Path
from zipfile import ZipFile

from tools.ocr.fetch import LOCK, NATIVE
from tools.ocr.fetch import ROOT as OCR
from tools.verify_bundle import check_folder

SUFFIXES = {".exe", ".pyd", ".dll"}
WHEELS = ("pillow", "PyMuPDF", "PySide6_Essentials", "shiboken6", "svg2pdf-py", "lxml")
PACKAGE = "tesseractocr.5.5.11.nupkg"


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def wheels():
    result = {}
    for name in WHEELS:
        dist = distribution(name)
        for file in dist.files:
            if file.suffix.lower() not in SUFFIXES or ".." in file.parts:
                continue
            if file.hash is None or file.hash.mode != "sha256":
                raise ValueError(f"Missing wheel record for {file}")
            source = Path(file.locate()).resolve(strict=True)
            if source in result:
                raise ValueError(f"Overlapping package ownership for {file}")
            result[source] = (
                name,
                dist.version,
                file.as_posix(),
                base64.urlsafe_b64decode(file.hash.value + "==").hex(),
            )
    return result


def ocr_sources(bundle, package):
    spec = json.loads(LOCK.read_bytes())[PACKAGE]
    if digest(package) != spec["sha256"]:
        raise ValueError("Unexpected source package for OCR")
    root = bundle / "_internal/ocr"
    if (root / "licenses/runtime.lock.json").read_bytes() != LOCK.read_bytes():
        raise ValueError("OCR package pins differ from checkout")
    manifest = json.loads((root / "manifest.json").read_bytes())
    with ZipFile(package) as archive:
        for name in NATIVE:
            entry = "runtimes/win-x64/native/" + name
            with archive.open(entry) as stream:
                expected = hashlib.file_digest(stream, "sha256").hexdigest()
            if manifest[name] != expected:
                raise ValueError(f"OCR manifest differs from locked package for {name}")
            yield (root / name).relative_to(bundle), ("TesseractOCR", "5.5.11", entry, expected)


def inputs(tree):
    """Read PyInstaller's local build record. Do not accept third-party TOCs."""
    local = tree / "build/suite"
    python = Path(sys.base_prefix).resolve()
    records = wheels()
    (toc,) = ast.literal_eval((local / "COLLECT-00.toc").read_text(encoding="utf-8"))
    for name, source, role in toc:
        dest = Path(name)
        if dest.suffix.lower() not in SUFFIXES:
            continue
        path = Path(source).resolve(strict=True)
        if role == "EXECUTABLE":
            if name not in ("Reader.exe", "Editor.exe", "Batch.exe") or path != local / name:
                raise ValueError("Unexpected PyInstaller entry point")
            yield dest, ("PyInstaller output", version("pyinstaller"), name, digest(path))
            continue
        if role not in ("BINARY", "EXTENSION"):
            raise ValueError(f"Unclassified native code {name}")
        if path in records:
            proof = records[path]
            if digest(path) != proof[3]:
                raise ValueError(f"Installed package no longer matches RECORD for {name}")
        elif path.parent in (python, python / "DLLs"):
            proof = (
                "CPython distribution",
                sys.version.split()[0],
                path.relative_to(python).as_posix(),
                digest(path),
            )
        else:
            raise ValueError(f"Unknown native source for {name}")
        yield Path("_internal") / dest, proof


def reconcile(files, sources):
    native = {
        Path(name): sha for name, sha in files.items() if Path(name).suffix.lower() in SUFFIXES
    }
    report = {}
    for dest, (provider, release, source, expected) in sources:
        if dest.is_absolute() or ".." in dest.parts or dest in report:
            raise ValueError(f"Unsafe or duplicate destination {dest}")
        if native.get(dest) != expected:
            raise ValueError(f"Native input mismatch for {dest}")
        report[dest] = dict(provider=provider, version=release, member=source, sha256=expected)
    if missing := native.keys() - report.keys():
        raise ValueError(f"Missing provenance for {sorted(missing)}")
    return {path.as_posix(): report[path] for path in sorted(report)}


def audit(tree, package):
    tree = tree.resolve(strict=True)
    bundle = tree / "dist/XpeditePdf"
    files = check_folder(bundle)
    sources = [*inputs(tree), *ocr_sources(bundle, package)]
    adapter = Path("_internal/pymupdf/pdfstage.dll")
    # Pre-adapter build trees remain auditable. The new source tree requires
    # the component even if someone removed both the file and manifest entry.
    if (tree / "core/pdfstage.cpp").exists() or (bundle / adapter).exists():
        from core.stage import ADAPTER
        from tools.build_stage import MSVC, SDK, inspect_dll

        compiled = tree / ".deps/stage/pdfstage.dll"
        if digest(compiled) != ADAPTER:
            raise ValueError("The local adapter differs from the pinned build")
        inspect_dll(compiled)
        sources.append(
            (adapter, ("Project build", f"MSVC {MSVC} SDK {SDK}", "core/pdfstage.cpp", ADAPTER))
        )
    speech = Path("_internal/pdfspeech.dll")
    if (tree / "core/pdfspeech.cpp").exists() or (bundle / speech).exists():
        from core.speech_native import ADAPTER as SPEECH_ADAPTER
        from tools.build_speech import inspect_dll as inspect_speech
        from tools.build_stage import MSVC, SDK

        compiled = tree / ".deps/speech/pdfspeech.dll"
        if digest(compiled) != SPEECH_ADAPTER:
            raise ValueError("The speech adapter differs from the pinned build")
        inspect_speech(compiled)
        sources.append(
            (
                speech,
                ("Project build", f"MSVC {MSVC} SDK {SDK}", "core/pdfspeech.cpp", SPEECH_ADAPTER),
            )
        )
    records = reconcile(files, sources)
    return dict(
        build=(bundle / "BUILD.txt").read_text().splitlines()[0],
        providers=dict(sorted(Counter(item["provider"] for item in records.values()).items())),
        files=records,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tree", type=Path, help="Trusted PyInstaller build tree")
    parser.add_argument("--ocr-package", type=Path, default=OCR / "cache" / PACKAGE)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", type=Path, help="Independent native origin report")
    args = parser.parse_args()
    report = audit(args.tree, args.ocr_package)
    if args.compare and json.loads(args.compare.read_bytes()) != report:
        raise ValueError("Native provenance differs across builds")
    with args.out.open("x", encoding="utf-8", newline="\n") as target:
        json.dump(report, target, indent=2)
        target.write("\n")
    print(report["build"], len(report["files"]), report["providers"])


if __name__ == "__main__":
    main()
