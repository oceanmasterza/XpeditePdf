"""Assemble a private owner folder from a verified local checkpoint and existing pack."""

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import unquote
from zipfile import ZipFile

from core.translation.client import _verify_pack
from tools.checkpoint import ROOT, digest
from tools.owner_guide import _anchors
from tools.verify_bundle import MANIFEST, check_folder


def _inventory(folder):
    result = {}
    for path in folder.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"Unexpected redirected entry in kit: {path}")
        if path.is_file():
            result[str(path.relative_to(folder))] = digest(path)
    return result


def _guide(kit, prefix):
    text = kit.read(prefix + "START-HERE.md").decode("utf8")
    links = re.findall(r"\]\(([^)\n]+)\)", text)
    if not links:
        raise ValueError("Missing owner guide links.")
    for link in links:
        name, _, fragment = link.partition("#")
        target = prefix + unquote(name)
        if name and target not in kit.namelist():
            raise ValueError(f"Missing guide target: {target}")
        if fragment:
            page = kit.read(target).decode("utf8") if name else text
            if fragment not in _anchors(page):
                raise ValueError(f"Missing guide heading: {link}")
    print(f"Verified {len(links)} guide links in {kit.filename}.")


def _release(folder, revision):
    # Historical checkpoints retain their original paths, ZIP entries and hashes.
    suites = [folder / name for name in ("XpeditePdf", "PDFSuite") if (folder / name).is_dir()]
    if len(suites) != 1:
        raise ValueError("Expected one unambiguous checkpoint folder.")
    suite = suites[0]
    name = suite.name
    sample = f"{name}-samples-{revision}.zip"
    files = {
        f"{name}-Setup.exe",
        f"{name}-portable.zip",
        sample,
        f"{name}-source-{revision}.zip",
        f"{name}/Reader.exe",
        f"{name}/Editor.exe",
    }
    if (suite / "Batch.exe").exists():
        files.add(f"{name}/Batch.exe")
    for item in (folder / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        expected, name = item.split("  ")
        if name not in files or digest(folder / name) != expected:
            raise ValueError(f"Unknown or changed checkpoint file: {name}")
        files.remove(name)
    if files:
        raise ValueError("Incomplete release checksums.")
    return suite, folder / sample


def _translation_files(pack, suite):
    worker = _verify_pack(pack)
    if worker != pack / "worker.py":
        raise ValueError("Unexpected translation worker path.")
    for name in ("worker.py", "manifest.json", "NOTICES.md"):
        path = pack / name
        if not path.is_file() or digest(path) != digest(suite / "tools/translation" / name):
            raise ValueError(f"Translation file differs from checkpoint: {name}")
    files = _inventory(pack)
    manifest = json.loads((pack / "manifest.json").read_bytes())
    models = {
        str(Path(entry["name"])): entry["sha256"]
        for entry in manifest
        if entry["name"].startswith(("en-es/", "es-en/"))
    }
    extra = {
        name: h
        for name, h in files.items()
        if Path(name).parts[0] != "runtime"
        and name not in {"manifest.json", "worker.py", "NOTICES.md"}
    }
    if not models or extra != models:
        raise ValueError("Unexpected translation model contents.")
    return files


def _inputs(release, revision, pack, stage=None):
    suite, samples = _release(release, revision)
    files = check_folder(suite)
    files[MANIFEST] = digest(suite / MANIFEST)
    expected = {str(Path(suite.name) / name): value for name, value in files.items()}
    with (
        ZipFile(release / f"{suite.name}-portable.zip") as portable,
        ZipFile(samples) as examples,
    ):
        _guide(portable, suite.name + "/")
        _guide(examples, "")
        if sorted(portable.namelist()) != sorted(Path(k).as_posix() for k in expected):
            raise ValueError("Different portable file inventory.")
        names = examples.namelist()
        if len(names) != 26 or "START-HERE.md" not in names:
            raise ValueError("Incomplete sample set.")
        for name in names:
            if name != "START-HERE.md" and not re.fullmatch(r"Samples/[\w .-]+", name):
                raise ValueError("Unexpected sample name.")
            key = str(Path(name))
            if key in expected:
                raise ValueError("Duplicate sample name.")
            with examples.open(name) as stream:
                expected[key] = hashlib.file_digest(stream, "sha256").hexdigest()
        if stage is not None:
            portable.extractall(stage)
            examples.extractall(stage)
    if pack is not None:
        files = _translation_files(pack, suite)
        target = Path(suite.name) / "_internal/translation/v1"
        expected.update({str(target / name): h for name, h in files.items()})
        if stage is not None:
            shutil.copytree(pack, stage / target)
            _verify_pack(stage / target)
    return expected


def assemble(root, revision, pack=None):
    if os.name != "nt" or not re.fullmatch("[a-f0-9]{7,40}", revision):
        raise ValueError("Use a Windows checkpoint revision.")
    release = root / "dist" / revision
    destination = root / "build" / ("owner-local-" + revision)
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix="kit-") as tmp:
        stage = Path(tmp) / "ready"
        expected = _inputs(release, revision, pack, stage)
        if _inventory(stage) != expected:
            raise ValueError("Staged owner kit differs from its inputs.")
        with (stage / "local-checksums.json").open("x", encoding="utf8") as stream:
            json.dump(expected, stream, indent=2, sort_keys=True)
        stage.rename(destination)
    print(f"Verified {len(expected)} files in {destination}.")


def verify(root, revision, pack=None):
    """Recheck an existing kit against the checkpoint, including the optional pack."""
    if os.name != "nt" or not re.fullmatch("[a-f0-9]{7,40}", revision):
        raise ValueError("Use a Windows checkpoint revision.")
    destination = root / "build" / ("owner-local-" + revision)
    if not destination.is_dir() or destination.is_symlink() or destination.is_junction():
        raise ValueError("Expected a local owner kit directory.")
    actual = _inventory(destination)
    expected = _inputs(root / "dist" / revision, revision, pack)
    if actual.pop("local-checksums.json", None) is None or actual != expected:
        raise ValueError("Owner kit differs from its inputs.")
    if json.loads((destination / "local-checksums.json").read_bytes()) != expected:
        raise ValueError("Owner kit checksums differ from the checkpoint.")
    print(f"Reverified {len(expected)} files in {destination}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("--pack", type=Path, help="Trusted local translation/v1 folder")
    parser.add_argument("--verify", action="store_true", help="Recheck an existing kit in place")
    args = parser.parse_args()
    (verify if args.verify else assemble)(ROOT, args.revision, args.pack)
