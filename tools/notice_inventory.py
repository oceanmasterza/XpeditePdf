"""Reconcile a trusted XpeditePdf build with its local wheel notice records."""

import argparse
import base64
import hashlib
import json
import sys
from importlib.metadata import distribution
from pathlib import Path, PureWindowsPath

from tools.verify_bundle import check_folder

ROOT = Path(__file__).resolve().parents[1]
QT = {"PySide6_Essentials", "shiboken6"}
WHEELS = QT | {
    "PyMuPDF",
    "pillow",
    "pypdf",
    "pyinstaller",
    "xlsxwriter",
    "mistune",
    "svg2pdf-py",
    "python-pptx",
    "typing_extensions",
    "lxml",
}


def wheel_notices(name, dist, files):
    """Match shipped notices directly to RECORD, including nested licence files."""
    notices = {}
    skipped = []
    for entry in dist.files or ():
        if not entry.parts[0].endswith(".dist-info"):
            continue
        if not any(
            s in entry.as_posix().lower() for s in ("license", "notice", "copying", "cyclonedx")
        ):
            continue
        if name in QT and entry.name == "LicenseRef-Qt-Commercial.txt":
            skipped.append(entry.name)
            continue
        path = f"notices/{name}/{entry.name}"
        if path in notices:
            raise ValueError(f"Overlapping notice destinations for {path}")
        if entry.hash is None or entry.hash.mode != "sha256":
            raise ValueError(f"Missing SHA-256 record for {entry}")
        expected = base64.urlsafe_b64decode(entry.hash.value + "==").hex()
        if files.get(path) != expected:
            raise ValueError(f"Missing or changed wheel notice {path}")
        notices[path] = expected
    if not notices and not skipped:
        raise ValueError(f"No notices identified for {name}")
    return dict(version=dist.version, notices=notices, excluded=skipped)


def audit(bundle):
    files = {PureWindowsPath(k).as_posix(): v for k, v in check_folder(bundle).items()}
    components = json.loads((bundle / "sbom.cdx.json").read_bytes())["components"]
    libraries = [c for c in components if c.get("purl", "").startswith("pkg:pypi/")]
    if len(libraries) != len(WHEELS) or {c["name"] for c in libraries} != WHEELS:
        raise ValueError("Review changed or duplicate wheel inventory")
    wheels = {}
    for component in libraries:
        name = component["name"]
        dist = distribution(name)
        if dist.version != component["version"]:
            raise ValueError(f"Expected the original build environment for {name}")
        wheels[name] = wheel_notices(name, dist, files)
    sources = {
        "LICENSE": ROOT / "LICENSE",
        "notices/CPython.txt": Path(sys.base_prefix) / "LICENSE.txt",
        "notices/pdfplumber.txt": ROOT / "packaging/pdfplumber.txt",
        "notices/Lucide.txt": ROOT / "apps/icons/LICENSE",
        "notices/GPL-3.0.txt": ROOT / "packaging/notices/GPL-3.0.txt",
        "notices/LGPL-3.0.txt": ROOT / "packaging/notices/LGPL-3.0.txt",
    }
    for path, source in sources.items():
        if files.get(path) != hashlib.sha256(source.read_bytes()).hexdigest():
            raise ValueError(f"Missing or changed notice {path}")
    return dict(
        wheels=wheels,
        standalone={name: files[name] for name in sources},
        review="Qt open-source notices and corresponding sources require separate review.",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    print(json.dumps(audit(parser.parse_args().bundle), indent=2, sort_keys=True))
