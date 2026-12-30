"""Exercise the frozen Reader hook without changing the test process or starting Qt."""

import builtins
import os
import pathlib
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
UTILS = Path(find_spec("PyInstaller").origin).parent / "fake-modules/_pyi_rth_utils/__init__.py"


class Reader:
    """Private imports, exit handlers and environment, including the pinned PATH helper."""

    def __init__(self, folder):
        suite = folder / "Reader résumé"
        self.sys = SimpleNamespace(
            platform="win32",
            executable=str(suite / "READER.exe"),
            argv=["Reader.exe", "étude.pdf", "second.pdf"],
            frozen=True,
            _MEIPASS=str(suite / "_internal"),
            modules={},
        )
        self.env = {"OTHER": "preserve"}
        self.worker = SimpleNamespace(
            proc=SimpleNamespace(is_alive=Mock(return_value=True)),
            job=SimpleNamespace(restriction=None),
            close=Mock(),
        )
        self.spawned = []
        self.spawn = Mock(side_effect=self.start)
        self.register = Mock()
        self.show = Mock()
        self.mp = SimpleNamespace(process=SimpleNamespace(ORIGINAL_DIR=None), freeze_support=Mock())
        self.imports = {
            "atexit": SimpleNamespace(register=self.register),
            "sys": self.sys,
            "multiprocessing": self.mp,
            "os": SimpleNamespace(
                path=os.path, pathsep=os.pathsep, fspath=os.fspath, environ=self.env
            ),
            "pathlib": pathlib,
            "core.worker": SimpleNamespace(DocumentWorker=self.spawn),
            "window": SimpleNamespace(launch=self.show),
        }
        self.imports["_pyi_rth_utils"] = self.load(UTILS)
        self.app = self.imports["apps"] = self.load(ROOT / "apps/__init__.py")

    def start(self):
        self.spawned.append((self.mp.freeze_support.called, self.env.copy()))
        return self.worker

    def load(self, path):
        def lookup(name, *args, **kwargs):
            if name not in self.imports:
                raise ImportError(name)
            return self.imports[name]

        module = ModuleType(path.stem)
        module.__builtins__ = dict(vars(builtins), __import__=lookup)
        exec(compile(path.read_bytes(), str(path), "exec"), vars(module))
        return module

    def prime(self):
        self.load(ROOT / "packaging/worker_prime.py")


@pytest.fixture
def reader(tmp_path):
    return Reader(tmp_path)


@pytest.mark.parametrize(
    "override",
    [
        {"platform": "linux"},
        {"frozen": False},
        {"_MEIPASS": None},
        {"executable": "Editor.exe"},
        {"executable": "NotReader.exe"},
        {"modules": {"PySide6": object()}},
        {"modules": {"PySide6.QtCore": object()}},
        {"argv": ["Reader.exe"]},
        {"argv": ["Reader.exe", ""]},
        {"argv": ["Reader.exe", "-c", "pass"]},
        {"argv": ["Reader.exe", "--multiprocessing-fork", "parent_pid=42"]},
    ],
)
def test_ineligible_launch_skips_hook(reader, override):
    vars(reader.sys).update(override)
    reader.prime()
    reader.mp.freeze_support.assert_not_called()
    reader.register.assert_not_called()
    reader.spawn.assert_not_called()
    assert reader.env == {"OTHER": "preserve"}
    assert reader.app._take_worker() is reader.app._UNSET
    if "argv" in override:
        reader.app.launch(False)
        reader.show.assert_called_once_with(False, worker=None)
        reader.spawn.assert_not_called()


def test_unpatched_multiprocessing_skips_prime(reader):
    reader.mp.process.ORIGINAL_DIR = "cwd"
    reader.prime()
    reader.mp.freeze_support.assert_not_called()
    reader.spawn.assert_not_called()


@pytest.mark.parametrize("editor", [True, False])
def test_ordinary_file_launch_still_overlaps_imports(reader, editor):
    reader.app.launch(editor)
    assert reader.spawned == [(False, {"OTHER": "preserve"})]
    reader.show.assert_called_once_with(editor, worker=reader.worker)
    reader.worker.close.assert_called_once_with()


