"""Exercise two overlapping margin operations and independent readback after save."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

import pymupdf as pdf

from benchmarks.batch_documents import read_pdf
from core.engine import Session


def main():
    if not __debug__:
        raise SystemExit("Enable assertions.")
    with TemporaryDirectory(prefix="astra-margins-") as folder:
        source = Path(folder) / "Reference.pdf"
        target = source.with_name("Review.pdf")
        count = 240
        with pdf.open() as doc:
            for i in range(count):
                page = doc.new_page()
                page.insert_text((180, 260), f"Record {i + 1}")
                page.set_rotation(90 * (i % 4))
            doc.save(source)
        before = source.read_bytes()
        with closing(Session(source)) as session:
            start = perf_counter()
            session.edit(
                "number_pages",
                0,
                Event(),
                lambda *_: None,
                first=1,
                last=count - 1,
                position="top-left",
                template="North pier",
            )
            header = perf_counter()
            session.edit(
                "number_pages",
                0,
                Event(),
                lambda *_: None,
                first=1,
                last=count - 1,
                position="bottom-right",
                template="Sheet {page} of {pages}",
            )
            footer = perf_counter()
            session.save(target, Event())
            saved = perf_counter()
        pages = read_pdf(target)
        assert len(pages) == count and before == source.read_bytes()
        for i, text in enumerate(pages, 1):
            words = " ".join(text.split())
            assert f"Record {i}" in words
            selected = 1 < i < count
            assert ("North pier" in words) == selected
            assert (f"Sheet {i} of {count}" in words) == selected
            if not selected:
                assert words == f"Record {i}"
        print(
            f"Verified {count} pages, {2 * (count - 2)} labels. Header {header - start:.3f} s, footer including replay {footer - header:.3f} s, save {saved - footer:.3f} s."
        )


if __name__ == "__main__":
    main()
