"""Measure literal CSV creation and independently confirm a synthetic inventory."""

import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

from benchmarks.batch_documents import read_pdf
from core.creation import create


def main():
    if not __debug__ or os.name != "nt":
        raise SystemExit("Use Windows with assertions enabled.")
    header = ["Sample", "Hour", "Height (m)", "Water (C)"]
    rows = [
        [
            f"{100 * day + row:05}",
            f"{row:02}:00",
            f"{((row + day) % 6) / 2:.2f}",
            f"{14 + row % 7:.1f}",
        ]
        for day in range(100)
        for row in range(24)
    ]
    with TemporaryDirectory(prefix="astra-inventory-") as folder:
        source = Path(folder) / "Inventory.csv"
        target = source.with_suffix(".pdf")
        with source.open("x", encoding="utf-8-sig", newline="") as output:
            csv.writer(output, quoting=csv.QUOTE_ALL).writerows([header, *rows])
        original = source.read_bytes()
        updates = []
        start = perf_counter()
        result = create(
            target, Event(), lambda n, total: updates.append((n, total)), table_csv=source
        )
        elapsed = perf_counter() - start
        count = result["count"]
        assert updates == [(i, count * 2) for i in range(count * 2 + 1)]
        pages = read_pdf(target)
        assert len(pages) == count
        prefix = " ".join(header) + " "
        values = []
        for page in pages:
            assert page.startswith(prefix)
            cells = page[len(prefix) :].split()
            assert len(cells) % len(header) == 0
            values.extend(cells)
        assert values == [cell for row in rows for cell in row]
        assert source.read_bytes() == original and not list(target.parent.glob(".pdf-work-*"))
        print(
            f"Verified {len(rows)} rows, {len(values)} values, {count} repeated headers, {target.stat().st_size} bytes, creation {elapsed:.3f} s."
        )


if __name__ == "__main__":
    main()