@pytest.mark.parametrize("case", ["absent", "empty", "prefix", "present"])
def test_hook_mirrors_qt_for_one_worker_then_restores_before_show(reader, case):
    base = reader.sys._MEIPASS
    qt = Path(base) / "PySide6"
    prefix = str(qt.resolve())
    expected_path = [prefix, base]
    if case == "empty":
        reader.env.update(PATH="", QT_PLUGIN_PATH="", QML2_IMPORT_PATH="")
    elif case == "prefix":
        reader.env.update(PATH=base + "-other", QT_PLUGIN_PATH="original")
        expected_path.append(reader.env["PATH"])
    elif case == "present":
        # PyInstaller preserves the original location of an exact match.
        # The pinned PySide6 setup still unconditionally prepends its own path.
        paths = ["tools", base, prefix, "tools"]
        reader.env.update(PATH=os.pathsep.join(paths), QML2_IMPORT_PATH="original")
        expected_path = [prefix, *paths]
    before = reader.env.copy()
    for _ in range(2):
        reader.prime()
        assert reader.env == before
    expected = {
        "PATH": os.pathsep.join(expected_path),
        "QT_PLUGIN_PATH": str(qt / "plugins"),
        "QML2_IMPORT_PATH": str(qt / "qml"),
        "OTHER": "preserve",
    }
    assert reader.spawned == [(True, expected)]
    reader.register.assert_called_once_with(reader.app._release_unclaimed)
    reader.app.launch(False)
    reader.show.assert_called_once_with(False, worker=reader.worker)
    reader.register.call_args.args[0]()
    reader.worker.close.assert_called_once_with()
    assert reader.app._take_worker() is reader.app._UNSET


@pytest.mark.parametrize("fault", [OSError, RuntimeError, "restricted", "dead"])
def test_failed_prime_leaves_retry_to_bridge(reader, fault):
    if fault == "restricted":
        reader.worker.job.restriction = PermissionError("nested job")
    elif fault != "dead":
        reader.spawn.side_effect = fault("failed to start")
    reader.prime()
    if fault == "dead":
        reader.worker.proc.is_alive.return_value = False
    elif fault == "restricted":
        reader.worker.close.assert_called_once_with(notify=False)
    reader.prime()
    assert reader.env == {"OTHER": "preserve"}
    reader.app.launch(False)
    reader.spawn.assert_called_once_with()
    reader.show.assert_called_once_with(False, worker=None)
    reader.app._release_unclaimed()
    if fault in ("restricted", "dead"):
        reader.worker.close.assert_called_once_with(notify=False)
    else:
        reader.worker.close.assert_not_called()


def test_exit_without_handoff_releases_worker_once(reader):
    reader.prime()
    cleanup = reader.register.call_args.args[0]
    cleanup()
    cleanup()
    reader.worker.close.assert_called_once_with(notify=False)
    assert reader.app._take_worker() is reader.app._UNSET


def test_exit_registration_failure_restores_environment_and_releases_worker(reader):
    reader.env.update(PATH="custom", QML2_IMPORT_PATH="")
    before = reader.env.copy()
    reader.register.side_effect = RuntimeError("registration")
    with pytest.raises(RuntimeError, match="registration"):
        reader.prime()
    assert reader.env == before
    reader.worker.close.assert_called_once_with(notify=False)
    assert reader.app._take_worker() is reader.app._UNSET


@pytest.mark.parametrize("failure", ["import", "show"])
def test_failure_after_handoff_closes_worker_once(reader, failure):
    reader.prime()
    if failure == "import":
        del reader.imports["window"]
    else:
        reader.show.side_effect = RuntimeError("window")
    with pytest.raises(ImportError if failure == "import" else RuntimeError, match="window"):
        reader.app.launch(False)
    reader.register.call_args.args[0]()
    reader.worker.close.assert_called_once_with()
