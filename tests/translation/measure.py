"""Report child working set and CPU translation latency for synthetic phrases.

Run via python -m tests.translation.measure. An optional positional argument
writes one new bilingual HTML example for visual inspection.
"""

import math
import statistics
import sys
import time

import psutil

from core.translation import TranslationSession, export_html, translate_pages

SAMPLE = (
    "The original document is safe.\n"
    "The library is open today.\n"
    "Please check page 82 before printing.\n"
    "The invoice number is AZ-1203. The total is 1,275.60 dollars.\n"
    "We received 12.75 kg of flour on 2026-07-14."
)


def measure():
    first = []
    reused = []
    peak = 0
    for _ in range(5):
        start = time.perf_counter()
        with TranslationSession() as session:
            for i in range(5):
                result = session.translate(SAMPLE)
                elapsed = 1000 * (time.perf_counter() - start)
                if "biblioteca" not in result.text.casefold() or "12.75 kg" not in result.text:
                    raise ValueError("Unexpected translation")
                (reused if i else first).append(elapsed)
                start = time.perf_counter()
            process = psutil.Process(session._proc.pid)
            peak = max(peak, process.memory_info().peak_wset)
    for label, times in (("first", first), ("warm", reused)):
        p95 = sorted(times)[math.ceil(len(times) * 0.95) - 1]
        print(f"{label} n={len(times)} median={statistics.median(times):.1f} ms p95={p95:.1f} ms")
    print(f"Worker peak working set {peak / (1024**2):.1f} MiB")


if __name__ == "__main__":
    measure()
    if len(sys.argv) == 2:
        pages = [
            (1, SAMPLE),
            (2, "The red car is in the garage.\nLa Paz 日本語 57"),
            (3, ""),
        ]
        export_html(sys.argv[1], translate_pages(pages))
