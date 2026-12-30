"""Independent OOXML and PDFium assertions for both PowerPoint directions."""

import io
from contextlib import closing
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Pt

from core import creation, export
from core.engine import Session


def source(path):
    with pdf.open() as doc:
        for index in range(4):
            p = doc.new_page(width=360, height=240)
            p.insert_text(
                (30, 48), f"Slide {index + 1}", fontsize=22, fontname="hebo", color=(0, 0, 0.8)
            )
            p.draw_rect((24, 60, 132, 100), color=None, fill=(1, 0, 0))
            p.draw_line((30, 155), (150, 155), width=3, color=(0, 0, 1))
            p.set_cropbox((10, 10, 350, 230))
            p.set_rotation(index * 90)
        p = doc.new_page(width=340, height=220)
        p.draw_circle((120, 110), 60, fill=(0, 1, 0))
        p.insert_text((12, 24), "Picture")
        doc.save(path)


def send(path, target, first=0, last=5, cancel=None, progress=lambda *_: None):
    with closing(Session(path)) as session:
        return export.execute(
            "export",
            session,
            cancel or Event(),
            progress,
            fmt="pptx",
            path=str(target),
            first=first,
            last=last,
        )


def receive(path, out, cancel=None, progress=lambda *_: None):
    return creation.create(out, cancel or Event(), progress, pptx=str(path))


def test_mixed(tmp_path):
    path = tmp_path / "mixed.pdf"
    source(path)
    before = path.read_bytes()
    target = tmp_path / "export.pptx"
    assert send(path, target) == dict(pages=5, pictures=[5])
    assert path.read_bytes() == before
    with ZipFile(target) as z:
        assert not any(
            name.endswith(".bin") or name.startswith("docProps/") for name in z.namelist()
        )
        presentation = ET.fromstring(z.read("ppt/presentation.xml"))
        size = presentation.find("{*}sldSz")
        assert int(size.get("cx")) == int(size.get("cy")) == 340 * 12700
        assert len(presentation.find("{*}sldIdLst")) == 5
        for number in range(1, 5):
            page = ET.fromstring(z.read(f"ppt/slides/slide{number}.xml"))
            assert [e.text for e in page.findall(".//{*}t")] == [f"Slide {number}"]
            assert len(page.findall(".//{*}sp")) == 2
            assert len(page.findall(".//{*}cxnSp")) == 1
            assert page.find(".//{*}pic") is None
            assert page.find(".//{*}rPr").get("b") == "1"
        image = ET.fromstring(z.read("ppt/slides/slide5.xml"))
        assert len(image.findall(".//{*}pic")) == 1 and not image.findall(".//{*}t")
    deck = Presentation(target)
    deck.slides[0].shapes[0].text_frame.paragraphs[0].runs[0].text = "Revised"
    changed = tmp_path / "changed.pptx"
    deck.save(changed)
    revised = tmp_path / "revised.pdf"
    assert receive(changed, revised)["count"] == 5
    with closing(pdfium.PdfDocument(revised)) as doc:
        assert len(doc) == 5
        for i in range(5):
            with (
                closing(doc[i]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render()) as bitmap,
            ):
                assert page.get_size() == pytest.approx((340, 340))
                assert (
                    text.get_text_range().strip()
                    == ["Revised", "Slide 2", "Slide 3", "Slide 4", ""][i]
                )
                pos = [(55, 125), (215, 55), (285, 215), (125, 285), (120, 170)][i]
                expected = (255, 0, 0) if i < 4 else (0, 255, 0)
                assert bitmap.to_pil().convert("RGB").getpixel(pos) == pytest.approx(
                    expected, abs=3
                )


def test_editable_range(tmp_path):
    path = tmp_path / "input.pdf"
    source(path)
    out = tmp_path / "two.pptx"
    with closing(Session(path)) as session:
        session.edit("reverse", 0, Event(), lambda *_: None, first=0, last=4)
        result = export.execute(
            "export", session, Event(), lambda *_: None, fmt="pptx", path=str(out), first=1, last=3
        )
        assert result == dict(pages=2, pictures=[])
        assert session.state()["dirty"]
    deck = Presentation(out)
    assert [page.shapes[0].text for page in deck.slides] == ["Slide 4", "Slide 3"]


