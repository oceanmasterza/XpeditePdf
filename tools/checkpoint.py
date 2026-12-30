"""Build a new local checkpoint twice from the same committed Git archive.

Use two pinned Python environments. All installation tests and optional model
setup are separate commands. No publishing, registration or desktop actions.
"""

import argparse
import hashlib
import json
import marshal
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

from PyInstaller.archive.readers import CArchiveReader

from tools.verify_bundle import check_folder

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf8").strip()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_archive(path):
    with ZipFile(path) as archive:
        files = archive.namelist()
        if len(files) != len(set(files)) or archive.testzip() is not None:
            raise ValueError(f"Invalid archive {path}")


def check_project_code(source, folder):
    """Compare this build's trusted Python payloads against the committed ZIP."""
    with ZipFile(source) as archive:
        entries = {"apps/reader/main.py", "apps/editor/main.py", "apps/batch/main.py"}
        modules = {}
        for path in archive.namelist():
            if (
                path in entries
                or not path.startswith(("core/", "apps/"))
                or not path.endswith(".py")
            ):
                continue
            module = path[:-3].removesuffix("/__init__").replace("/", ".")
            if module in modules:
                raise ValueError(f"Ambiguous source module {module}")
            modules[module] = path

        def check(code, path):
            original = compile(archive.read(path), code.co_filename, "exec", dont_inherit=True)
            if original != code:
                raise ValueError(f"Compiled code differs from source for {path}")

        for name in ("Reader", "Editor", "Batch"):
            package = CArchiveReader(str(folder / (name + ".exe")))
            frozen = package.open_embedded_archive("PYZ.pyz")
            found = {key for key in frozen.toc if key.partition(".")[0] in ("apps", "core")}
            if found != modules.keys():
                raise ValueError(f"{name} module mismatch: {sorted(found ^ modules.keys())}")
            for module, path in modules.items():
                check(frozen.extract(module), path)
            check(marshal.loads(package.extract("main")), f"apps/{name.lower()}/main.py")
            hooks = ["worker_bootstrap"]
            if name == "Reader":
                hooks.append("worker_prime")
            for hook in hooks:
                check(marshal.loads(package.extract(hook)), f"packaging/{hook}.py")
            print(f"{name} matched {len(modules)} project modules, entry point and worker hooks.")


def build(tree, interpreter, revision, *, comparison=None):
    def run(name, *args):
        log = tree / f"{name}.log"
        print(tree.name, name, flush=True)
        with log.open("xb") as stream:
            result = subprocess.run(
                [interpreter, "-B", *args], cwd=tree, stdout=stream, stderr=subprocess.STDOUT
            )
        if result.returncode:
            raise RuntimeError(f"{name} failed. Inspect {log}")

    # Restage rather than copying a previous build's runtime or trusting its manifest.
    pins = json.loads((tree / "tools/ocr/runtime.lock.json").read_bytes())
    for name in pins:
        cache = ROOT / ".deps/ocr/cache" / name
        if cache.is_file():
            target = tree / ".deps/ocr/cache" / name
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(cache, target)
    run("ocr", "tools/ocr/fetch.py")
    run("compile", "packaging/portable.py")
    run("verify", "tools/verify_bundle.py")
    run("notices", "-m", "tools.notice_inventory", "dist/XpeditePdf")
    run("origins", "-m", "tools.native_origins", ".", "--out", "native-origins.json")
    if comparison is None:
        nsis = ROOT / ".deps/installer/nsis-3.13.zip"
        if nsis.is_file():
            (tree / ".deps/installer").mkdir()
            shutil.copyfile(nsis, tree / ".deps/installer" / nsis.name)
        run("installer", "packaging/installer/build.py")
        run("samples", "-m", "tools.owner_samples", f"dist/XpeditePdf-samples-{revision}.zip")


def assemble(tree, other, interpreter, revision, source):
    with (other / "compare.log").open("xb") as log:
        subprocess.run(
            [interpreter, "-B", "tools/verify_bundle.py", "--compare", tree / "dist/XpeditePdf"],
            cwd=other,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )
    if (tree / "native-origins.json").read_bytes() != (other / "native-origins.json").read_bytes():
        raise ValueError("Independent origin reports differ")
    if (tree / "notices.log").read_bytes() != (other / "notices.log").read_bytes():
        raise ValueError("Independent notice reports differ")
    folder = tree / "dist"
    check_project_code(source, folder / "XpeditePdf")
    out = ROOT / "dist" / revision
    if os.path.lexists(out):
        raise FileExistsError(out)
    shutil.copyfile(source, folder / source.name)
    entries = [
        "XpeditePdf-Setup.exe",
        "XpeditePdf-portable.zip",
        source.name,
        f"XpeditePdf-samples-{revision}.zip",
        "XpeditePdf/Reader.exe",
        "XpeditePdf/Editor.exe",
        "XpeditePdf/Batch.exe",
    ]
    for name in entries:
        if name.endswith(".zip"):
            check_archive(folder / name)
    data = {
        name: {"size": (folder / name).stat().st_size, "sha256": digest(folder / name)}
        for name in entries
    }
    with (tree / "artifacts.json").open("x", encoding="utf8") as record:
        json.dump(data, record, indent=2)
    with (folder / "SHA256SUMS.txt").open("x", encoding="ascii", newline="\n") as sums:
        for name, info in data.items():
            sums.write(f"{info['sha256']}  {name}\n")
    # Only expose an entirely copied and rechecked folder. On Windows rename
    # refuses to replace a racing directory. Retain failed stages for inspection.
    out.parent.mkdir(exist_ok=True)
    incoming = out.parent / ("incoming-" + revision)
    shutil.copytree(folder, incoming)
    if check_folder(incoming / "XpeditePdf") != check_folder(folder / "XpeditePdf"):
        raise ValueError("Staged payload differs")
    for name, info in data.items():
        if digest(incoming / name) != info["sha256"]:
            raise ValueError(f"Staged file differs: {name}")
    incoming.rename(out)
    print(out, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--second", type=Path, required=True, help="Second trusted Python interpreter"
    )
    args = parser.parse_args()
    first = Path(sys.executable).resolve(strict=True)
    second = args.second.resolve(strict=True)
    if os.name != "nt" or first.samefile(second) or second.name.lower() != "python.exe":
        parser.error("Use separate Windows Python environments")
    if git("status", "--porcelain"):
        parser.error("Commit intended source and preserve unrelated changes before building")
    head = git("rev-parse", "HEAD")
    revision = git("rev-parse", "--short", head)
    tree = ROOT / "build" / ("preview-" + revision)
    other = ROOT / "build" / ("repro-" + revision)
    for path in (tree, other, ROOT / "dist" / revision):
        if os.path.lexists(path):
            raise FileExistsError(path)
    tree.mkdir(parents=True)
    source = tree / f"XpeditePdf-source-{revision}.zip"
    git("archive", "--format=zip", "-o", source, head)
    check_archive(source)
    with ZipFile(source) as archive:
        if "ASTRA_MASTER.md" in archive.namelist():
            raise ValueError("Owner brief must remain local")
        if archive.read("packaging/revision.txt").decode().split()[0] != revision:
            raise ValueError("Inconsistent source version")
        other.mkdir()
        for target in (tree, other):
            archive.extractall(target)
    with ThreadPoolExecutor(max_workers=2) as pool:
        primary = pool.submit(build, tree, first, revision)
        repeat = pool.submit(build, other, second, revision, comparison=tree)
        primary.result()
        repeat.result()
    assemble(tree, other, second, revision, source)


if __name__ == "__main__":
    main()
