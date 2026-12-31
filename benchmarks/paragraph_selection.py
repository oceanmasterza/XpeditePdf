"""Measure whole-line selection on a dense generated page without launching Qt."""

from io import BytesIO
from statistics import median
from threading import Event
from time import perf_counter

import pymupdf as pdf
from reportlab.pdfgen.canvas import Canvas

from core import typography
from core.reflow import rows


def fixture():
    output = BytesIO()
    canvas = Canvas(output, pagesize=(612, 792), invariant=True)
    canvas.setFont("Courier", 10)
    lines = [
        f"Log {i:02d} inspect the west pier before high tide and record the readings."
        for i in range(50)
    ]
    for i, line in enumerate(lines):
        canvas.drawString(48, 750 - i * 14, line)
    canvas.showPage()
    canvas.save()
    return output.getvalue(), lines


def measure(page, lines, count, samples=11):
    groups = rows([word[:4] for word in page.get_text("words")])[15 : 15 + count]
    expected = lines[15 : 15 + count]
    times = []
    cancel = Event()
    for _ in range(samples + 1):
        start = perf_counter()
        selected = typography.select_lines(page, groups, cancel)
        times.append(1000 * (perf_counter() - start))
        if [line.text for line in selected] != expected:
            raise ValueError("Unexpected selection")
        for i, line in enumerate(selected, 15):
            offset = sum(map(len, lines[:i]))
            if (line.first, line.last) != (offset, offset + len(lines[i])):
                raise ValueError("Unexpected glyph range")
    return times[1:]


if __name__ == "__main__":
    data, lines = fixture()
    with pdf.open(stream=data) as doc:
        page = doc[0]
        for count in (1, 3, 20):
            values = measure(page, lines, count)
            print(count, "rows, median ms", round(median(values), 2), "samples", values)
