"""Time watermark application, reopen and removal with an independent pixel oracle."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import ImageChops

from core.engine import Session


def render(doc, i):
    with closing(doc[i]) as page, closing(page.render(scale=1)) as bitmap:
        return bitmap.to_pil().convert("RGB").copy()


def main():
    if not __debug__:
        raise SystemExit("Enable assertions.")
    with TemporaryDirectory(prefix="astra-watermark-") as folder:
        src, marked, clean = [Path(folder) / f"{n}.pdf" for n in ("base", "marked", "restored")]
        with pdf.open() as doc:
            for i in range(120):
                page = doc.new_page(width=612, height=792)
                page.insert_text((120, 300), f"Record {i + 1}", fontsize=16)
                page.draw_rect((80, 350, 430, 460), fill=(0.7, 0.85, 0.92))
                page.set_cropbox(pdf.Rect(15, 25, 590, 770))
                page.set_rotation(i % 4 * 90)
            doc.save(src)
        before = src.read_bytes()
        start = perf_counter()
        with closing(Session(src)) as session:
            session.edit(
                "number_pages",
                0,
                Event(),
                None,
                first=1,
                last=119,
                watermark="FOR REVIEW",
                opacity=25,
                angle=30,
            )
            session.save(marked, Event())
        written = perf_counter()
        with closing(Session(marked)) as session:
            session.edit("number_pages", 0, Event(), None, first=0, last=120, remove="watermark")
            session.save(clean, Event())
        removed = perf_counter()
        assert src.read_bytes() == before
        with (
            pdfium.PdfDocument(src) as a,
            pdfium.PdfDocument(marked) as b,
            pdfium.PdfDocument(clean) as c,
        ):
            assert len(a) == len(b) == len(c) == 120
            for i in range(len(a)):
                original = render(a, i)
                assert (ImageChops.difference(original, render(b, i)).getbbox() is not None) == (
                    1 <= i < 119
                )
                assert ImageChops.difference(original, render(c, i)).getbbox() is None
        print(
            f"Verified 118 marks on 120 cropped and rotated pages. Add and save {written - start:.3f} s, reopen, remove and save {removed - written:.3f} s. Bytes {len(before)}, {marked.stat().st_size}, {clean.stat().st_size}."
        )


if __name__ == "__main__":
    main()
