"""Exercise only synthetic inputs with a private, headless LibreOffice profile."""

import argparse
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pypdfium2 as pdfium
from PIL import ImageChops, ImageStat

from benchmarks.powerpoint import measure, render
from tests.test_powerpoint import receive


def convert(program, root, source, fmt):
    output = root / "converted"
    output.mkdir(exist_ok=True)
    start = perf_counter()
    job = subprocess.run(
        [
            program,
            "-env:UserInstallation=" + (root / "office").as_uri(),
            "--headless",
            "--norestore",
            "--nologo",
            "--nodefault",
            "--nofirststartwizard",
            "--convert-to",
            fmt,
            "--outdir",
            output,
            source,
        ],
        creationflags=subprocess.CREATE_NO_WINDOW,
        capture_output=True,
        timeout=90,
        check=True,
    )
    result = output / (source.stem + "." + fmt.split(":")[0])
    print(fmt, round(perf_counter() - start, 3), job.stdout, job.stderr)
    if not result.is_file():
        raise RuntimeError("No conversion output")
    return result


def compare(original, output):
    errors = []
    shifts = []
    with (
        closing(pdfium.PdfDocument(original)) as before,
        closing(pdfium.PdfDocument(output)) as after,
    ):
        assert len(before) == len(after) == 24
        for i in range(24):
            a, label = render(before, i)
            b, saved = render(after, i)
            if a.size != b.size:
                assert max(abs(u - v) for u, v in zip(a.size, b.size, strict=True)) <= 1
                b = b.resize(a.size)
            assert saved.strip() == ("" if i % 6 == 5 else label), (i + 1, label, saved)
            if i % 6 != 5:
                # Only heading ink is dark in all three channels.
                boxes = [
                    image.convert("L").point(lambda v: 255 if v < 55 else 0).getbbox()
                    for image in (a, b)
                ]
                assert all(boxes)
                shifts.append(max(abs(u - v) for u, v in zip(*boxes, strict=True)))
            errors.append(max(ImageStat.Stat(ImageChops.difference(a, b)).mean))
    print("mean / worst", sum(errors) / len(errors), max(errors))
    print("maximum ink edge displacement in points", max(shifts) / 2)
    assert max(errors) < 1.5 and max(shifts) <= 4


def check(program, root):
    measure(root)
    src = root / "slides.pptx"
    independent = convert(program, root, src, "pdf:impress_pdf_Export")
    compare(root / "source.pdf", independent)
    resaved = convert(program, root, src, "pptx:Impress MS PowerPoint 2007 XML")
    with ZipFile(resaved) as z:
        for i in range(24):
            slide = ET.fromstring(z.read(f"ppt/slides/slide{i + 1}.xml"))
            assert len(slide.findall(".//{*}sp")) == (0 if i % 6 == 5 else 13)
            assert len(slide.findall(".//{*}pic")) == int(i % 6 == 5)
            assert [e.text for e in slide.findall(".//{*}t") if e.text] == (
                [] if i % 6 == 5 else [f"Report {i + 1}"]
            )
    out = root / "reimport.pdf"
    receive(resaved, out)
    compare(root / "source.pdf", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("program", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(dir="build") as temp:
        check(args.program.resolve(strict=True), Path(temp).resolve())
