"""Compare a generated standalone HTML document with an isolated browser PDF."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pymupdf as pdf
import pypdfium2 as pdfium

from tests.test_html import receive, send
from tests.test_odt import sample
from tests.test_word_grid import _sheet
from tests.translation.illustrated_probe import browser


def verify(path, *, browser_output=False):
    expected = [
        "Field Notes North & South Ledger",
        "Second page",
        "Outside " + " ".join(f"R{r}C{c}" for r in range(3) for c in range(3)),
    ]
    with closing(pdfium.PdfDocument(path)) as doc, pdf.open(path) as other:
        assert len(doc) == 3, len(doc)
        for i, label in enumerate(expected):
            with (
                closing(doc[i]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render()) as bitmap,
            ):
                width, height = page.get_size()
                assert abs(width - 595) < 2 and abs(height - 842) < 2
                words = text.get_text_range().split()
                assert other[i].get_text().split() == label.split()
                if browser_output and i == 2 and words != label.split():
                    # Report the independent browser PDF's fragmented words.
                    # Preserve an exact word test for the suite's own output.
                    print("PDFium browser table word breaks differ", words)
                    assert "".join(words) == "".join(label.split())
                else:
                    assert words == label.split(), words
                green = bitmap.to_pil().convert("RGB").tobytes().count(bytes((55, 155, 25)))
                print(path.name, i + 1, width, height, len(words), green)
                assert green > 100 if i == 0 else green == 0


def check(root):
    source, site, output, printed = (
        root / name for name in ("source.pdf", "index.html", "local.pdf", "browser.pdf")
    )
    sample(root / "example.pdf")
    with pdf.open(root / "example.pdf") as doc, pdf.open(stream=_sheet(), filetype="pdf") as grid:
        doc.insert_pdf(grid)
        doc.save(source)
    original = source.read_bytes()
    start = perf_counter()
    send(source, site, last=3)
    print("export seconds, bytes", round(perf_counter() - start, 3), site.stat().st_size)
    assert source.read_bytes() == original
    before = site.read_bytes()
    start = perf_counter()
    browser(root, site, "--no-pdf-header-footer", f"--print-to-pdf={printed}")
    print("headless browser seconds", round(perf_counter() - start, 3))
    verify(printed, browser_output=True)
    start = perf_counter()
    receive(site, output)
    print("import seconds", round(perf_counter() - start, 3))
    verify(output)
    assert site.read_bytes() == before


if __name__ == "__main__":
    with TemporaryDirectory(dir="build") as temp:
        check(Path(temp).resolve())
