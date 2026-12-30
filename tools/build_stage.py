"""Build the private Windows stream adapter from the pinned PyMuPDF wheel."""

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path

import pefile
import pymupdf

from core.stage import ADAPTER, _check_runtime

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / ".deps/stage"
SOURCE = ROOT / "core/pdfstage.cpp"
MSVC = "14.44.35207"
SDK = "10.0.26100.0"
HEADERS = "34f2ea49009c7fb42bdb6b1df8ed8e434f77f9d6f3da49a94fef23fdf4f83ef9"
LIB = "53551847c2eb0f7168a4cd1f61a8113422fbe37d7044446040923b4502253ea5"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs():
    devel = Path(pymupdf.__file__).resolve().parent / "mupdf-devel"
    include = devel / "include"
    lib = devel / "lib/mupdfcpp64.lib"
    checksum = hashlib.sha256()
    for file in sorted(include.rglob("*")):
        if file.is_file():
            name = file.relative_to(devel).as_posix().encode()
            checksum.update(name + b"\0" + hashlib.sha256(file.read_bytes()).digest())
    if checksum.hexdigest() != HEADERS or digest(lib) != LIB:
        raise ValueError("Use the exact x64 PyMuPDF 1.28.2 Windows wheel")
    return include, lib


def toolchain(work):
    programs = Path(os.environ["ProgramFiles(x86)"])
    locator = programs / "Microsoft Visual Studio/Installer/vswhere.exe"
    output = subprocess.check_output(
        [
            locator,
            "-utf8",
            "-products",
            "*",
            "-version",
            "[17,18)",
            "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
            "-property",
            "installationPath",
        ]
    )
    for installation in output.decode("utf-8-sig").splitlines():
        vc = Path(installation) / "VC/Tools/MSVC" / MSVC
        compiler = vc / "bin/Hostx64/x64/cl.exe"
        if compiler.is_file():
            break
    else:
        raise RuntimeError(f"Visual Studio 2022 x64 C++ tools {MSVC} required")
    kit = programs / "Windows Kits/10"
    inc, lib = kit / "Include" / SDK, kit / "Lib" / SDK
    headers = [vc / "include", inc / "ucrt", inc / "shared", inc / "um"]
    libs = [vc / "lib/x64", lib / "ucrt/x64", lib / "um/x64"]
    if not all(path.is_dir() for path in headers + libs):
        raise RuntimeError(f"Windows SDK {SDK} headers and libraries required")
    windows = Path(os.environ["SystemRoot"])
    env = dict(
        SystemRoot=str(windows),
        PATH=os.pathsep.join(map(str, [compiler.parent, windows / "System32", windows])),
        TEMP=str(work),
        TMP=str(work),
        INCLUDE=os.pathsep.join(map(str, headers)),
        LIB=os.pathsep.join(map(str, libs)),
    )
    return compiler, env


def inspect_dll(path, *, inject=False):
    allowed = {
        b"mupdfcpp64.dll",
        b"kernel32.dll",
        b"vcruntime140.dll",
        b"vcruntime140_1.dll",
        b"api-ms-win-crt-runtime-l1-1-0.dll",
        b"api-ms-win-crt-heap-l1-1-0.dll",
    }
    exports = {
        b"stream_abi",
        b"stream_open",
        b"stream_open_source",
        b"stream_status",
        b"stream_finish",
    }
    if inject:
        exports.update((b"configure", b"counter"))
    with pefile.PE(str(path)) as pe:
        imports = {entry.dll.lower() for entry in pe.DIRECTORY_ENTRY_IMPORT}
        if not imports <= allowed or b"mupdfcpp64.dll" not in imports:
            raise ValueError(f"Review unmanaged stage imports {imports}")
        if (
            pe.FILE_HEADER.Machine != 0x8664
            or pe.OPTIONAL_HEADER.DllCharacteristics & 0x4160 != 0x4160
            or {s.name for s in pe.DIRECTORY_ENTRY_EXPORT.symbols} != exports
        ):
            raise ValueError("Unexpected stage architecture, protection flags or exports")


def compile_stage(folder, *, inject=False):
    """Write only into a caller-owned build folder, never into site-packages."""
    include, lib = inputs()
    compiler, env = toolchain(folder)
    name = "injected" if inject else "pdfstage"
    target = folder / (name + ".dll")
    if target.exists():
        raise FileExistsError(target)
    options = [
        compiler,
        "/nologo",
        "/std:c++17",
        "/EHsc",
        "/LD",
        "/O2",
        "/MD",
        "/W4",
        "/WX",
        "/GS",
        "/guard:cf",
        "/Brepro",
        "/D_CRT_SECURE_NO_WARNINGS",
        "/external:W0",
        "/external:I" + str(include),
        "/Fe:" + target.name,
        "/Fo:" + name + ".obj",
    ]
    if inject:
        options.append("/DSTAGE_INJECT_FAULTS")
    subprocess.run(
        [
            *options,
            SOURCE,
            "/link",
            lib,
            "/INCREMENTAL:NO",
            "/NXCOMPAT",
            "/DYNAMICBASE",
            "/guard:cf",
            "/Brepro",
        ],
        cwd=folder,
        env=env,
        check=True,
    )
    inspect_dll(target, inject=inject)
    return target


def main():
    _check_runtime()
    STAGE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STAGE) as temp:
        path = compile_stage(Path(temp))
        installed = STAGE / path.name
        sha = digest(path)
        if sha != ADAPTER:
            raise ValueError(f"Unverified stage binary {sha}. Review the toolchain and source.")
        if installed.is_symlink() or installed.is_junction():
            raise ValueError("Unexpected stage location")
        if not installed.is_file() or digest(installed) != sha:
            path.replace(installed)
        print("MSVC", MSVC, "SDK", SDK, path.name, sha)


if __name__ == "__main__":
    main()
