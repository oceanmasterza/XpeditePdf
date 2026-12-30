"""Early worker for file launches of the pinned frozen Windows Reader only."""


def _prime_reader():
    import sys

    if (
        sys.platform != "win32"
        or not getattr(sys, "frozen", False)
        or not getattr(sys, "_MEIPASS", None)
        or len(sys.argv) < 2
        or not sys.argv[1]
        or sys.argv[1].startswith("-")
        or "PySide6" in sys.modules
        or "PySide6.QtCore" in sys.modules
    ):
        return

    import multiprocessing
    import os

    if (
        multiprocessing.process.ORIGINAL_DIR is not None
        or os.path.basename(sys.executable).lower() != "reader.exe"
    ):
        return
    multiprocessing.freeze_support()

    from pathlib import Path

    from _pyi_rth_utils import prepend_path_to_environment_variable

    from apps import _prime_worker

    # Match the environment received by a subsequent tab's worker, before
    # running the PyInstaller Qt hook and importing PySide6 in the GUI. Neither
    # this change nor a worker failure may affect the real Qt initialisation.
    keys = ("PATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH")
    original = {name: os.environ.get(name) for name in keys}
    qt = os.path.join(sys._MEIPASS, "PySide6")
    try:
        os.environ["QT_PLUGIN_PATH"] = os.path.join(qt, "plugins")
        os.environ["QML2_IMPORT_PATH"] = os.path.join(qt, "qml")
        prepend_path_to_environment_variable(sys._MEIPASS, "PATH")
        os.environ["PATH"] = os.fspath(Path(qt).resolve()) + os.pathsep + os.environ["PATH"]
        _prime_worker()
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


_prime_reader()
del _prime_reader
