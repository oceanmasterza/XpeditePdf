"""Build and verify the project-owned x64 SAPI bridge using the existing toolchain.

Run python -m tools.build_speech. The only installed artefact is the pinned
adapter under .deps/speech. No voices or Windows system binaries are copied.
"""

import os
import subprocess
import tempfile
from pathlib import Path

import pefile

from core.speech_native import ADAPTER
from tools.build_stage import MSVC, SDK, digest, toolchain

ROOT = Path(__file__).resolve().parents[1]
SPEECH = ROOT / ".deps/speech"
SOURCE = ROOT / "core/pdfspeech.cpp"
IMPORTS = {
    b"advapi32.dll",
    b"kernel32.dll",
    b"ole32.dll",
    b"vcruntime140.dll",
    b"vcruntime140_1.dll",
    b"api-ms-win-crt-heap-l1-1-0.dll",
    b"api-ms-win-crt-runtime-l1-1-0.dll",
    b"api-ms-win-crt-stdio-l1-1-0.dll",
    b"api-ms-win-crt-string-l1-1-0.dll",
}
EXPORTS = {
    "speech_" + k
    for k in "abi probe start start_speaker pause resume stop status copy close".split()
}


def compile_speech(work):
    """Compile in a fresh caller-owned directory and inspect the resulting PE."""
    target = work / "pdfspeech.dll"
    if os.path.lexists(target):
        raise FileExistsError(target)
    compiler, env = toolchain(work)
    env["INCLUDE"] += os.pathsep + str(
        Path(os.environ["ProgramFiles(x86)"]) / "Windows Kits/10/Include" / SDK / "winrt"
    )
    subprocess.run(
        [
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
            "/external:W0",
            "/external:anglebrackets",
            "/Fo:pdfspeech.obj",
            "/Fe:pdfspeech.dll",
            SOURCE,
            "/link",
            "sapi.lib",
            "ole32.lib",
            "advapi32.lib",
            "uuid.lib",
            "/INCREMENTAL:NO",
            "/NXCOMPAT",
            "/DYNAMICBASE",
            "/guard:cf",
            "/Brepro",
            "/MACHINE:X64",
        ],
        cwd=work,
        env=env,
        check=True,
        creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS,
    )
    inspect_dll(target)
    return target


def inspect_dll(path):
    """Validate architecture, executable hardening and approved imports and exports."""
    with pefile.PE(str(path)) as pe:
        if (
            pe.FILE_HEADER.Machine != 0x8664
            or pe.OPTIONAL_HEADER.DllCharacteristics & 0x4160 != 0x4160
        ):
            raise RuntimeError("Unexpected target or missing hardening.")
        imports = {e.dll.lower() for e in pe.DIRECTORY_ENTRY_IMPORT}
        exports = {e.name.decode("ascii") for e in pe.DIRECTORY_ENTRY_EXPORT.symbols}
        if not imports <= IMPORTS or exports != EXPORTS:
            raise RuntimeError("Review speech imports and exports.")


def main():
    SPEECH.mkdir(mode=0o700, parents=True, exist_ok=True)
    if SPEECH.resolve(strict=True) != SPEECH:
        raise ValueError("Unexpected speech directory")
    with tempfile.TemporaryDirectory(dir=SPEECH) as folder:
        built = compile_speech(Path(folder))
        sha = digest(built)
        if sha != ADAPTER:
            raise ValueError(f"Unverified speech adapter {sha}. Review the toolchain and source.")
        installed = SPEECH / built.name
        if installed.is_symlink() or installed.is_junction():
            raise ValueError("Unexpected speech location")
        if not installed.is_file() or digest(installed) != sha:
            built.replace(installed)
        print("MSVC", MSVC, "SDK", SDK, installed.name, sha)


if __name__ == "__main__":
    main()
