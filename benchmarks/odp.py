"""Compare static OpenDocument slides with local headless LibreOffice Impress."""

import argparse
from contextlib import closing
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pypdfium2 as pdfium
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Pt

from benchmarks.impress import compare, convert
from benchmarks.powerpoint import fixture, render
from tests.test_odp import DRAW, TEXT, group_items, receive, rewrite, send


def inspect(path):
    with ZipFile(path) as archive:
        doc = ET.fromstring(archive.read("content.xml"))
        slides = doc.findall(".//" + DRAW + "page")
        assert len(slides) == 24
        for i, slide in enumerate(slides, 1):
            picture = i % 6 == 0
            assert len(slide.findall(DRAW + "rect")) == (0 if picture else 12)
            frames = slide.findall(DRAW + "frame")
            assert len(frames) == 1
            if picture:
                assert frames[0].find(DRAW + "image") is not None
            else:
                para = frames[0].find(DRAW + "text-box/" + TEXT + "p")
                assert para is not None
                for space in para.iter(TEXT + "s"):
                    space.text = " " * int(space.get(TEXT + "c", "1"))
                assert "".join(para.itertext()) == f"Report {i}"


def title_slide(program, root):
    """Import an Impress-authored package with standard title master prompts."""
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[0])
    slide.shapes.title.text = "Annual Review"
    slide.placeholders[1].text = "December 2026"
    source = root / "title.pptx"
    deck.save(source)
    odp = convert(program, root, source, "odp:impress8")
    reference = convert(program, root, odp, "pdf:impress_pdf_Export")
    receive(odp, root / "title.pdf")
    boxes = []
    for path in (reference, root / "title.pdf"):
        with closing(pdfium.PdfDocument(path)) as doc:
            assert len(doc) == 1
            rgb, text = render(doc, 0)
            assert text.split() == ["Annual", "Review", "December", "2026"]
            ink = rgb.convert("L").point(lambda v: 255 if v < 190 else 0)
            for top, bottom in ((0, 540), (540, 1080)):
                box = ink.crop((0, top, 1440, bottom)).getbbox()
                assert box
                boxes.append(box)
    for a, b in zip(boxes[:2], boxes[2:], strict=True):
        shift = max(abs(u - v) for u, v in zip(a, b, strict=True)) / 2
        print("title layout edge displacement in points", shift)
        assert shift <= 2


def fixed_box(program, root):
    """Let Impress encode the grouped text box as its own custom geometry."""
    deck = Presentation()
    group = deck.slides.add_slide(deck.slide_layouts[6]).shapes.add_group_shape()
    box = group.shapes.add_textbox(Pt(40), Pt(50), Pt(240), Pt(120))
    box.fill.solid()
    box.fill.fore_color.rgb = RGBColor(13, 155, 55)
    box.text = "Sample text"
    box.text_frame.auto_size = MSO_AUTO_SIZE.NONE
    box.text_frame.word_wrap = True
    font = box.text_frame.paragraphs[0].runs[0].font
    font.name, font.size = "Arial", Pt(20)
    source = root / "box.pptx"
    deck.save(source)
    odp = convert(program, root, source, "odp:impress8")
    with ZipFile(odp) as archive:
        xml = ET.fromstring(archive.read("content.xml"))
        assert xml.find(".//" + DRAW + "g/" + DRAW + "custom-shape") is not None
    reference = convert(program, root, odp, "pdf:impress_pdf_Export")
    result = root / "box.pdf"
    receive(odp, result)
    edges = []
    for path in (reference, result):
        with closing(pdfium.PdfDocument(path)) as doc:
            assert len(doc) == 1
            image, text = render(doc, 0)
            assert text.split() == ["Sample", "text"]
            assert image.getpixel((500, 220)) == (13, 155, 55)
            gray = image.convert("L")
            for limit in (190, 55):
                bounds = gray.point(lambda x, limit=limit: 255 if x < limit else 0).getbbox()
                assert bounds
                edges.append(bounds)
    print("grouped box and lettering bounds at 144 dpi", edges)
    assert edges[:2] == edges[2:]


def check(program, root):
    source, deck, result = (root / name for name in ("source.pdf", "slides.odp", "direct.pdf"))
    fixture(source)
    before = source.read_bytes()
    start = perf_counter()
    report = send(source, deck, last=24)
    assert report == dict(pages=24, pictures=[6, 12, 18, 24])
    middle = perf_counter()
    receive(deck, result)
    print("export, import seconds", round(middle - start, 3), round(perf_counter() - middle, 3))
    print("bytes", source.stat().st_size, deck.stat().st_size, result.stat().st_size)
    inspect(deck)
    compare(source, result)
    independent = convert(program, root, deck, "pdf:impress_pdf_Export")
    compare(source, independent)
    saved = convert(program, root, deck, "odp:impress8")
    inspect(saved)
    receive(saved, root / "reimport.pdf")
    compare(source, root / "reimport.pdf")
    assert source.read_bytes() == before
    title_slide(program, root)
    fixed_box(program, root)
    grouped = root / "grouped.odp"
    copyfile(deck, grouped)
    rewrite(grouped, group_items)
    compare(source, convert(program, root, grouped, "pdf:impress_pdf_Export"))
    saved = convert(program, root, grouped, "odp:impress8")
    with ZipFile(saved) as archive:
        pages = ET.fromstring(archive.read("content.xml"))
        assert len(pages.findall(".//" + DRAW + "g")) == 40
    receive(saved, root / "grouped.pdf")
    compare(source, root / "grouped.pdf")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("program", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(dir="build") as temp:
        check(args.program.resolve(strict=True), Path(temp).resolve())
