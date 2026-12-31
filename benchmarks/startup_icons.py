"""Measure icon preparation, including the package cache read but excluding Qt startup."""

import json
import os
import shutil
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from PySide6.QtGui import QPixmapCache
from PySide6.QtWidgets import QApplication

from apps import theme
from tools.startup_icons import build


def visible_requests(app):
    # Observe actual default glyphs, including buttons revealed by a document.
    original = theme.icon
    empty = {}
    loaded = {}
    current = empty

    def record(name, color="#33465a", size=20):
        current[name, color, size] = None
        return original(name, color, size)

    from apps import window, workspace

    theme.icon = window.icon = workspace.icon = record
    shell = workspace.Workspace()
    try:
        shell.show()
        app.processEvents()
        doc = shell.current()
        current = loaded
        doc.path = Path("Synthetic.pdf")
        doc.state = dict(count=3, dirty=False, reason="", can_copy=True, can_print=True)
        doc.mode()
        app.processEvents()
        if doc.bridge.worker or not empty or not loaded:
            raise RuntimeError("Expected a simulated document without a worker")
        reader = list(empty | loaded)
        doc.editor = True
        doc.mode()
        app.processEvents()
        return list(empty), reader, list(empty | loaded)
    finally:
        shell.hide()
        shell.deleteLater()
        theme.icon = window.icon = workspace.icon = original


def sample(folder, requests):
    theme.ICONS = folder
    theme._startup_icons.cache_clear()
    QPixmapCache.clear()
    start = perf_counter_ns()
    icons = [theme.icon(*request) for request in requests]
    elapsed = (perf_counter_ns() - start) / 1e6
    if any(icon.isNull() for icon in icons):
        raise ValueError("Missing icon")
    return elapsed


def main():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication([])
    original = theme.ICONS
    try:
        with tempfile.TemporaryDirectory() as tmp:
            packed = Path(tmp) / "icons"
            shutil.copytree(original, packed)
            build(packed)
            theme.ICONS = packed
            theme._startup_icons.cache_clear()
            entries = theme._startup_icons()
            for requests in visible_requests(app):
                missing = [
                    args for args in requests if f"{args[2]}/{args[1]}/{args[0]}" not in entries
                ]
                if missing:
                    raise ValueError(f"Missing startup keys: {missing}")
                values = {"vector": [], "packed": []}
                for i in range(22):
                    pair = [("vector", original), ("packed", packed)]
                    for name, path in pair if i % 2 else reversed(pair):
                        ms = sample(path, requests)
                        if i >= 2:
                            values[name].append(ms)
                print(
                    json.dumps(
                        dict(
                            count=len(requests),
                            times_ms=values,
                            median_ms={k: median(v) for k, v in values.items()},
                        )
                    )
                )
    finally:
        theme.ICONS = original
        theme._startup_icons.cache_clear()


if __name__ == "__main__":
    main()
