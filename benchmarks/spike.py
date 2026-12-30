"""Warm filesystem engine trial, not window launch. No output or input from private files."""

import statistics
import tempfile
from pathlib import Path
from time import perf_counter_ns

import pymupdf as mu
import pypdfium2 as pdfium
from reportlab.pdfgen.canvas import Canvas


def measure(engine, source):
    with engine(str(source)) as doc:
        for index in (0, len(doc) - 1):
            page = doc[index]
            if engine is mu.open:
                pix = page.get_pixmap(matrix=mu.Matrix(1.5, 1.5))
                assert page.get_text() and pix.width > 0
            else:
                pix = page.render(scale=1.5)
                assert page.get_textpage().count_chars() and pix.width > 0
                pix.close()
                page.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "trial.pdf"
        for count in (1, 100, 1000):
            pdf = Canvas(str(source), invariant=True)
            for index in range(count):
                pdf.drawString(72, 720, f"Work order {index}")
                pdf.rect(72, 440, 408, 200)
                pdf.showPage()
            pdf.save()
            for engine in (mu.open, pdfium.PdfDocument):
                times = []
                for _ in range(21):
                    t = perf_counter_ns()
                    measure(engine, source)
                    times.append((perf_counter_ns() - t) / 1e6)
                print(
                    count,
                    engine.__module__,
                    source.stat().st_size,
                    "median, p95 ms",
                    round(statistics.median(times[1:]), 2),
                    round(sorted(times[1:])[18], 2),
                )
