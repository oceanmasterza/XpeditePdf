"""Exercise Reader navigation and Editor controls through Windows UI Automation."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

from benchmarks.ocr_range import generate
from benchmarks.plans import fixture

ROOT = Path(__file__).resolve().parents[1]
TRANSLATION_PAGES = (
    ("The library has 125 books.", ("biblioteca", "libros")),
    ("The school has 247 students. Wait here.", ("escuela", "estudiantes", "espera", "aquí")),
    ("We received 12.75 kg of flour on 2026-07-14.", ("harina",)),
)
APPROVED_TRANSLATION = "La biblioteca municipal reúne 125 libros."
DIRECTION_PAGES = (
    ("Por favor, revise el archivo antes de cerrar.",),
    ("Please close the file before leaving.", "Por favor, cierre el archivo antes de salir."),
    ("The library has 125 books.",),
)
QUANTITY_LINE = "Use .25 kg of salt."
# Exercise two pixels per point, the 2400 px edge and the 3 MP area limit.
ILLUSTRATIONS = (
    ((612, 792), (1224, 1584), (1, 0, 0)),
    ((1800, 900), (2400, 1200), (0, 1, 0)),
    ((1350, 1800), (1500, 2000), (0, 0, 1)),
)
SCAN_ANGLES = (90, 180, 270, 0)
MARKDOWN = """# Harbor log

Check **north** and *south* at Café 12.

- Gate A
- Gate B

| Dock | Tide |
| --- | --- |
| West | 2.75 |

```
depth = 17
```

