"""Build-time checks for frozen launch ordering. No app startup imports."""

import sys
from importlib.metadata import version
from pathlib import Path

import PyInstaller
from PyInstaller.archive.readers import CArchiveReader

_STOCK = (
    "pyi_rth_inspect",
    "pyi_rth_pkgutil",
    "pyi_rth_pyside6",
    "pyi_rth_multiprocessing",
)


def expected(name):
    if name == "Reader":
        return ("worker_bootstrap", *_STOCK[:2], _STOCK[3], "worker_prime", _STOCK[2], "main")
    if name in ("Editor", "Batch"):
        return ("worker_bootstrap", *_STOCK, "main")
    raise ValueError("Unknown application")


def scripts(root, name, entries):
    """Keep both hooks in Analysis. Change execution order only after validating it."""
    if (
        PyInstaller.__version__ != "6.22.3"
        or version("pyinstaller-hooks-contrib") != "2026.11"
        or version("PySide6_Essentials") != "6.11.3"
    ):
        raise RuntimeError("Review worker launch on the new build toolchain.")
    hooks = Path(PyInstaller.__file__).resolve().parent / "hooks" / "rthooks"
    if not hooks.is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError("Unexpected PyInstaller hook origin.")
    source = {"worker_bootstrap": root / "packaging/worker_bootstrap.py"}
    if name == "Reader":
        source["worker_prime"] = root / "packaging/worker_prime.py"
    source.update({entry: hooks / f"{entry}.py" for entry in _STOCK})
    source["main"] = root / "apps" / name.lower() / "main.py"
    if any(path.resolve(strict=True) != path.absolute() for path in source.values()):
        raise RuntimeError("Unexpected runtime hook target.")
    actual = [(entry, Path(path).resolve(strict=True), kind) for entry, path, kind in entries]
    if actual != [(entry, path, "PYSOURCE") for entry, path in source.items()]:
        found = [entry for entry, _, _ in entries]
        raise RuntimeError(f"Review {name} runtime script order and origin. Found {found}.")
    by_name = {entry[0]: entry for entry in entries}
    return [by_name[key] for key in expected(name)]


def verify(folder):
    """Check final CArchive execution order, including the bootloader script."""
    for name in ("Reader", "Editor", "Batch"):
        archive = CArchiveReader(str(folder / (name + ".exe")))
        scripts = tuple(key for key, item in archive.toc.items() if item[-1] == "s")
        if scripts != ("pyiboot01_bootstrap", *expected(name)):
            raise RuntimeError(f"Unexpected packaged runtime hooks in {name}.")
