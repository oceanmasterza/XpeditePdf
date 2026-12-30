"""Build the private per-user installer from the verified portable tree."""

import hashlib
import json
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WORK = ROOT / ".deps" / "installer"
DIST = ROOT / "dist"
NSIS_URL = "https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/nsis-3.13.zip"
NSIS_SHA256 = "ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8"
MANIFEST = "files.sha256.json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compiler(scratch):
    archive = WORK / "nsis-3.13.zip"
    if not archive.is_file() or digest(archive) != NSIS_SHA256:
        with urlopen(NSIS_URL, timeout=120) as response:
            data = response.read(4 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != NSIS_SHA256:
            raise ValueError("Unexpected NSIS archive digest.")
        archive.write_bytes(data)
    with zipfile.ZipFile(archive) as package:
        package.extractall(scratch)
    return scratch / "nsis-3.13" / "Bin" / "makensis.exe"


def inventory(source):
    """Compile only the portable build's verified relative paths."""
    files, folders = {}, []
    if source.is_symlink() or source.is_junction() or not source.is_dir():
        raise ValueError("Expected a portable folder. Run python packaging/portable.py.")
    for path in sorted(source.rglob("*")):
        rel = str(path.relative_to(source))
        if (
            path.is_symlink()
            or path.is_junction()
            or any(c in rel for c in '$"\r\n!%')
            or rel.casefold() in {"uninstall.exe", ".xpeditepdf.ini", ".pdfsuite.ini"}
        ):
            raise ValueError(f"Unsafe or reserved payload path: {rel}")
        if path.is_dir():
            folders.append(rel)
        elif path.is_file():
            files[rel] = digest(path)
        else:
            raise ValueError(f"Unexpected payload item: {rel}")
    if not {"Reader.exe", "Editor.exe", "LICENSE", MANIFEST}.issubset(files):
        raise ValueError("Missing portable application, licence or manifest.")
    declared = json.loads((source / MANIFEST).read_text(encoding="utf-8"))
    if {k: v for k, v in files.items() if k != MANIFEST} != declared:
        raise ValueError("Rebuild the portable folder. The payload differs from its manifest.")
    return files, folders


def generate(scratch, source, files, folders):
    """Use a compiled allowlist so modified manifests cannot redirect cleanup."""
    lines = [
        f'!define ID "{files[MANIFEST]}"',
        f"!define MAX_ROOT {250 - max(len(name) for name in files)}",
        "!macro InstallPayload",
        '  SetOutPath "$Stage"',
    ]
    parent = Path(".")
    for rel, sha in files.items():
        file = Path(rel)
        if file.parent != parent:
            parent = file.parent
            dest = "$Stage" if parent == Path(".") else f"$Stage\\{parent}"
            lines.append(f'  SetOutPath "{dest}"')
        lines += [
            f'  File "{source / file}"',
            f'  StrCpy $PathToCheck "$Stage\\{rel}"',
            "  Call Fingerprint",
            f'  StrCmp $Digest "{sha}" +2',
            "  Goto bad_payload",
        ]
    lines += ["!macroend", "!macro CheckDirectories"]
    for rel in folders:
        lines += [f'  StrCpy $PathToCheck "$Target\\{rel}"', "  Call un.CheckDirectory"]
    lines += ["!macroend", "!macro RemovePayload PREFIX"]
    for rel, sha in files.items():
        lines += [
            f'  StrCpy $PathToCheck "$Target\\{rel}"',
            f'  StrCpy $Expected "{sha}"',
            "  Call ${PREFIX}RemoveIfOwned",
        ]
    for rel in reversed(folders):
        lines.append(f'  RMDir "$Target\\{rel}"')
    lines.append("!macroend")
    (scratch / "payload.nsh").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def build(source: Path, output: Path):
    if os.name != "nt":
        raise RuntimeError("Build the installer on Windows.")
    if any(c in str(source) for c in '$"\r\n!%'):
        raise ValueError("Use a checkout path without NSIS metacharacters.")
    files, folders = inventory(source)
    WORK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        scratch = Path(tmp)
        exe = compiler(scratch)
        generate(scratch, source, files, folders)
        (scratch / "setup.nsi").write_bytes((HERE / "setup.nsi").read_bytes())
        env = dict(os.environ, NSISDIR=str(exe.parents[1]))
        subprocess.run(
            [str(exe), "/NOCONFIG", "/V2", "/WX", "setup.nsi"],
            cwd=scratch,
            env=env,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        (scratch / "XpeditePdf-Setup.exe").replace(output)
    print(f"Installer for {len(files)} files: {output}  SHA256 {digest(output)}")


if __name__ == "__main__":
    build(DIST / "XpeditePdf", DIST / "XpeditePdf-Setup.exe")