[Map](https://example.invalid/chart)
"""


def make_powerpoint(path):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Pt

    deck = Presentation()
    deck.slide_width = Pt(360)
    deck.slide_height = Pt(240)
    for number in (1, 2):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        text = slide.shapes.add_textbox(Pt(20), Pt(22), Pt(240), Pt(50))
        text.text = f"Field report {number}"
        rect = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Pt(20), Pt(100), Pt(100), Pt(50))
        rect.fill.solid()
        rect.fill.fore_color.rgb = RGBColor(10, 40 * number, 150)
        rect.line.fill.background()
    deck.save(path)


def make_document(path):
    if path.suffix == ".ods":
        from tests.test_ods import write

        write(path)
        return

    from tests.test_odt import sample

    if path.suffix == ".odt":
        from tests.test_odt import send
    elif path.suffix == ".epub":
        from tests.test_epub import send
    elif path.suffix == ".html":
        from tests.test_html import send
    else:
        raise ValueError("Unknown document fixture")
    original = path.with_name("Typeset.pdf")
    sample(original)
    send(original, path)


def _verify_book(created, result):
    """Check rendered PDF pages and independently inspect the re-exported sections."""
    import base64
    import io
    from contextlib import closing
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile

    import pypdfium2 as pdfium
    from PIL import Image

    expected = ("Field Notes North & South Ledger", "Second page")
    green = (55, 155, 25)
    with closing(pdfium.PdfDocument(created)) as doc:
        assert len(doc) == 2
        for i, label in enumerate(expected):
            with (
                closing(doc[i]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render()) as image,
            ):
                assert text.get_text_range().split() == label.split()
                colors = image.to_pil().convert("RGB").get_flattened_data()
                assert (green in colors) == (i == 0)

    if result.suffix == ".epub":
        from tests.test_epub import HTML, inspect_book, resolve

        with ZipFile(result) as z:
            names = inspect_book(z)
            sections = [ET.fromstring(z.read(name)).find(HTML + "body") for name in names]
            (picture,) = sections[0].iter(HTML + "img")
            raw = z.read(resolve(names[0], picture.attrib["src"]))
    else:
        from tests.test_html import parse

        sections = parse(result).xpath("//section")
        (src,) = sections[0].xpath(".//img/@src")
        prefix, payload = src.split(",", 1)
        assert prefix == "data:image/png;base64"
        raw = base64.b64decode(payload, validate=True)
    for section, label in zip(sections, expected, strict=True):
        assert " ".join(section.itertext()).split() == label.split()
    assert "".join(sections[0].find(".//{*}h1").itertext()) == "Field Notes"
    assert "".join(sections[0].find(".//{*}em").itertext()) == "North & South"
    assert sections[1].find(".//{*}img") is None
    with Image.open(io.BytesIO(raw)) as image:
        assert image.format == "PNG"
        assert image.convert("RGB").getpixel((image.width // 2, image.height // 2)) == green


def verify_document(profile, fmt):
    from contextlib import closing
    from threading import Event
    from zipfile import ZipFile

    import pypdfium2 as pdfium

    result = profile / f"Roundtrip.{fmt}"
    created = profile / "Document.pdf"
    if fmt in ("epub", "html"):
        _verify_book(created, result)
    elif fmt == "odt":
        from tests.test_odt import check

        check(created)
        with ZipFile(result) as archive:
            content = archive.read("content.xml")
            assert b"North" in content and b"Second" in content
            assert any(name.startswith("Pictures/") for name in archive.namelist())
    else:
        from tests.test_ods import ROWS, ods

        with (
            closing(pdfium.PdfDocument(created)) as doc,
            closing(doc[0]) as page,
            closing(page.get_textpage()) as text,
        ):
            assert len(doc) == 1
            assert all(value in text.get_text_range() for value in ("0012", "=1+2", "0098"))
        ods.verify(result.read_bytes(), ROWS, Event())


def make_odp(path):
    from threading import Event

    import pymupdf as pdf

    from core.slide_export import write

    with pdf.open() as doc, path.open("xb+") as out:
        for number in (1, 2):
            page = doc.new_page(width=360, height=240)
            page.insert_text((20, 45), f"Field report {number}", fontsize=18)
            color = (10 / 255, 40 * number / 255, 150 / 255)
            page.draw_rect((20, 100, 120, 150), fill=color, color=None)
        report = write(doc, out, 0, 2, Event(), lambda *_: None, odp=True)
        assert report == dict(pages=2, pictures=[])


def verify_slides(profile, fmt):
    from contextlib import closing
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile

    import pypdfium2 as pdfium

    with (
        closing(pdfium.PdfDocument(profile / "Slides.pdf")) as doc,
        ZipFile(profile / f"Roundtrip.{fmt}") as archive,
    ):
        assert len(doc) == 2
        if fmt == "odp":
            pages = ET.fromstring(archive.read("content.xml")).findall(".//{*}presentation/{*}page")
            assert len(pages) == 2
        else:
            manifest = ET.fromstring(archive.read("ppt/presentation.xml"))
            assert len(manifest.find("{*}sldIdLst")) == 2
        for i in (1, 2):
            label = f"Field report {i}"
            with (
                closing(doc[i - 1]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render()) as bitmap,
            ):
                assert page.get_size() == (360, 240)
                assert text.get_text_range() == label
                assert bitmap.to_pil().convert("RGB").getpixel((50, 120)) == (10, 40 * i, 150)
            if fmt == "odp":
                slide = pages[i - 1]
                assert len(slide.findall("{*}rect")) == 1
                assert not slide.findall(".//{*}image")
                for space in slide.findall(".//{*}s"):
                    space.text = " " * int(
                        space.get("{urn:oasis:names:tc:opendocument:xmlns:text:1.0}c", "1")
                    )
                assert "".join(slide.itertext()) == label
                continue
            slide = ET.fromstring(archive.read(f"ppt/slides/slide{i}.xml"))
            assert [e.text for e in slide.findall(".//{*}t")] == [label]
            assert len(slide.findall(".//{*}sp")) == 2
            assert not slide.findall(".//{*}pic")
            assert slide.find(".//{*}prstGeom[@prst='rect']") is not None


def verify_svg(profile):
    import xml.etree.ElementTree as ET
    from contextlib import closing as close_svg

    import pypdfium2 as pdfium

    from tests.test_svg import GRADIENT

    assert (profile / "Drawing.svg").read_bytes() == GRADIENT.encode("utf8")
    with (
        close_svg(pdfium.PdfDocument(profile / "Drawing.pdf")) as doc,
        close_svg(doc[0]) as page,
        close_svg(page.render(scale=4)) as bitmap,
    ):
        assert len(doc) == 1 and page.get_size() == (75, 60)
        image = bitmap.to_pil().convert("RGB")
        assert image.getpixel((20, 20))[0] > 220 and image.getpixel((180, 20))[2] > 130
        assert image.getpixel((205, 20)) == image.getpixel((20, 160)) == (255, 255, 255)
    root = ET.parse(profile / "Roundtrip.svg").getroot()
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.get("width") == "75.0pt" and root.get("height") == "60.0pt"
    assert root.find(".//{http://www.w3.org/2000/svg}clipPath") is not None


def verify_markdown(profile):
    """Check the rendered glyphs, PDF link action and exact UTF-8 Markdown from Editor."""
    from contextlib import closing

    import pypdfium2 as pdfium
    from pypdf import PdfReader

    from tests.test_markdown_reference import _inspect

    assert (profile / "Harbor.md").read_bytes() == MARKDOWN.encode("utf8")
    created = profile / "Harbor.pdf"
    with (
        closing(PdfReader(created, strict=True)) as reader,
        closing(pdfium.PdfDocument(created)) as doc,
    ):
        assert len(reader.pages) == len(doc) == 1
        with closing(doc[0]) as page:
            sheet = _inspect(page, reader.pages[0])
    assert " ".join(sheet.text.split()) == (
        "Harbor log Check north and south at Café 12. • Gate A • Gate B "
        "Dock Tide West 2.75 depth = 17 Map https://example.invalid/chart"
    )
    assert [uri for uri, _ in sheet.links] == ["https://example.invalid/chart"]
    expected = MARKDOWN.replace("| Dock | Tide |", "| **Dock** | **Tide** |").replace(
        "[Map](https://example.invalid/chart)", "Map <https://example.invalid/chart>"
    )
    assert (profile / "Roundtrip.md").read_bytes() == expected.encode("utf8")


def rotated_bulletin(profile, source):
    """Run real English OCR before Reader opens the saved, rotated bulletin."""
    from contextlib import closing
    from threading import Event
    from unittest.mock import patch

    from core.engine import Session
    from tests.translation.test_rotated_scan import check_saved_text, make_scan, quiet

    scan = profile / "Scan.pdf"
    make_scan(scan, SCAN_ANGLES)
    raw = scan.read_bytes()
    private = {k: str(profile) for k in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP")}
    with patch.dict(os.environ, private), closing(Session(scan)) as session:
        session.edit("ocr_range", 0, Event(), quiet, last=len(SCAN_ANGLES) - 1, language="eng")
        session.save(source, Event())
    assert scan.read_bytes() == raw and not list(profile.rglob("*.dpapi"))
    check_saved_text(source.read_bytes(), SCAN_ANGLES)
    return source


def translation_fixture(
    profile, *, stage=True, illustrated=False, rotated_scan=False, quantities=False, direction=False
):
    from reportlab.pdfgen.canvas import Canvas

    if stage:
        pack = ROOT / ".deps/translation/v1"
        if not (pack / "en-es/model.bin").is_file():
            raise FileNotFoundError(f"Stage the offline English-Spanish pack in {pack}")
        shutil.copytree(pack, profile / "PDFToRuleThemAll/translation/v1")
    source = profile / "Bulletin.pdf"
    if rotated_scan:
        return rotated_bulletin(profile, source)
    pdf = Canvas(str(source), pagesize=(612, 792), invariant=True)
    for index, (text, _) in enumerate(TRANSLATION_PAGES):
        if illustrated:
            size, _, colour = ILLUSTRATIONS[index]
            pdf.setPageSize(size)
            pdf.setFillColorRGB(*colour)
            pdf.rect(60, 90, 120 + index * 90, 125, stroke=0, fill=1)
            pdf.setFillColorRGB(0, 0, 0)
        pdf.setFont("Helvetica", 18)
        if direction:
            for row, line in enumerate(DIRECTION_PAGES[index]):
                pdf.drawString(48, 700 - 24 * row, line)
        else:
            pdf.drawString(48, 700, text)
        if quantities and index == 0:
            pdf.drawString(48, 676, QUANTITY_LINE)
        pdf.showPage()
    pdf.save()
    return source


def verify_translation(
    path, *, glossary=False, rotated_scan=False, quantities=False, direction=False
):
    import xml.etree.ElementTree as ET

    # The report body is XML-compatible. Check each pair in its own section
    # so a missing page, swapped translation or copied number cannot pass.
    html = path.read_text(encoding="utf-8").strip()
    if not html.endswith("</body></html>"):
        raise ValueError("Incomplete bilingual HTML")
    body = ET.fromstring(html[html.index("<body>") :].removesuffix("</html>"))
    sections = body.findall("section")
    if rotated_scan:
        from tests.translation.test_rotated_scan import check_scan_section

        assert len(sections) == len(SCAN_ANGLES), "Expected four OCR page sections."
        for number, section in enumerate(sections, 1):
            check_scan_section(section, number)
        return
    if len(sections) != len(TRANSLATION_PAGES):
        raise ValueError(f"Expected three bilingual sections, found {len(sections)}")
    for number, (section, (source, words)) in enumerate(
        zip(sections, TRANSLATION_PAGES, strict=True), 1
    ):
        labels = [tag.text for tag in section.findall(".//b")]
        paragraphs = section.findall(".//p")
        if direction:
            lines = DIRECTION_PAGES[number - 1]
            notes = [a.text or "" for a in section.findall(".//aside")]
            hints = [
                n for n in notes if "translation direction" in n or "both English and Spanish" in n
            ]
            expected = {
                1: ["The original may already be in Spanish. Check the translation direction."],
                2: ["This passage may contain both English and Spanish. Check each section."],
                3: [],
            }
            if (
                hints != expected[number]
                or section.findtext("h2") != f"Page {number}"
                or labels
                != ["Original (requested English)" if number < 3 else "English", "Spanish"]
                or [p.get("lang") for p in paragraphs]
                != ["" if number < 3 else "en", "es"] * len(lines)
                or tuple(p.text for p in paragraphs[::2]) != lines
                or not all(p.text for p in paragraphs[1::2])
                or (
                    number == 3
                    and not all(
                        term in paragraphs[1].text.casefold()
                        for term in ("biblioteca", "125", "libros")
                    )
                )
            ):
                raise ValueError(f"Incorrect language warning or layout on page {number}")
            continue
        if quantities and number == 1:
            if [(p.get("lang"), p.text) for p in paragraphs[2:]] != [
                ("en", QUANTITY_LINE),
                ("es", QUANTITY_LINE),
            ]:
                raise ValueError("Missing or changed leading decimal in bilingual output.")
            warnings = [(a.text or "").lower() for a in section.findall(".//aside")]
            if not any("quantity" in w and "original" in w for w in warnings):
                raise ValueError("Missing quantity warning in bilingual output.")
            paragraphs = paragraphs[:2]
        if (
            section.findtext("h2") != f"Page {number}"
            or labels != ["English", "Spanish"]
            or [p.get("lang") for p in paragraphs] != ["en", "es"]
            or paragraphs[0].text != source
        ):
            raise ValueError(f"Incorrect bilingual layout or source on page {number}")
        spanish = paragraphs[1].text or ""
        if glossary:
            matches = [
                note.text for note in section.findall(".//aside") if "glossary" in (note.text or "")
            ]
            if number == 1:
                if (
                    spanish != APPROVED_TRANSLATION
                    or len(matches) != 1
                    or not matches[0].startswith("Applied 1 glossary match.")
                ):
                    raise ValueError("Missing approved Spanish phrase or glossary notice.")
            elif APPROVED_TRANSLATION in spanish or matches:
                raise ValueError("Glossary applied outside its matching page.")
        figures = r"[.,]?\d+(?:[.,-]\d+)*"
        if not set(words).issubset(re.findall(r"\w+", spanish.casefold())) or re.findall(
            figures, spanish
        ) != re.findall(figures, source):
            raise ValueError(f"Unexpected Spanish or numbers on page {number}: {spanish!r}")


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_bridge_samples(archive, paths):
    from zipfile import ZipFile

    if archive:
        with ZipFile(archive) as kit:
            for path in paths:
                name = "Samples/" + path.name
                if (
                    kit.namelist().count(name) != 1
                    or kit.getinfo(name).file_size != path.stat().st_size
                ):
                    raise ValueError(f"Missing or unexpected sample in the kit: {name}")
                if kit.read(name) != path.read_bytes():
                    raise ValueError(f"Sample differs from the kit: {name}")
        print(f"Matched {len(paths)} bridge inputs byte for byte in {archive.name}.")


def bridge_inputs(profile, archive):
    from benchmarks.review_samples import generate as bridge_samples

    source, _, scan = bridge_samples(profile)
    check_bridge_samples(archive, (source, scan))
    return source, scan


def verify_bridge_scans(profile, original):
    """Compare every pixel of both padded-edge source frames, PDF pages and exported frames."""
    from contextlib import closing
    from io import BytesIO

    import pypdfium2 as pdfium
    from PIL import Image

    with (
        Image.open(BytesIO(original), formats=["TIFF"]) as source,
        closing(pdfium.PdfDocument(profile / "Imported.pdf")) as doc,
        Image.open(profile / "Exported.tiff", formats=["TIFF"]) as output,
    ):
        assert source.n_frames == len(doc) == output.n_frames == 2
        for index in range(2):
            source.seek(index)
            output.seek(index)
            tags = source.tag_v2
            assert tags[322] == tags[323] == 256 and tags[259] == 8
            assert len(tags[324]) == len(tags[325]) == 35 and 273 not in tags
            assert source.mode == output.mode == "RGB"
            assert source.size == output.size == (1224, 1584)
            assert source.info["dpi"] == output.info["dpi"] == (144, 144)
            expected = source.tobytes()
            with closing(doc[index]) as page, closing(page.render(scale=2)) as raster:
                assert page.get_size() == (612, 792)
                assert (raster.width, raster.height) == source.size
                assert raster.to_pil().convert("RGB").tobytes() == expected, f"PDF page {index + 1}"
            assert output.tobytes() == expected, f"Exported TIFF frame {index + 1}"


def bridge_roundtrip(profile, scan):
    """Exercise the source engine and verification helpers without starting an app."""
    from contextlib import closing
    from threading import Event
    from unittest.mock import patch

    from core.creation import create
    from core.engine import Session
    from core.export import execute

    def progress(*_):
        pass

    target = profile / "Imported.pdf"
    cancel = Event()
    with patch.dict(os.environ, LOCALAPPDATA=str(profile)):
        create(target, cancel, progress, images=[scan])
        with closing(Session(target)) as session:
            execute(
                "export",
                session,
                cancel,
                progress,
                fmt="tiff",
                path=profile / "Exported.tiff",
                first=0,
                last=2,
            )


def verify_illustrations(path, source, *, scan=None):
    import _winapi

    import pymupdf as pdf

    from tests.translation.test_illustrated import Review, read_png

    # This parser checks the offline policy and exactly one embedded PNG per section.
    sections = Review(path).sections
    # Compare the new scan workflow directly to the four original image-only pages.
    with pdf.open(scan or source) as doc:
        expected_count = len(SCAN_ANGLES if scan else ILLUSTRATIONS)
        assert len(doc) == len(sections) == expected_count
        for n, (page, section) in enumerate(zip(doc, sections, strict=True), 1):
            if scan:
                assert page.rotation == SCAN_ANGLES[n - 1] and not page.get_text()
                expected = page.get_pixmap(matrix=pdf.Matrix(2, 2))
                pixels = expected.width, expected.height
            else:
                size, pixels, _ = ILLUSTRATIONS[n - 1]
                assert (page.rect.width, page.rect.height) == size
                matrix = pdf.Matrix(pixels[0] / size[0], pixels[1] / size[1])
                expected = page.get_pixmap(matrix=matrix)
            with read_png(section, n, pixels) as image:
                assert image.tobytes() == expected.samples, f"Incorrect page image {n}"
    for item in (source, path, scan):
        if item is None:
            continue
        # No sharing. A surviving reader or writer must fail this check.
        handle = _winapi.CreateFile(str(item), 0x80000000, 0, 0, 3, 0x80, 0)
        _winapi.CloseHandle(handle)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=ROOT / "dist/XpeditePdf")
    parser.add_argument(
        "--quantities", action="store_true", help="Check decimal loss with the pinned offline pack."
    )
    parser.add_argument("--source", action="store_true")
    parser.add_argument(
        "--cli-reuse", action="store_true", help="Recheck Editor results in Batch.exe."
    )
    parser.add_argument(
        "--illustrated", action="store_true", help="Include page images with --translate."
    )
    parser.add_argument(
        "--glossary", action="store_true", help="Approve a phrase before --translate --illustrated."
    )
    parser.add_argument(
        "--rotated-scan",
        action="store_true",
        help="Use four real OCR layers with --translate --illustrated.",
    )
    parser.add_argument(
        "--local-pack",
        action="store_true",
        help="Verify the app-local v1 pack with an empty profile.",
    )
    parser.add_argument(
        "--direction", action="store_true", help="Test wrong and mixed source languages."
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--cancel-ocr", action="store_true", help="Cancel a running range, then retry and undo."
    )
    action.add_argument("--mixed", action="store_true", help="Check mixed scan warnings and undo.")
    action.add_argument(
        "--batch-flow", action="store_true", help="Check the Editor workflow dialog."
    )
    action.add_argument("--tabs", action="store_true", help="Switch two open PDFs in Reader.")
    action.add_argument("--translate", action="store_true", help="Export bilingual HTML in Reader.")
    action.add_argument("--bookmarks", action="store_true", help="Run the Reader plan check.")
    action.add_argument(
        "--preview", action="store_true", help="Review two sheets without printing."
    )
    action.add_argument("--find-pages", action="store_true", help="Search 100,000 pages in Reader.")
    action.add_argument("--dense", type=Path, help="Search the generated 10.55 GiB image dossier.")
    action.add_argument("--images", action="store_true", help="Check Editor placement selection.")
    action.add_argument("--text", action="store_true", help="Check Editor text replacement.")
    action.add_argument("--create", action="store_true", help="Create three A4 pages in Editor.")
    action.add_argument("--scans", action="store_true", help="Import a mixed two-page TIFF.")
    action.add_argument("--tiled-scans", action="store_true", help="Round-trip Bridge scans.tif.")
    parser.add_argument("--samples", type=Path, help="Match --tiled-scans inputs to this kit ZIP.")
    parser.add_argument(
        "--fixtures-only", action="store_true", help="Run --tiled-scans headlessly on source."
    )
    action.add_argument(
        "--postcards", action="store_true", help="Create and verify both postcards in Editor."
    )
    parser.add_argument(
        "--pending", action="store_true", help="Cancel OCR over an unsaved rotation."
    )
    action.add_argument(
        "--transcript", action="store_true", help="Import packaged word JSON in Editor."
    )
    action.add_argument(
        "--csv-import",
        action="store_true",
        help="Create a multi-page table from CSV in packaged Editor.",
    )
    action.add_argument(
        "--xml-transcript", action="store_true", help="Import packaged word XML in Editor."
    )
    action.add_argument(
        "--plain-import",
        action="store_true",
        help="Create and re-export UTF-8 text with the packaged apps.",
    )
    action.add_argument(
        "--markdown", action="store_true", help="Import and export Markdown in packaged Editor."
    )
    action.add_argument(
        "--odp", action="store_true", help="Import and re-export OpenDocument slides."
    )
    action.add_argument(
        "--odt", action="store_true", help="Import and re-export OpenDocument text."
    )
    action.add_argument(
        "--ods", action="store_true", help="Import and re-export an OpenDocument sheet."
    )
    action.add_argument("--pptx", action="store_true", help="Import and re-export editable slides.")
    action.add_argument("--svg", action="store_true", help="Import and export static SVG.")
    action.add_argument("--epub", action="store_true", help="Import and re-export an EPUB book.")
    action.add_argument("--html", action="store_true", help="Import and re-export static HTML.")
    args = parser.parse_args()
    document = next((fmt for fmt in ("odt", "ods", "epub", "html") if getattr(args, fmt)), None)
    slides = "odp" if args.odp else "pptx" if args.pptx else None
    if args.xml_transcript:
        args.transcript = True
    if (
        args.transcript
        or args.csv_import
        or args.plain_import
        or args.markdown
        or args.svg
        or slides
        or document
    ) and (args.source or not __debug__ or not os.getenv("ASTRA_CHECK_DESKTOP")):
        parser.error("Use tests.private_desktop with a package and assertions enabled.")
    if args.cli_reuse and (not args.batch_flow or args.source):
        parser.error("--cli-reuse requires --batch-flow in a packaged build.")
    if args.pending and not args.cancel_ocr:
        parser.error("--pending requires --cancel-ocr.")
    if (args.samples or args.fixtures_only) and not args.tiled_scans:
        parser.error("--samples and --fixtures-only require --tiled-scans.")
    if args.tiled_scans and not __debug__:
        parser.error("--tiled-scans requires Python assertions.")
    if args.direction and (
        not args.translate
        or args.illustrated
        or args.quantities
        or args.glossary
        or args.rotated_scan
    ):
        parser.error("--direction requires plain --translate.")
    if args.quantities and (not args.translate or args.glossary or args.rotated_scan):
        parser.error("--quantities requires --translate without --glossary or --rotated-scan.")
    if args.rotated_scan and (not args.translate or not args.illustrated or args.glossary):
        parser.error("--rotated-scan requires --translate --illustrated without --glossary.")
    if args.glossary and not (args.translate and args.illustrated):
        parser.error("--glossary requires --translate and --illustrated.")
    if args.illustrated and (not args.translate or not __debug__):
        parser.error("--illustrated requires --translate and enabled Python assertions.")
    if args.local_pack:
        if not args.translate or args.source:
            parser.error("--local-pack needs a packaged translation test.")
        from core.translation.client import _verify_pack

        _verify_pack(args.directory / "_internal/translation/v1")
    reader = (
        args.tabs
        or args.bookmarks
        or args.find_pages
        or args.dense
        or args.translate
        or args.preview
    )
    app = "Reader" if reader else "Editor"
    base = ROOT / "build/frozen"
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base, prefix=app + "-") as td:
        profile = Path(td)
        extra = []
        if args.batch_flow:
            if not __debug__ or not os.getenv("ASTRA_CHECK_DESKTOP"):
                parser.error("Use tests.private_desktop with assertions enabled.")
            from benchmarks.batch_documents import generate as library

            source = library(profile)[0]
            (profile / "Results").mkdir()
        elif (
            args.transcript
            or args.csv_import
            or args.plain_import
            or args.markdown
            or args.svg
            or slides
            or document
        ):
            from benchmarks.compact import generate as pier

            source = pier(profile)
        elif args.preview:
            from tests.print_reference import make_source

            source = make_source(profile / "Print sheets.pdf")
        elif args.translate:
            source = translation_fixture(
                profile,
                stage=not args.local_pack,
                illustrated=args.illustrated,
                rotated_scan=args.rotated_scan,
                quantities=args.quantities,
                direction=args.direction,
            )
            raw_scan = profile / "Scan.pdf" if args.rotated_scan else None
            if raw_scan:
                scan_checksum = checksum(raw_scan)
            report = profile / ("Illustrated.html" if args.illustrated else "Bilingual.html")
        elif args.mixed:
            from benchmarks.mixed_scan_audit import generate as mixed_scans

            source = profile / "Partial index.pdf"
            mixed_scans(source)
        elif args.tabs:
            from benchmarks.typeproof import generate as brief

            source = fixture(profile / "Cedar Junction.pdf")
            other = brief(profile)
            second_hash = checksum(other)
            extra = [str(other)]
        elif args.dense:
            from benchmarks.dense_verify import verify_pdf

            source = args.dense.resolve(strict=True)
            verify_pdf(source)
        elif args.find_pages:
            from benchmarks.large import make_pdf

            source = profile / "100000 pages.pdf"
            make_pdf(source, 100000)
        elif args.tiled_scans:
            source, scan = bridge_inputs(profile, args.samples)
            original_scan = scan.read_bytes()
            if args.fixtures_only:
                original = checksum(source)
                bridge_roundtrip(profile, scan)
                verify_bridge_scans(profile, original_scan)
                assert scan.read_bytes() == original_scan and checksum(source) == original
                assert not list(profile.rglob("*.dpapi"))
                print("Verified the tiled bridge fixture on source. No desktop application ran.")
                return
        elif args.scans:
            from benchmarks.tiff_scans import generate as make_tiff
            from tools.examples import build

            source = build(profile)
            scan = make_tiff(source)
            original_scan = scan.read_bytes()
        elif args.bookmarks:
            source = fixture(profile / "Cedar Junction.pdf")
        elif args.images:
            from benchmarks.placements import generate as inspection

            source, _ = inspection(profile)
        elif args.text or args.create or args.postcards:
            from benchmarks.typeproof import generate as brief

            source = brief(profile)
        else:
            source = profile / "Recognition check.pdf"
            generate(source)
        if args.postcards:
            from benchmarks.photos import generate as cards

            inputs = cards(profile)
            initial = [image.read_bytes() for image in inputs]
        original = checksum(source)
        if args.source:
            command = [sys.executable, "-m", f"apps.{app.lower()}.main"]
        else:
            command = [str((args.directory / f"{app}.exe").resolve(strict=True))]
        env = dict(os.environ, LOCALAPPDATA=td)
        if env.get("ASTRA_CHECK_DESKTOP"):
            from tests.private_desktop import verify_runner

            verify_runner()
        if args.rotated_scan or args.cancel_ocr or args.mixed or env.get("ASTRA_CHECK_DESKTOP"):
            env.update(APPDATA=td, USERPROFILE=td, TEMP=td, TMP=td)
        for key in ("PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM"):
            env.pop(key, None)
        if args.transcript:
            result = subprocess.run(
                [
                    str((args.directory / "Batch.exe").resolve(strict=True)),
                    "xml" if args.xml_transcript else "words",
                    source,
                    "--output",
                    profile,
                ],
                cwd=profile,
                env=env,
                capture_output=True,
                timeout=40,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            assert result.returncode == 0 and not result.stderr, result.stdout[-300:]
            positions = profile / ("000001-xml.xml" if args.xml_transcript else "000001-words.json")
            expected = positions.read_bytes()
            if args.xml_transcript:
                from xml.etree import ElementTree as ET

                assert len(ET.fromstring(expected)) == 4
            else:
                assert len(json.loads(expected)["pages"]) == 4
        if args.csv_import:
            import csv

            from tests.test_csv_creation_reference import HEADER, _rows

            table_source = profile / "Records.csv"
            rows = _rows()
            with table_source.open("x", encoding="utf-8-sig", newline="") as stream:
                csv.writer(stream).writerows([HEADER, *rows])
            table_bytes = table_source.read_bytes()
        if args.plain_import:
            letter = profile / "Field notes.txt"
            content = "Caf\u00e9 at 10:00\n\n  West    0012\n\f\f" + "M" * 4100 + "\nEnd of list\n"
            letter.write_bytes(content.encode("utf8"))
        if document:
            data_file = profile / f"Document.{document}"
            make_document(data_file)
            data_digest = checksum(data_file)
        if slides:
            make = make_odp if args.odp else make_powerpoint
            make(profile / f"Slides.{slides}")
            deck_digest = checksum(profile / f"Slides.{slides}")
        if args.svg:
            from tests.test_svg import GRADIENT

            (profile / "Drawing.svg").write_bytes(GRADIENT.encode("utf8"))
        if args.markdown:
            (profile / "Harbor.md").write_bytes(MARKDOWN.encode("utf8"))
        start = subprocess.STARTUPINFO()
        start.dwFlags = subprocess.STARTF_USESHOWWINDOW
        start.wShowWindow = 4
        diagnostics = profile / "diagnostics.log"
        with diagnostics.open("xb") as log:
            proc = subprocess.Popen(
                [*command, str(source), *extra], cwd=ROOT, env=env, startupinfo=start, stderr=log
            )
        try:
            gui = psutil.Process(proc.pid)
            if args.source and sys.prefix != sys.base_prefix:
                # A Windows venv redirector starts the actual interpreter as its child.
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    candidates = [p for p in gui.children() if str(source) in p.cmdline()]
                    if candidates:
                        gui = candidates[0]
                        break
                    time.sleep(0.05)
            if isolated := env.get("ASTRA_CHECK_DESKTOP"):
                from tests.private_desktop import confirm_window

                confirm_window(isolated, gui)
            if args.illustrated or args.cancel_ocr:
                deadline = time.monotonic() + 10
                while not (workers := gui.children(recursive=True)):
                    if time.monotonic() >= deadline:
                        raise RuntimeError("The application did not start its document worker.")
                    time.sleep(0.05)
            result = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-File",
                    str(Path(__file__).with_suffix(".ps1")),
                    "-TestProcessId",
                    str(gui.pid),
                    "-Fixture",
                    source.name,
                    "-Executable",
                    gui.exe(),
                    *(["-TranslationPath", str(report)] if args.translate else []),
                    *(["-Illustrated"] if args.illustrated else []),
                    *(["-Glossary"] if args.glossary else []),
                    *(["-RotatedScan"] if args.rotated_scan else []),
                    *(["-Direction"] if args.direction else []),
                    *(["-Quantities"] if args.quantities else []),
                    *(["-Second", other.name] if args.tabs else []),
                    *(["-Bookmarks"] if args.bookmarks else []),
                    *(["-Preview"] if args.preview else []),
                    *(["-FindPages"] if args.find_pages else []),
                    *(["-Dense"] if args.dense else []),
                    *(["-Pending"] if args.pending else []),
                    *(["-Mixed"] if args.mixed else []),
                    *(["-BatchPath", str(source)] if args.batch_flow else []),
                    *(["-CancelOcr"] if args.cancel_ocr else []),
                    *(
                        ["-CreatePath", str(profile / "Imported.pdf"), "-Scans"]
                        if args.scans or args.tiled_scans
                        else []
                    ),
                    *(["-TiledScans"] if args.tiled_scans else []),
                    *(
                        ["-CreatePath", str(profile / "Postcards.pdf"), "-Postcards"]
                        if args.postcards
                        else []
                    ),
                    *(
                        ["-CreatePath", str(profile / "Transcript.pdf"), "-Transcript"]
                        if args.transcript
                        else []
                    ),
                    *(
                        ["-CreatePath", str(profile / "Table.pdf"), "-CsvImport"]
                        if args.csv_import
                        else []
                    ),
                    *(
                        ["-CreatePath", str(profile / "Field notes.pdf"), "-PlainImport"]
                        if args.plain_import
                        else []
                    ),
                    *(["-XmlWords"] if args.xml_transcript else []),
                    *(
                        ["-CreatePath", str(profile / "Harbor.pdf"), "-Markdown"]
                        if args.markdown
                        else []
                    ),
                    *(
                        [
                            "-CreatePath",
                            str(profile / "Slides.pdf"),
                            "-Odp" if args.odp else "-Pptx",
                        ]
                        if slides
                        else []
                    ),
                    *(
                        [
                            "-CreatePath",
                            str(profile / "Document.pdf"),
                            "-" + document.capitalize(),
                        ]
                        if document
                        else []
                    ),
                    *(["-CreatePath", str(profile / "Drawing.pdf"), "-Svg"] if args.svg else []),
                    *(["-Images"] if args.images else []),
                    *(["-Text"] if args.text else []),
                    *(["-CreatePath", str(profile / "Three sheets.pdf")] if args.create else []),
                ],
                check=True,
                timeout=80,
                env=env if args.cancel_ocr or env.get("ASTRA_CHECK_DESKTOP") else None,
                stdout=subprocess.PIPE if args.cancel_ocr else None,
            )
            if args.cancel_ocr:
                print(result.stdout.decode("ascii", "replace"), flush=True)
                for marker in (
                    b"Interrupting Recognising pages",
                    b"Verified pending rotation"
                    if args.pending
                    else b"Verified clean cancellation",
                    b"Verified all nine retry rows with four fresh text layers",
                ):
                    if marker not in result.stdout:
                        raise RuntimeError("Missing OCR cancellation evidence.")
            if proc.wait(timeout=5):
                raise RuntimeError("Abnormal application exit.")
            if (args.illustrated or args.cancel_ocr) and psutil.wait_procs(workers, timeout=5)[1]:
                raise RuntimeError("A document worker survived the application.")
            # Qt can return zero after an unhandled Python signal handler
            # exception. Check available diagnostics before counting a pass.
            errors = diagnostics.read_bytes()
            if b"Traceback (most recent call last)" in errors:
                raise RuntimeError(errors[-2000:].decode(errors="replace"))
            if checksum(source) != original or list(profile.rglob("*.dpapi")):
                raise RuntimeError("Unexpected document or journal changes.")
        finally:
            if proc.poll() is None:
                owned = psutil.Process(proc.pid).children(recursive=True)
                proc.kill()
                proc.wait(timeout=5)
                _, running = psutil.wait_procs(owned, timeout=3)
                for child in running:
                    child.kill()
                psutil.wait_procs(running, timeout=3)
        action = "bookmark navigation" if args.bookmarks else "OCR, review, undo"
        if args.batch_flow:
            from benchmarks.batch_documents import inspect_output, read_pdf

            [job] = (profile / "Results").iterdir()
            assert job.name.startswith("job-")
            assert {f.name for f in job.iterdir()} == {
                "000001-text.txt",
                ".astra-000001-text.receipt",
            }
            inspect_output(job / "000001-text.txt", read_pdf(source))
            action = "Editor batch text export, verified retry and independent PDFium check"
            if args.cli_reuse:
                from benchmarks.batch_documents import snapshot
                from core.batch_flow import save_flow

                plan = profile / "Rules.json"
                save_flow(
                    plan,
                    dict(
                        version=1,
                        language="eng",
                        pair="en-es",
                        rules=[dict(prefix="", min_bytes=0, max_bytes=0, steps=["text"])],
                    ),
                )
                before = snapshot(job.parent)
                check = subprocess.run(
                    [
                        str((args.directory / "Batch.exe").resolve(strict=True)),
                        "flow",
                        source,
                        "--workflow",
                        plan,
                        "--output",
                        job.parent,
                    ],
                    input=b"",
                    capture_output=True,
                    timeout=30,
                    env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    check=True,
                )
                assert not check.stderr
                assert json.loads(check.stdout.splitlines()[-1]) == dict(
                    status="summary", counts={"verified": 1}
                )
                assert snapshot(job.parent) == before and checksum(source) == original
                action += ", unchanged result verified in Batch.exe"
        if args.mixed:
            action = "six mixed scan rows, review and undo"
        if args.cancel_ocr:
            action = "in-flight range cancellation, clean retry, OCR review and undo"
        if args.preview:
            action = "preview of two mixed sheets and close without printing"
        if args.translate:
            verify_translation(
                report,
                glossary=args.glossary,
                rotated_scan=args.rotated_scan,
                quantities=args.quantities,
                direction=args.direction,
            )
            if args.local_pack and (profile / "PDFToRuleThemAll/translation").exists():
                raise AssertionError("Unexpected profile pack in portable test")
            action = "three English-Spanish HTML sections with matching source and numbers"
            if args.direction:
                action = (
                    "direction hint in review, wrong, mixed and matching language pages in export"
                )
            if args.quantities:
                action += ", retained .25 kg and quantity warning in review and export"
            if raw_scan:
                assert checksum(raw_scan) == scan_checksum
                action = "four rotated OCR pages, paired review, warnings and ordered figures"
            if args.illustrated:
                verify_illustrations(report, source, scan=raw_scan)
                action += ", offline RGB page images and exact pixels"
            if args.glossary:
                action += ", approved glossary phrase in review and on page 1 only"
        if args.tabs:
            assert checksum(other) == second_hash
            action = "two startup tabs, independent navigation and close"
        if args.find_pages:
            action = "100,000-page search, 10 matching pages and jump to 99,995"
        if args.dense:
            action = "1,280 image pages and jump to 1,215 beyond 10 GiB"
        if args.tiled_scans:
            assert scan.read_bytes() == original_scan
            verify_bridge_scans(profile, original_scan)
            action = "Bridge scans.tif import and range export, two exact 144 dpi RGB frames"
        if args.scans:
            from benchmarks.tiff_scans import verify

            action = "upright mixed TIFF import and both page rasters"
            assert scan.read_bytes() == original_scan
            verify(source, profile / "Imported.pdf")
            import pymupdf as pdf
            from PIL import Image

            with (
                pdf.open(profile / "Imported.pdf") as doc,
                Image.open(profile / "Exported.tiff") as tif,
            ):
                assert tif.n_frames == len(doc) == 2
                for i, page in enumerate(doc):
                    tif.seek(i)
                    assert tif.info["dpi"] == (144, 144) and tif.mode == "RGB"
                    assert tif.size == (1224, 1584)
                    assert page.get_pixmap(dpi=144).samples == tif.tobytes()
            action = "mixed TIFF native import and range export, exact pixels"
        if args.transcript:
            from benchmarks.batch_documents import read_pdf

            assert positions.read_bytes() == expected
            transcript = read_pdf(profile / "Transcript.pdf")
            assert len(transcript) == 4
            for index, page in enumerate(transcript, 1):
                assert f"NORTHPIERSTATIONLOG/SHEET{index:02}" in "".join(page.split())
            action = (
                "XML" if args.xml_transcript else "JSON"
            ) + " word positions, Editor transcript creation and four PDFium headings"
        if args.csv_import:
            from contextlib import closing

            import pypdfium2 as pdfium
            from pypdf import PdfReader

            from tests.test_csv_creation_reference import _check_page

            table_path = profile / "Table.pdf"
            assert table_source.read_bytes() == table_bytes
            with (
                closing(PdfReader(table_path, strict=True)) as reader,
                closing(pdfium.PdfDocument(table_path)) as doc,
            ):
                assert len(reader.pages) == len(doc) > 1
                offset = 0
                for i, parsed in enumerate(reader.pages):
                    with closing(doc[i]) as page:
                        offset += _check_page(parsed, page, rows[offset:])
                assert offset == len(rows)
            action = "CSV import, 100 rows with repeated headers, PDFium cells and grid lines"
        if args.plain_import:
            from benchmarks.batch_documents import read_pdf

            plain_pdf = profile / "Field notes.pdf"
            assert letter.read_bytes() == content.encode("utf8")
            pages = read_pdf(plain_pdf)
            assert len(pages) == 4 and pages[0] == "Caf\u00e9 at 10:00 West 0012" and not pages[1]
            assert "".join("".join(pages[2:]).split()) == "M" * 4100 + "Endoflist"
            before = checksum(plain_pdf)
            result = subprocess.run(
                [
                    str((args.directory / "Batch.exe").resolve(strict=True)),
                    "text",
                    plain_pdf,
                    "--output",
                    profile,
                ],
                cwd=profile,
                env=env,
                capture_output=True,
                timeout=40,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            assert result.returncode == 0 and not result.stderr, result.stdout[-300:]
            assert (profile / "000001-text.txt").read_bytes() == letter.read_bytes()
            assert before == checksum(plain_pdf)
            action = (
                "UTF-8 plain text, blank page, long token, PDFium and byte-exact Batch re-export"
            )
        if document:
            assert checksum(data_file) == data_digest
            verify_document(profile, document)
            action = f"{document.upper()} import, PDFium text and editable re-export"
            if document in ("epub", "html"):
                action = f"{document.upper()} import, PDFium text, section and picture re-export"
        if slides:
            assert checksum(profile / f"Slides.{slides}") == deck_digest
            verify_slides(profile, slides)
            action = f"{slides.upper()} slide order, PDFium text, colour and editable re-export"
        if args.svg:
            verify_svg(profile)
            action = "SVG gradient, PDFium clipping, physical size and SVG re-export"
        if args.markdown:
            verify_markdown(profile)
            action = "Markdown creation, PDFium glyphs, pypdf links and exact UTF-8 Editor export"
        if args.create:
            import pypdfium2 as pdfium
            from pypdf import PdfReader

            action = "three blank A4 pages"
            output = profile / "Three sheets.pdf"
            pages = PdfReader(output, strict=True).pages
            assert len(pages) == 3 and all(not p.extract_text() for p in pages)
            with pdfium.PdfDocument(output) as doc:
                assert len(doc) == 3
                for page in doc:
                    w, h = page.get_size()
                    assert abs(w - 210 * 72 / 25.4) < 0.01 and abs(h - 297 * 72 / 25.4) < 0.01
                    assert page.render(scale=0.5).to_pil().convert("L").getextrema() == (255, 255)
        if args.postcards:
            import pypdfium2 as pdfium
            from PIL import Image, ImageChops, ImageOps
            from pypdf import PdfReader

            action = "ordered postcard images from the native file pickers"
            output = profile / "Postcards.pdf"
            assert initial == [image.read_bytes() for image in inputs]
            pages = PdfReader(output, strict=True).pages
            assert len(pages) == 2
            jpg = next(iter(pages[0]["/Resources"]["/XObject"].values())).get_object()
            assert jpg.get_data() == initial[0]
            with pdfium.PdfDocument(output) as doc:
                for i, (path, scale) in enumerate(zip(inputs, (2.5, 2), strict=True)):
                    with Image.open(path) as src:
                        upright = ImageOps.exif_transpose(src).convert("RGBA")
                    expected = Image.new("RGBA", upright.size, "white")
                    expected.alpha_composite(upright)
                    actual = doc[i].render(scale=scale).to_pil().convert("RGB")
                    assert actual.size == upright.size
                    delta = ImageChops.difference(actual, expected.convert("RGB"))
                    assert max(channel[1] for channel in delta.getextrema()) <= 1
        if args.images:
            action = "image picker and cancellation"
        if args.text:
            action = "text preview, replacement and undo"
        print(f"Verified {action}, source bytes, empty journal and process exit.")


if __name__ == "__main__":
    main()