@pytest.mark.parametrize(
    "mode", ["blank", "title", "ellipse", "picture", "external", "triangle", "hidden", "invalid"]
)
def test_import(tmp_path, mode):
    deck = Presentation()
    path = tmp_path / "input.pptx"
    output = tmp_path / "output.pdf"
    slide = deck.slides.add_slide(deck.slide_layouts[0 if mode == "title" else 6])
    if mode == "title":
        slide.shapes.title.text = "Report"
        slide.placeholders[1].text = "Results"
    if mode in ("ellipse", "triangle"):
        obj = slide.shapes.add_shape(
            MSO_SHAPE.OVAL if mode == "ellipse" else MSO_SHAPE.ISOSCELES_TRIANGLE,
            Pt(10),
            Pt(15),
            Pt(90),
            Pt(60),
        )
        obj.fill.solid()
        obj.fill.fore_color.rgb = RGBColor(20, 40, 80)
    if mode == "picture":
        data = io.BytesIO()
        Image.new("RGB", (40, 60), (20, 40, 80)).save(data, format="PNG")
        slide.shapes.add_picture(data, Pt(10), Pt(15), Pt(90), Pt(60))
    if mode == "external":
        box = slide.shapes.add_textbox(Pt(10), Pt(20), Pt(55), Pt(30))
        box.click_action.hyperlink.address = "https://example.invalid/"
    if mode == "hidden":
        slide._element.set("show", "0")
    deck.save(path)
    if mode == "invalid":
        path.write_bytes(b"not a slide")
    before = path.read_bytes()
    if mode in ("external", "triangle", "hidden", "invalid"):
        with pytest.raises(ValueError):
            receive(path, output)
        assert not output.exists()
    else:
        assert receive(path, output)["count"] == 1
        with pdf.open(output) as doc:
            page = doc[0]
            assert page.rect == pdf.Rect(0, 0, 720, 540)
            if mode in ("ellipse", "picture"):
                assert page.get_pixmap().pixel(55, 45) == pytest.approx((20, 40, 80), abs=2)
            if mode == "title":
                assert page.get_text().split() == ["Report", "Results"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("direction", ["import", "export"])
@pytest.mark.parametrize("mode", ["occupied", "cancel", "pre_cancel"])
def test_stop(tmp_path, direction, mode):
    path = tmp_path / "input.pdf"
    source(path)
    cancel = Event()
    if direction == "import":
        deck = tmp_path / "export.pptx"
        send(path, deck, last=1)
        path = deck
    output = tmp_path / ("new.pptx" if direction == "export" else "new.pdf")
    if mode == "occupied":
        output.write_bytes(b"keep")
    if mode == "pre_cancel":
        cancel.set()

    def stop(n, total):
        if n == total and mode == "cancel":
            cancel.set()

    with pytest.raises(FileExistsError if mode == "occupied" else InterruptedError):
        (send if direction == "export" else receive)(path, output, cancel=cancel, progress=stop)
    if mode == "occupied":
        assert output.read_bytes() == b"keep"
    else:
        assert not output.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_positioned_image(tmp_path, angle):
    source = tmp_path / "photo.pdf"
    stream = io.BytesIO()
    Image.new("RGB", (40, 40), (20, 40, 80)).save(stream, format="PNG")
    with pdf.open() as doc:
        p = doc.new_page(width=360, height=240)
        p.insert_text((30, 48), "Caption")
        p.insert_image((60, 80, 140, 160), stream=stream.getvalue())
        p.set_cropbox((10, 10, 350, 230))
        p.set_rotation(angle)
        center = pdf.Point(90, 110) * p.rotation_matrix
        doc.save(source)
    deck = tmp_path / "photo.pptx"
    assert send(source, deck, last=1) == dict(pages=1, pictures=[])
    caption, picture = Presentation(deck).slides[0].shapes
    assert caption.text == "Caption"
    assert picture.width == picture.height == Pt(80)
    output = tmp_path / "revised.pdf"
    receive(deck, output)
    with (
        closing(pdfium.PdfDocument(output)) as doc,
        closing(doc[0]) as page,
        closing(page.get_textpage()) as text,
        closing(page.render()) as bmp,
    ):
        assert text.get_text_range() == "Caption"
        assert bmp.to_pil().convert("RGB").getpixel(tuple(map(int, center))) == pytest.approx(
            (20, 40, 80), abs=3
        )


def test_covered_words_stay_flat(tmp_path):
    source = tmp_path / "label.pdf"
    with pdf.open() as doc:
        p = doc.new_page()
        p.insert_text((30, 48), "Covered")
        p.draw_rect((20, 10, 200, 70), fill=(1, 1, 1))
        doc.save(source)
    deck = tmp_path / "label.pptx"
    assert send(source, deck, last=1) == dict(pages=1, pictures=[1])
    with ZipFile(deck) as z:
        assert b"Covered" not in z.read("ppt/slides/slide1.xml")


def test_upside_down_words_and_punctuation(tmp_path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    box = slide.shapes.add_textbox(Pt(40), Pt(120), Pt(630), Pt(60))
    box.rotation = 180
    label = "Report 3 (ABCDEFGHIJKLMNOPQRSTUVWXYZ 0123456789)"
    box.text = label
    path = tmp_path / "letters.pptx"
    deck.save(path)
    output = tmp_path / "letters.pdf"
    receive(path, output)
    with (
        closing(pdfium.PdfDocument(output)) as doc,
        closing(doc[0]) as page,
        closing(page.get_textpage()) as text,
    ):
        assert text.get_text_range() == label


def test_packaged_word_boundaries(tmp_path):
    from tests.frozen_ocr import make_powerpoint, verify_slides

    source = tmp_path / "Slides.pptx"
    saved = source.with_suffix(".pdf")
    make_powerpoint(source)
    receive(source, saved)
    send(saved, tmp_path / "Roundtrip.pptx", last=2)
    verify_slides(tmp_path, "pptx")


@pytest.mark.parametrize("bad", [False, True])
def test_slide_table(tmp_path, bad):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    table = slide.shapes.add_table(3, 3, Pt(32), Pt(48), Pt(540), Pt(180)).table
    title = table.cell(0, 0)
    title.merge(table.cell(0, 2))
    title.text = "Quarterly report"
    title.fill.solid()
    title.fill.fore_color.rgb = RGBColor(200, 223, 250)
    table.cell(1, 0).merge(table.cell(2, 0))
    for cell, label in [
        ((1, 0), "North"),
        ((1, 1), "May"),
        ((1, 2), "22"),
        ((2, 1), "June"),
        ((2, 2), "44"),
    ]:
        table.cell(*cell).text = label
    if bad:
        table.cell(0, 1).text = "Hidden"
    path = tmp_path / "table.pptx"
    deck.save(path)
    target = tmp_path / "table.pdf"
    if bad:
        with pytest.raises(ValueError, match="merged"):
            receive(path, target)
        assert not target.exists()
        return
    receive(path, target)
    with (
        closing(pdfium.PdfDocument(target)) as doc,
        closing(doc[0]) as page,
        closing(page.get_textpage()) as text,
        closing(page.render()) as bmp,
    ):
        assert text.get_text_range().split() == [
            "Quarterly",
            "report",
            "North",
            "May",
            "22",
            "June",
            "44",
        ]
        rgb = bmp.to_pil().convert("RGB")
        assert rgb.getpixel((212, 90)) == pytest.approx((200, 223, 250), abs=2)
        assert rgb.getpixel((120, 168)) == (255, 255, 255)
        assert rgb.getpixel((210, 140)) == (255, 255, 255)
        assert rgb.getpixel((212, 140))[0] < 240


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_text_box_baseline(tmp_path, angle):
    original = tmp_path / "text.pdf"
    with pdf.open() as doc:
        p = doc.new_page(width=300, height=300)
        for row, size in enumerate((10, 18, 36)):
            p.insert_text((30, 70 + row * 80), "Note", fontname="hebo", fontsize=size)
        p.set_rotation(angle)
        doc.save(original)
    deck = tmp_path / "notes.pptx"
    send(original, deck, last=1)
    restored = tmp_path / "restored.pdf"
    receive(deck, restored)
    with pdf.open(original) as a, pdf.open(restored) as b:
        for doc in (a, b):
            assert len(doc[0].get_texttrace()) == 3
        for left, right in zip(a[0].get_texttrace(), b[0].get_texttrace(), strict=True):
            assert left["chars"][0][2] == pytest.approx(right["chars"][0][2], abs=0.05)
