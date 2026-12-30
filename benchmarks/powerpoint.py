"""Measure slide editability, text extraction and rendered RGB error without Office."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import ImageChops, ImageStat

from tests.test_powerpoint import receive, send


def render(doc, i):
    with (
        closing(doc[i]) as page,
        closing(page.render(scale=2)) as bitmap,
        closing(page.get_textpage()) as text,
    ):
        return bitmap.to_pil().convert("RGB"), text.get_text_range()


def fixture(source):
    with pdf.open() as doc:
        for i in range(24):
            p = doc.new_page(width=360, height=360)
            p.insert_text((24, 48), f"Report {i + 1}", fontsize=24, fontname="hebo")
            if i % 6 == 5:
                p.draw_circle((180, 180), 80, fill=(0.6, 0.2, 0))
            else:
                for j in range(12):
                    p.draw_rect(
                        (24 + j * 25, 240 - (j * 19 + i) % 125, 40 + j * 25, 260),
                        color=None,
                        fill=(0.1, 0.4, 0.6),
                    )
            p.set_rotation(i % 4 * 90)
        doc.save(source)


def measure(root):
    source, deck, output = (root / name for name in ("source.pdf", "slides.pptx", "roundtrip.pdf"))
    fixture(source)
    start = perf_counter()
    result = send(source, deck, last=24)
    middle = perf_counter()
    receive(deck, output)
    end = perf_counter()
    print("export, import seconds", round(middle - start, 3), round(end - middle, 3))
    print("bytes", source.stat().st_size, deck.stat().st_size, output.stat().st_size)
    assert result == dict(pages=24, pictures=[6, 12, 18, 24])
    errors = []
    with (
        ZipFile(deck) as z,
        closing(pdfium.PdfDocument(source)) as before,
        closing(pdfium.PdfDocument(output)) as after,
    ):
        assert len(before) == len(after) == 24
        for i in range(24):
            root = ET.fromstring(z.read(f"ppt/slides/slide{i + 1}.xml"))
            picture = i + 1 in result["pictures"]
            assert len(root.findall(".//{*}sp")) == (0 if picture else 13)
            assert len(root.findall(".//{*}pic")) == int(picture)
            a, label = render(before, i)
            b, saved = render(after, i)
            assert saved == ("" if picture else label), (i, label, saved)
            assert a.size == b.size
            errors.append(max(ImageStat.Stat(ImageChops.difference(a, b)).mean))
    print(
        "144 dpi max-channel mean absolute error, average and worst", sum(errors) / 24, max(errors)
    )


if __name__ == "__main__":
    with TemporaryDirectory(dir="build") as tmp:
        measure(Path(tmp).resolve())
