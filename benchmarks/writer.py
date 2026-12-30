"""Render Astra's synthetic ODT in Writer, then import Writer's ODT resave."""

import argparse
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pypdfium2 as pdfium

from benchmarks.impress import convert
from tests.test_odt import check, receive, sample, send


def measure(app, root):
    original = root / "sample.pdf"
    odt = original.with_suffix(".odt")
    sample(original)
    start = perf_counter()
    send(original, odt)
    mid = perf_counter()
    receive(odt, root / "own.pdf")
    print("export/import seconds", mid - start, perf_counter() - mid)
    check(root / "own.pdf")
    printed = convert(app, root, odt, "pdf:writer_pdf_Export")
    with closing(pdfium.PdfDocument(printed)) as doc:
        assert len(doc) == 2
        for i, lines in enumerate((["Field Notes", "North & South", "Ledger"], ["Second page"])):
            with (
                closing(doc[i]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render()) as bitmap,
            ):
                assert text.get_text_range().strip().splitlines() == lines
                colors = bitmap.to_pil().convert("RGB").getcolors(65536)
                green = sum(n for n, (r, g, b) in colors if g > 120 and r < 90 and b < 60)
                assert green > 3000 if i == 0 else green == 0
                print("page", i + 1, "picture pixels", green)
    peer = convert(app, root, odt, "odt:writer8")
    result = root / "resaved.pdf"
    receive(peer, result)
    check(result)
    print("Writer resave preserved page text, italic emphasis, heading bookmark and picture")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("program", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(dir="build") as folder:
        measure(args.program.resolve(strict=True), Path(folder).resolve())
