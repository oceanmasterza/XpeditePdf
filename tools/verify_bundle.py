"""Check portable ZIP against the build, optionally comparing a second source build."""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "files.sha256.json"


def check_folder(root):
    files = json.loads((root / MANIFEST).read_bytes())
    actual = {str(file.relative_to(root)) for file in root.rglob("*") if file.is_file()}
    if set(files) | {MANIFEST} != actual:
        raise ValueError(f"Unexpected file list in {root}")
    for name, expected in files.items():
        with (root / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Changed payload {name}")
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", type=Path, help="Second extracted XpeditePdf directory")
    args = parser.parse_args()
    folder = ROOT / "dist/XpeditePdf"
    primary = check_folder(folder)
    with zipfile.ZipFile(ROOT / "dist/XpeditePdf-portable.zip") as package:
        names = ["XpeditePdf/" + PureWindowsPath(n).as_posix() for n in [*primary, MANIFEST]]
        if sorted(package.namelist()) != sorted(names):
            raise ValueError("Unexpected file names in ZIP")
        if package.read("XpeditePdf/" + MANIFEST) != (folder / MANIFEST).read_bytes():
            raise ValueError("Archived manifest differs")
        for name, expected in primary.items():
            with package.open("XpeditePdf/" + PureWindowsPath(name).as_posix()) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError(f"ZIP mismatch for {name}")
    print("Directory and ZIP agree on", len(primary), "hashes and the manifest.")
    if args.compare:
        other_zip = args.compare.parent / "XpeditePdf-portable.zip"
        local_zip = ROOT / "dist/XpeditePdf-portable.zip"
        if args.compare.samefile(folder) or other_zip.samefile(local_zip):
            raise ValueError("Comparison needs a separate build directory and archive.")
        second = check_folder(args.compare)
        if set(second) != set(primary):
            raise ValueError("Different file inventories across builds")
        changed = [name for name in primary if second[name] != primary[name]]
        print("Byte differences between independent builds", changed)
        native = [n for n in primary if n.lower().endswith((".pyd", ".dll"))]
        if set(changed) & set(native):
            raise ValueError("Native runtime digest mismatch")
        print("All", len(native), "native runtime DLLs and extensions match.")
        if changed:
            raise ValueError("Independent builds have differing payloads")
        if (args.compare / MANIFEST).read_bytes() != (folder / MANIFEST).read_bytes():
            raise ValueError("Portable manifests differ")
        with other_zip.open("rb") as other, local_zip.open("rb") as local:
            if (
                hashlib.file_digest(other, "sha256").digest()
                != hashlib.file_digest(local, "sha256").digest()
            ):
                raise ValueError("Portable archives differ")
        print("Portable archives match byte for byte.")


if __name__ == "__main__":
    main()
