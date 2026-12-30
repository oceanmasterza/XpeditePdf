"""Two-page mixed scan for owner, packaging and conversion checks."""

import json
from contextlib import closing
from io import BytesIO
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

import pypdfium2 as pdfium
from PIL import Image, TiffImagePlugin

from core.creation import create
from tools.examples import build


def reference(report):
    with pdfium.PdfDocument(report) as source:
        with closing(source[0]) as page:
            color = page.render(scale=2).to_pil().convert("RGB")
        with closing(source[2]) as page:
            invoice = page.render(scale=3).to_pil().convert("1", dither=Image.Dither.NONE)
    return color, invoice


def generate(report):
    """Turn the first page sideways on disk. The tag restores its reading orientation."""
    path = report.with_name("Library scans.tif")
    color, invoice = reference(report)
    with path.open("x+b") as fp:
        writer = TiffImagePlugin.AppendingTiffWriter(fp)
        try:
            color.transpose(Image.Transpose.ROTATE_90).save(
                writer, format="TIFF", compression="tiff_deflate", dpi=(144, 144), tiffinfo={274: 6}
            )
            writer.newFrame()
            invoice.save(writer, format="TIFF", compression="group4", dpi=(216, 216))
            writer.newFrame()
        finally:
            BytesIO.close(writer)
    with Image.open(path) as tif:
        assert tif.n_frames == 2
        for i, expected in enumerate((color, invoice)):
            tif.seek(i)
            assert tif.size == expected.size and tif.mode == expected.mode
            assert tif.tobytes() == expected.tobytes()
    return path


def verify(report, output):
    with pdfium.PdfDocument(output) as doc:
        assert len(doc) == 2
        for i, expected in enumerate(reference(report)):
            with closing(doc[i]) as page:
                assert page.get_size() == (612, 792)
                got = page.render(scale=2 + i).to_pil().convert("RGB")
                assert got.size == expected.size
                assert got.tobytes() == expected.convert("RGB").tobytes()


def main():
    root = Path("build")
    root.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=root) as td:
        report = build(Path(td))
        scan = generate(report)
        original = scan.read_bytes()
        times = []
        for i in range(6):
            output = Path(td) / f"scans-{i}.pdf"
            start = perf_counter()
            result = create(output, Event(), lambda *_: None, images=[scan])
            times.append(round(1000 * (perf_counter() - start), 3))
            assert result["count"] == 2
            assert scan.read_bytes() == original
            verify(report, output)
        print(
            json.dumps(
                dict(
                    tiff=len(original),
                    pdf=output.stat().st_size,
                    warmup_ms=times[0],
                    samples_ms=times[1:],
                    median_ms=median(times[1:]),
                    verified=6,
                )
            )
        )


if __name__ == "__main__":
    main()
