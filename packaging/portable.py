"""Build private Windows engineering binaries. No system installation or publishing."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from importlib.metadata import distribution
from pathlib import Path

from PIL import features

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "dist/XpeditePdf"


def build_version():
    marker = (ROOT / "packaging/revision.txt").read_text().strip()
    if not marker.startswith("$Format:"):
        return marker.split()
    if not (ROOT / ".git").exists():
        return "source-tree", "0"
    revision = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
    ).strip()
    dirty = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip()
    epoch = subprocess.check_output(
        ["git", "show", "-s", "--format=%ct", "HEAD"], cwd=ROOT, text=True
    ).strip()
    return revision + ("-dirty" if dirty else ""), epoch


def tool_environment(epoch, revision):
    """Keep Qt and PyInstaller from probing unrelated DLLs on the host PATH."""
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "CONDA_PREFIX"):
        env.pop(key, None)
    win = Path(os.environ["SystemRoot"])
    env.update(
        PATH=os.pathsep.join(
            map(
                str,
                (
                    Path(sys.executable).parent,
                    sys.base_prefix,
                    Path(sys.base_prefix) / "DLLs",
                    win / "System32",
                    win,
                ),
            )
        ),
        PYTHONNOUSERSITE="1",
        PYTHONHASHSEED="0",
        SOURCE_DATE_EPOCH=epoch,
        XPEDITEPDF_BUILD_REVISION=revision,
        PYINSTALLER_CONFIG_DIR=str(ROOT / ".deps/pyinstaller"),
    )
    return env


def portable_zip(folder, path, epoch):
    """Rebuild identically regardless of extraction time, host clock or file attributes."""
    stamp = time.gmtime(max(int(epoch), 315532800))[:6]
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for file in sorted(folder.rglob("*")):
            if file.is_file():
                info = zipfile.ZipInfo(file.relative_to(folder.parent).as_posix(), stamp)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 0
                info.external_attr = 0x20
                with file.open("rb") as source, package.open(info, "w") as stream:
                    shutil.copyfileobj(source, stream)


def main():
    revision, epoch = build_version()
    codecs = {key: features.version(key) for key in ("libtiff", "zlib_ng", "libjpeg_turbo", "webp")}
    if not all(codecs.values()) or codecs["webp"] != "1.6.0":
        raise SystemExit(
            "Use the pinned Pillow wheel with TIFF, zlib-ng, libjpeg-turbo and libwebp 1.6.0."
        )
    runtime = ROOT / ".deps/ocr/runtime"
    if not (runtime / "tesseract.exe").is_file():
        raise SystemExit("Run python tools/ocr/fetch.py first.")
    subprocess.run([sys.executable, "-B", "-m", "tools.build_stage"], cwd=ROOT, check=True)
    subprocess.run([sys.executable, "-B", "-m", "tools.build_speech"], cwd=ROOT, check=True)
    if OUTPUT.exists():
        # PyInstaller's --noconfirm replaces the directory. Never let a test
        # document or a modified runtime get swept into such a rebuild.
        from installer.build import inventory

        inventory(OUTPUT)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--log-level",
            "WARN",
            "packaging/suite.spec",
        ],
        cwd=ROOT,
        check=True,
        env=tool_environment(epoch, revision),
    )
    from hook_order import verify as verify_hooks
    from windows_version import verify as verify_versions

    verify_hooks(OUTPUT)
    verify_versions(OUTPUT, revision)
    subprocess.run(
        [sys.executable, "-B", "-m", "tools.startup_icons", OUTPUT / "_internal/apps/icons"],
        cwd=ROOT,
        check=True,
        env=tool_environment(epoch, revision),
    )
    shutil.copytree(runtime, OUTPUT / "_internal/ocr")
    adapter = ROOT / ".deps/stage/pdfstage.dll"
    installed = OUTPUT / "_internal/pymupdf/pdfstage.dll"
    shutil.copyfile(adapter, installed)
    from installer.build import digest as file_digest

    if file_digest(adapter) != file_digest(installed):
        raise ValueError("The PDF export adapter changed during installation.")
    speaker = ROOT / ".deps/speech/pdfspeech.dll"
    native_voice = OUTPUT / "_internal/pdfspeech.dll"
    shutil.copyfile(speaker, native_voice)
    if file_digest(speaker) != file_digest(native_voice):
        raise ValueError("The speech adapter changed during installation.")
    for name in ("Install.ps1", "worker.py", "manifest.json", "NOTICES.md"):
        file = ROOT / "tools/translation" / name
        dest = OUTPUT / "tools/translation" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, dest)
    shutil.copyfile(ROOT / "LICENSE", OUTPUT / "LICENSE")
    notices = OUTPUT / "notices"
    shutil.copytree(ROOT / "packaging/notices", notices)
    shutil.copyfile(ROOT / "apps/icons/LICENSE", notices / "Lucide.txt")
    subprocess.run([sys.executable, "-B", "-m", "tools.owner_guide"], cwd=ROOT, check=True)
    # Embedded in pymupdf/table.py, outside the wheel's dist-info notices.
    tables = Path(distribution("PyMuPDF").locate_file("pymupdf/table.py"))
    notice = ROOT / "packaging/pdfplumber.txt"
    if notice.read_text(encoding="utf8") not in tables.read_text(encoding="utf8"):
        raise ValueError("Review the pdfplumber attribution in the PyMuPDF wheel.")
    shutil.copy(notice, notices)
    shutil.copy(Path(sys.base_prefix) / "LICENSE.txt", notices / "CPython.txt")
    from native_inventory import components

    project_files = {
        installed,
        native_voice,
        *(OUTPUT / name for name in ("Reader.exe", "Editor.exe", "Batch.exe")),
    }
    sbom = list(components(OUTPUT, project_files, revision))
    for name in (
        "PyMuPDF",
        "PySide6_Essentials",
        "shiboken6",
        "pillow",
        "pypdf",
        "pyinstaller",
        "xlsxwriter",
        "mistune",
        "svg2pdf-py",
        "python-pptx",
        "typing_extensions",
        "lxml",
    ):
        dist = distribution(name)
        for file in dist.files:
            if ".dist-info" in str(file) and any(
                token in str(file).lower()
                for token in ("copying", "license", "notice", "svg2pdf_py.cyclonedx.json")
            ):
                if file.name == "LicenseRef-Qt-Commercial.txt":
                    continue
                out = notices / name / file.name
                out.parent.mkdir(exist_ok=True)
                shutil.copy(file.locate(), out)
        sbom.append(
            dict(
                type="library",
                name=name,
                version=dist.version,
                purl=f"pkg:pypi/{name.lower().replace('_', '-')}@{dist.version}",
            )
        )
    sbom.append(dict(type="library", name="CPython", version=sys.version.split()[0]))
    for name, version in (
        ("Qt", "6.11.3"),
        ("MuPDF", "1.28.2"),
        ("Tesseract", "5.5.5"),
        ("Leptonica", "1.87.0"),
        *codecs.items(),
    ):
        sbom.append(dict(type="library", name=name, version=version))
    ocr_files = json.loads((runtime / "manifest.json").read_text())
    for name, digest in ocr_files.items():
        if name.endswith(".traineddata"):
            sbom.append(dict(type="file", name=name, hashes=[dict(alg="SHA-256", content=digest)]))
    sbom.append(
        dict(
            type="library",
            name="Lucide",
            version=(ROOT / "apps/icons/REVISION").read_text().strip(),
        )
    )
    (OUTPUT / "sbom.cdx.json").write_text(
        json.dumps(
            dict(bomFormat="CycloneDX", specVersion="1.5", version=1, components=sbom), indent=2
        ),
        encoding="utf-8",
    )
    (OUTPUT / "BUILD.txt").write_text(
        "Private engineering build "
        + revision
        + "\nXpeditePdf Reader and Editor\nSee notices for review gates.\n"
    )
    converter = OUTPUT / "_internal/svg2pdf_py/svg2pdf_py.pyd"
    for item in (
        converter,
        notices / "svg2pdf-py/LICENSE",
        notices / "svg2pdf-py/svg2pdf_py.cyclonedx.json",
        notices / "SVG.md",
        notices / "ODS.md",
        notices / "ODT.md",
        notices / "ODP.md",
        notices / "EPUB.md",
        notices / "HTML.md",
        notices / "python-pptx/LICENSE",
        notices / "lxml/LICENSES.txt",
        notices / "typing_extensions/LICENSE",
        OUTPUT / "_internal/pptx/templates/default.pptx",
    ):
        if not item.is_file() or not item.stat().st_size:
            raise ValueError(f"Missing conversion component: {item.name}")
    manifest = {}
    for file in sorted(OUTPUT.rglob("*")):
        if file.is_file():
            with file.open("rb") as stream:
                manifest[str(file.relative_to(OUTPUT))] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
    (OUTPUT / "files.sha256.json").write_text(json.dumps(manifest, indent=2))
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as staging:
        package = Path(staging) / "XpeditePdf-portable.zip"
        portable_zip(OUTPUT, package, epoch)
        os.replace(package, OUTPUT.parent / package.name)
    print("Built", revision, "in", OUTPUT)


if __name__ == "__main__":
    main()
