"""Measure full-budget comment filtering with Qt offscreen and synthetic text."""

import argparse
import json
import os
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter_ns


def run(*, with_authors=False):
    import psutil
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication, QWidget

    from apps.comment_list import CommentList
    from apps.document_comments import verified
    from core.worker import MAX_MARK_CHARS, MAX_MARK_ROWS

    app = QApplication(["Reader"])
    assert app.platformName() == "offscreen"
    app.setStyle("Fusion")
    if "Segoe UI" not in QFontDatabase.families():
        for name in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
            font = Path(os.environ["SystemRoot"]) / "Fonts" / name
            assert QFontDatabase.addApplicationFont(str(font)) >= 0
    owner = QWidget()
    owner.dark = False
    process = psutil.Process()
    initial = process.memory_info().private
    authors = [f"Team {n:05}" if with_authors else "" for n in range(MAX_MARK_ROWS)]
    rows = [
        [2 * n, "Text", f"Straße {n:05}   Λίστα   設計".ljust(40 - len(authors[n]), ".")]
        for n in range(MAX_MARK_ROWS)
    ]
    assert sum(len(row[2]) for row in rows) + sum(map(len, authors)) == MAX_MARK_CHARS
    started = perf_counter_ns()
    rows, authors = verified(dict(rows=rows, authors=authors), 100_000)
    dialog = CommentList(owner, rows, None, authors=authors)
    dialog.open()
    app.processEvents()
    opening = (perf_counter_ns() - started) / 1e6
    samples = []
    prefix = "TEAM" if with_authors else "STRASSE"
    field = dialog.author if with_authors else dialog.search
    for trial in range(6):
        for text, count in [
            (prefix, 50_000),
            (prefix + " 49", 1000),
            ("49999", 1),
            ("?", 0),
            ("", 50_000),
        ]:
            started = perf_counter_ns()
            field.setText(text)
            app.processEvents()
            elapsed = (perf_counter_ns() - started) / 1e6
            assert dialog.model.rowCount() == count
            if count == 1:
                assert dialog.selected() == 49_999
            if trial:
                samples.append(elapsed)
    delta = (process.memory_info().private - initial) / 2**20
    dialog.reject()
    owner.close()
    return dict(
        rows=len(rows),
        with_authors=with_authors,
        opening_ms=opening,
        filter_ms=samples,
        median_ms=median(samples),
        p95_ms=sorted(samples)[ceil(len(samples) * 0.95) - 1],
        private_delta_mib=delta,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions.")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authors", action="store_true")
    print(json.dumps(run(with_authors=parser.parse_args().authors), indent=2))
