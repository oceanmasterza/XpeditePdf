"""Static drawing round trip through Astra, inspected with PDFium at two scales."""

import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

import pypdfium2 as pdfium
from PIL import ImageChops, ImageStat
from pypdf import PdfReader

from core.creation import create
from core.engine import Session
from core.export import execute


def drawing():
    yield '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="640" viewBox="0 0 960 640">'
    yield '<defs><linearGradient id="band"><stop offset="0" stop-color="red"/><stop offset="1" stop-color="blue"/></linearGradient><clipPath id="crop"><rect width="890" height="18"/></clipPath></defs>'
    yield '<rect width="960" height="25" fill="url(#band)" clip-path="url(#crop)"/>'
    for row in range(20):
        for column in range(10):
            index = row * 10 + column
            yield f'<g transform="translate({column * 94 + 10} {row * 30 + 25})">'
            yield f'<text font-size="12" font-family="Arial" x="0" y="15">R{index:03}</text>'
            for i in range(12):
                height = 2 + (index + i * 7) % 15
                yield f'<rect x="{36 + i * 4}" y="{19 - height}" width="3" height="{height}" fill="#137378"/>'
            yield "</g>"
    yield "</svg>"


def render(path, scale, original):
    with closing(pdfium.PdfDocument(path)) as doc, closing(doc[0]) as page:
        assert len(doc) == 1 and page.get_size() == (720, 480)
        with closing(page.get_textpage()) as text:
            words = text.get_text_range().split()
            assert words == ([f"R{i:03}" for i in range(200)] if original else [])
        with closing(page.render(scale=scale)) as bitmap:
            return bitmap.to_pil().convert("RGB").copy()


def main():
    if not __debug__:
        raise SystemExit("Enable assertions.")
    with TemporaryDirectory(prefix="astra-svg-") as tmp:
        source = Path(tmp) / "chart.svg"
        source.write_text("".join(drawing()), encoding="utf8")
        first = source.with_suffix(".pdf")
        out = source.with_name("copy.svg")
        final = out.with_suffix(".pdf")
        cancel = Event()

        def progress(*_):
            pass

        start = perf_counter()
        create(first, cancel, progress, svg=source)
        created = perf_counter()
        with closing(Session(first)) as session:
            execute("export", session, cancel, progress, fmt="svg", first=0, last=1, path=str(out))
        exported = perf_counter()
        create(final, cancel, progress, svg=out)
        end = perf_counter()
        print(
            "seconds", *[round(v, 3) for v in (created - start, exported - created, end - exported)]
        )
        print("bytes", *[p.stat().st_size for p in (source, first, out, final)])
        with PdfReader(first, strict=True) as reader:
            assert len(reader.pages) == 1 and not reader.pages[0].images
        root = ET.parse(out).getroot()
        paths = len(root.findall(".//{*}path"))
        images = len(root.findall(".//{*}image"))
        print("paths", paths, "images", images)
        assert paths >= 2400
        for scale in (1, 4):
            a = render(first, scale, True)
            b = render(final, scale, False)
            diff = ImageChops.difference(a, b)
            mean = ImageStat.Stat(diff).mean
            print("scale", scale, "mean RGB difference", *[round(value, 4) for value in mean])
            assert max(mean) < 3
            for image in (a, b):
                assert image.getpixel((700 * scale, 5 * scale)) == (255, 255, 255)
                assert image.getpixel((10 * scale, 5 * scale))[0] > 220
                assert image.getpixel((650 * scale, 5 * scale))[2] > 210


if __name__ == "__main__":
    main()
