"""Guard both PyInstaller analysis provenance and final executable order."""

import marshal
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from zipfile import ZipFile

import PyInstaller
import pytest

from tools import checkpoint

ROOT = Path(__file__).resolve().parents[1]
HOOKS = Path(PyInstaller.__file__).resolve().parent / "hooks/rthooks"
STOCK = (
    "pyi_rth_inspect",
    "pyi_rth_pkgutil",
    "pyi_rth_pyside6",
    "pyi_rth_multiprocessing",
)
ORDER = run_path(str(ROOT / "packaging/hook_order.py"))


def entries(name):
    paths = [ROOT / "packaging/worker_bootstrap.py"]
    if name == "Reader":
        paths.append(ROOT / "packaging/worker_prime.py")
    paths.extend(HOOKS / (key + ".py") for key in STOCK)
    paths.append(ROOT / "apps" / name.lower() / "main.py")
    return [(file.stem, str(file), "PYSOURCE") for file in paths]


@pytest.mark.parametrize("name", ["Reader", "Editor", "Batch"])
def test_runtime_hooks_use_exact_original_entries(name, tmp_path):
    raw = entries(name)
    result = ORDER["scripts"](ROOT, name, raw)
    if name in ("Editor", "Batch"):
        assert result == raw
    else:
        assert result == [raw[i] for i in (0, 2, 3, 5, 1, 4, 6)]
    foreign = tmp_path / "worker_bootstrap.py"
    foreign.write_bytes(Path(raw[0][1]).read_bytes())
    for invalid in (
        raw[1:],
        [*raw, raw[-1]],
        [raw[1], raw[0], *raw[2:]],
        [(raw[0][0], str(foreign), raw[0][2]), *raw[1:]],
        [(raw[0][0], raw[0][1], "PYMODULE"), *raw[1:]],
    ):
        with pytest.raises(RuntimeError):
            ORDER["scripts"](ROOT, name, invalid)


def test_unknown_version_needs_review(monkeypatch):
    monkeypatch.setattr(PyInstaller, "__version__", "next")
    with pytest.raises(RuntimeError, match="toolchain"):
        ORDER["scripts"](ROOT, "Reader", entries("Reader"))


def test_final_script_order_check(monkeypatch, tmp_path):
    def executable(path):
        name = Path(path).stem
        order = tuple(row[0] for row in ORDER["scripts"](ROOT, name, entries(name)))
        if name == bad:
            order = (*order[:-2], order[-1], order[-2])
        toc = {key: ("s",) for key in ("pyiboot01_bootstrap", *order)}
        return SimpleNamespace(toc=toc)

    verify = ORDER["verify"]
    monkeypatch.setitem(verify.__globals__, "CArchiveReader", executable)
    bad = None
    verify(tmp_path)
    for bad in ("Reader", "Editor", "Batch"):
        with pytest.raises(RuntimeError, match=bad):
            verify(tmp_path)


def test_compiled_project_matches_git_archive(monkeypatch, tmp_path):
    source = tmp_path / "source.zip"
    with ZipFile(source, "x") as archive:
        for path in (
            "apps/reader/main.py",
            "apps/editor/main.py",
            "apps/batch/main.py",
            "packaging/worker_prime.py",
            "packaging/worker_bootstrap.py",
            "core/__init__.py",
            "core/feature.py",
        ):
            archive.writestr(path, f"value = {path!r}")
        archive.writestr("tests/fixture.py", "ignored = True")

    def code(path):
        return compile(f"value = {path!r}", "bundled.py", "exec", dont_inherit=True)

    modules = {"core": code("core/__init__.py"), "core.feature": code("core/feature.py")}

    def executable(filename):
        name = Path(filename).stem.lower()

        def script(key):
            path = f"apps/{name}/main.py" if key == "main" else f"packaging/{key}.py"
            return marshal.dumps(code(path))

        embedded = SimpleNamespace(toc=modules, extract=modules.__getitem__)
        return SimpleNamespace(extract=script, open_embedded_archive=lambda _: embedded)

    monkeypatch.setattr(checkpoint, "CArchiveReader", executable)
    checkpoint.check_project_code(source, tmp_path)
    modules["core.feature"] = code("other.py")
    with pytest.raises(ValueError, match="core/feature.py"):
        checkpoint.check_project_code(source, tmp_path)
    del modules["core.feature"]
    with pytest.raises(ValueError, match="module mismatch"):
        checkpoint.check_project_code(source, tmp_path)
