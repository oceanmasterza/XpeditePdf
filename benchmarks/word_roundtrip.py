"""Time the 100-page synthetic tide inventory and check every table value."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

from benchmarks.batch_documents import read_pdf
from benchmarks.compact import _manual
from core.creation import create


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path)
    args = parser.parse_args()
    if not __debug__ or os.name != "nt":
        parser.error("Use Windows with assertions enabled.")
    command = (
        [str((args.bundle / "Batch.exe").resolve(strict=True))]
        if args.bundle
        else [sys.executable, "-B", "-m", "tools.batch"]
    )
    with TemporaryDirectory(prefix="tide-transcript-") as folder:
        root = Path(folder)
        source = _manual(root)
        original = source.read_bytes()
        expected = read_pdf(source)
        assert len(expected) == 100
        for i, page in enumerate(expected):
            assert page.startswith(f"Tide station {i + 1:03}")
            for row in range(24):
                assert (
                    f"{100 * i + row:05} {row:02}:00 {((row + i) % 6) / 2:.2f} {14 + row % 7:.1f}"
                    in page
                )
        start = perf_counter()
        result = subprocess.run(
            [*command, "words", source, "--output", root],
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=150,
        )
        elapsed = perf_counter() - start
        assert not result.returncode and not result.stderr, result.stdout[-300:]
        positions = root / "000001-words.json"
        raw = positions.read_bytes()
        data = json.loads(raw)
        assert len(data["pages"]) == 100
        for i, page in enumerate(data["pages"]):
            assert page["page"] == i + 1
            assert " ".join(w["text"] for w in page["words"]) == expected[i]
        print(
            f"Export {elapsed:.3f} s, {len(raw)} bytes, {sum(len(p['words']) for p in data['pages'])} words.",
            flush=True,
        )
        target = root / "Inventory.pdf"
        start = perf_counter()
        create(target, Event(), lambda *_: None, word_json=positions)
        elapsed = perf_counter() - start
        actual = read_pdf(target)
        assert actual == expected
        assert positions.read_bytes() == raw and source.read_bytes() == original
        assert not list(root.glob(".pdf-work-*"))
        print(
            f"Source import {elapsed:.3f} s, {target.stat().st_size} bytes. PDFium matched 100 pages and 2400 rows after whitespace normalization."
        )


if __name__ == "__main__":
    main()
