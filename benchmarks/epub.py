"""Check only locally generated EPUB examples with EPUBCheck and MuPDF reflow."""

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pymupdf as pdf

from tests.test_epub import receive, send
from tests.test_odt import sample
from tests.test_word_grid import _sheet


def check(jar, root):
    original = root / "original.pdf"
    sample(original)
    with pdf.open(original) as doc, pdf.open(stream=_sheet(), filetype="pdf") as grid:
        doc.insert_pdf(grid)
        doc.save(root / "source.pdf")
    source = root / "source.pdf"
    deck = root / "book.epub"
    before = source.read_bytes()
    start = perf_counter()
    report = send(source, deck, last=3)
    print("export", round(perf_counter() - start, 3), deck.stat().st_size, "bytes")
    assert report == dict(pages=3) and source.read_bytes() == before
    job = subprocess.run(
        ["java", "-jar", jar, deck],
        creationflags=subprocess.CREATE_NO_WINDOW,
        capture_output=True,
        timeout=60,
    )
    print((job.stdout + job.stderr).decode(errors="replace"))
    job.check_returncode()
    assert b"0 warnings" in job.stdout + job.stderr
    words = "Field Notes North & South Ledger Second page Outside".split()
    words.extend(f"R{r}C{c}" for r in range(3) for c in range(3))
    heights = []
    destinations = []
    for size in (11, 21):
        with pdf.open(deck, width=320, height=245, fontsize=size) as doc:
            labels = doc.get_toc()
            destinations.append(labels[1][2])
            print(size, "pt", len(doc), "pages", labels)
            assert doc.chapter_count == 3
            assert [row[2] for row in labels] == [
                doc.page_number_from_location((i, 0)) + 1 for i in range(3)
            ]
            actual = " ".join(page.get_text() for page in doc).split()
            assert actual == words, actual
            hits = [box.height for page in doc for box in page.search_for("Ledger")]
            assert len(hits) == 1
            heights.extend(hits)
            pixels = [page.get_pixmap().samples.count(bytes((55, 155, 25))) for page in doc]
            print("picture pixels", pixels, "word height", hits[0])
            assert sum(pixels[: labels[1][2] - 1]) > 100 and not sum(pixels[labels[1][2] - 1 :])
    assert destinations[1] > destinations[0]
    assert heights[1] > heights[0] * 1.5
    start = perf_counter()
    result = receive(deck, root / "roundtrip.pdf")
    print("import", round(perf_counter() - start, 3), result["count"], "pages")
    with pdf.open(root / "roundtrip.pdf") as doc:
        assert " ".join(page.get_text() for page in doc).split() == words
        assert [row[2] for row in doc.get_toc()] == [1, 2, 3]
        assert [len(page.get_image_info()) for page in doc] == [1, 0, 0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("jar", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(dir="build") as temp:
        check(args.jar.resolve(strict=True), Path(temp).resolve())
