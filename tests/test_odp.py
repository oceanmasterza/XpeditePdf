"""Inspect OpenDocument slide packages and verify both directions with PDFium."""

import io
from contextlib import closing
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image

from core import creation, export
from core.engine import Session
from tests.test_powerpoint import source as make_slides

MIME = b"application/vnd.oasis.opendocument.presentation"
DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
PRES = "{urn:oasis:names:tc:opendocument:xmlns:presentation:1.0}"
TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
LINK = "{http://www.w3.org/1999/xlink}"
MANIFEST = "{urn:oasis:names:tc:opendocument:xmlns:manifest:1.0}"


def send(path, target, first=0, last=5, cancel=None, progress=lambda *_: None):
    with closing(Session(path)) as session:
        return export.execute(
            "export",
            session,
            cancel or Event(),
            progress,
            fmt="odp",
            path=str(target),
            first=first,
            last=last,
        )


def receive(path, target, cancel=None, progress=lambda *_: None):
    return creation.create(target, cancel or Event(), progress, odp=str(path))


def rewrite(path, edit):
    with ZipFile(path) as z:
        files = {name: z.read(name) for name in z.namelist()}
    root = ET.fromstring(files["content.xml"])
    edit(root)
    files["content.xml"] = ET.tostring(root, encoding="utf-8")
    with ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


def test_revised_deck(tmp_path):
    original = tmp_path / "report.pdf"
    make_slides(original)
    before = original.read_bytes()
    deck = tmp_path / "slides.odp"
    assert send(original, deck) == dict(pages=5, pictures=[5])
    assert original.read_bytes() == before
    with ZipFile(deck) as z:
        assert z.namelist()[0] == "mimetype"
        assert z.getinfo("mimetype").compress_type == ZIP_STORED
        assert z.read("mimetype") == MIME
        manifest = ET.fromstring(z.read("META-INF/manifest.xml"))
        types = {
            item.get(MANIFEST + "full-path"): item.get(MANIFEST + "media-type")
            for item in manifest.findall(MANIFEST + "file-entry")
        }
        assert types["/"] == MIME.decode()
        assert types["content.xml"] == types["styles.xml"] == "text/xml"
        root = ET.fromstring(z.read("content.xml"))
        pages = root.find(".//" + OFFICE + "presentation").findall(DRAW + "page")
        assert len(pages) == 5
        for page in pages[:4]:
            for kind in ("text-box", "rect", "line"):
                assert len(page.findall(".//" + DRAW + kind)) == 1
            assert page.find(".//" + DRAW + "image") is None
        assert pages[-1].find(".//" + DRAW + "text-box") is None
        picture = pages[-1].find(".//" + DRAW + "image").get(LINK + "href")
        assert types[picture] == "image/png"
        assert z.read(picture).startswith(b"\x89PNG\r\n\x1a\n")

    def edit(root):
        paragraph = root.find(".//" + DRAW + "text-box/" + TEXT + "p")
        paragraph[:] = []
        paragraph.text = "Edited"

    rewrite(deck, edit)
    before = deck.read_bytes()
    out = tmp_path / "revised.pdf"
    assert receive(deck, out)["count"] == 5
    assert deck.read_bytes() == before
    with closing(pdfium.PdfDocument(out)) as doc:
        assert len(doc) == 5
        for i, label in enumerate(["Edited", "Slide 2", "Slide 3", "Slide 4", ""]):
            with (
                closing(doc[i]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render()) as bitmap,
            ):
                assert page.get_size() == pytest.approx((340, 340), abs=0.01)
                assert text.get_text_range().strip() == label
                rgb = bitmap.to_pil().convert("RGB")
                if i == 4:
                    assert rgb.getpixel((120, 170)) == pytest.approx((0, 255, 0), abs=3)
                    continue
                center = [(55, 125), (215, 55), (285, 215), (125, 285)][i]
                line = [(80, 205), (135, 80), (260, 135), (205, 260)][i]
                assert rgb.getpixel(center) == pytest.approx((255, 0, 0), abs=3)
                assert rgb.getpixel(line) == pytest.approx((0, 0, 255), abs=3)


def test_range_with_editable_picture(source, tmp_path):
    deck = tmp_path / "range.odp"
    assert send(source, deck, first=1, last=2) == dict(pages=1, pictures=[])
    with ZipFile(deck) as z:
        root = ET.fromstring(z.read("content.xml"))
        assert len(root.findall(".//" + DRAW + "image")) == 1
        assert len(root.findall(".//" + DRAW + "text-box")) == 3
    output = tmp_path / "one.pdf"
    assert receive(deck, output)["count"] == 1
    with (
        closing(pdfium.PdfDocument(output)) as doc,
        closing(doc[0]) as page,
        closing(page.get_textpage()) as text,
        closing(page.render()) as bitmap,
    ):
        assert text.get_text_range().splitlines() == [
            "Field report 2",
            "The library is open today.",
            "Please check the invoice number.",
        ]
        assert bitmap.to_pil().convert("RGB").getpixel((100, 320)) == pytest.approx(
            (0, 128, 0), abs=3
        )


def test_covered_text_stays_flat(tmp_path):
    original = tmp_path / "covered.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 48), "Covered")
        page.draw_rect((20, 10, 200, 70), fill=(1, 1, 1))
        doc.save(original)
    deck = tmp_path / "covered.odp"
    assert send(original, deck, last=1) == dict(pages=1, pictures=[1])
    with ZipFile(deck) as z:
        assert all(b"Covered" not in z.read(name) for name in z.namelist())


@pytest.mark.parametrize("hidden", [False, True])
def test_independent_jpeg_and_blank(tmp_path, hidden):
    # This package uses ordinary metric units and no generated shape styles.
    target = tmp_path / "independent.odp"
    photo = io.BytesIO()
    Image.new("RGB", (60, 30), (201, 90, 31)).save(photo, "JPEG")
    manifest = ET.Element(MANIFEST + "manifest", {MANIFEST + "version": "1.3"})
    for name, kind in [
        ("/", MIME.decode()),
        ("styles.xml", "text/xml"),
        ("content.xml", "text/xml"),
        ("Pictures/photo.jpg", "image/jpeg"),
    ]:
        ET.SubElement(
            manifest,
            MANIFEST + "file-entry",
            {MANIFEST + "full-path": name, MANIFEST + "media-type": kind},
        )
    styles = """<office:document-styles office:version="1.3"
        xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
        xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
        xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0">
        <office:automatic-styles><style:page-layout style:name="paper">
          <style:page-layout-properties fo:page-width="12.7cm" fo:page-height="76.2mm"/>
        </style:page-layout></office:automatic-styles>
        <office:master-styles>
          <style:master-page style:name="plain" style:page-layout-name="paper"/>
        </office:master-styles></office:document-styles>"""
    content = """<office:document-content office:version="1.3"
        xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
        xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
        xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"
        xmlns:xlink="http://www.w3.org/1999/xlink">
        <office:body><office:presentation>
          <draw:page draw:master-page-name="plain">
            <draw:frame svg:x="2.54cm" svg:y="1.27cm" svg:width="5.08cm" svg:height="2.54cm">
              <draw:image xlink:href="Pictures/photo.jpg" xlink:type="simple"/>
            </draw:frame>
          </draw:page>
          <draw:page draw:master-page-name="plain"/>
        </office:presentation></office:body></office:document-content>"""
    if hidden:
        master = ET.fromstring(styles)
        layers = ET.Element(DRAW + "layer-set")
        master.find(OFFICE + "master-styles").insert(0, layers)
        ET.SubElement(layers, DRAW + "layer", {DRAW + "name": "private", DRAW + "display": "none"})
        styles = ET.tostring(master)
        slides = ET.fromstring(content)
        slides.find(".//" + DRAW + "frame").set(DRAW + "layer", "private")
        content = ET.tostring(slides)
    with ZipFile(target, "w") as z:
        z.writestr("mimetype", MIME)
        z.writestr("META-INF/manifest.xml", ET.tostring(manifest))
        z.writestr("content.xml", content)
        z.writestr("styles.xml", styles)
        z.writestr("Pictures/photo.jpg", photo.getvalue())
    output = tmp_path / "photo.pdf"
    if hidden:
        with pytest.raises(ValueError):
            receive(target, output)
        assert not output.exists()
        return
    assert receive(target, output)["count"] == 2
    with closing(pdfium.PdfDocument(output)) as doc:
        for i, expected in enumerate([(201, 90, 31), (255, 255, 255)]):
            with closing(doc[i]) as page, closing(page.render()) as bitmap:
                assert page.get_size() == pytest.approx((360, 216), abs=0.01)
                rgb = bitmap.to_pil().convert("RGB")
                assert rgb.getpixel((144, 72)) == pytest.approx(expected, abs=3)
                assert rgb.getpixel((70, 72)) == rgb.getpixel((218, 72)) == (255, 255, 255)


@pytest.mark.parametrize(
    "fault", ["external", "hidden", "missing", "field", "oversize", "script", "truncated", "shape"]
)
def test_refusal(source, tmp_path, fault):
    deck = tmp_path / "input.odp"
    send(source, deck, first=1, last=2)

    def mutate(root):
        page = root.find(".//" + DRAW + "page")
        if fault in ("external", "missing"):
            path = "https://example.invalid/a.png" if fault == "external" else "Pictures/gone.png"
            page.find(".//" + DRAW + "image").set(LINK + "href", path)
        if fault == "hidden":
            page.set(PRES + "visibility", "hidden")
        if fault == "field":
            ET.SubElement(page.find(".//" + TEXT + "p"), TEXT + "page-number")
        if fault == "oversize":
            ET.SubElement(page.find(".//" + TEXT + "p"), TEXT + "s", {TEXT + "c": "10000000"})
        if fault == "script":
            ET.SubElement(ET.SubElement(root, OFFICE + "scripts"), OFFICE + "script")
        if fault == "shape":
            ET.SubElement(page, DRAW + "polygon")

    rewrite(deck, mutate)
    if fault == "truncated":
        deck.write_bytes(deck.read_bytes()[:-32])
    before = deck.read_bytes()
    target = tmp_path / "output.pdf"
    with pytest.raises(ValueError):
        receive(deck, target)
    assert deck.read_bytes() == before
    assert not target.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("direction", ["import", "export"])
@pytest.mark.parametrize("mode", ["occupied", "cancel", "pre_cancel"])
def test_stop(tmp_path, direction, mode):
    path = tmp_path / "original.pdf"
    make_slides(path)
    target = tmp_path / "new.odp"
    if direction == "import":
        send(path, target)
        path, target = target, tmp_path / "new.pdf"
    before = path.read_bytes()
    cancel = Event()
    if mode == "occupied":
        target.write_bytes(b"keep")
    if mode == "pre_cancel":
        cancel.set()

    def stop(n, total):
        if n == total and mode == "cancel":
            cancel.set()

    with pytest.raises(FileExistsError if mode == "occupied" else InterruptedError):
        (send if direction == "export" else receive)(path, target, cancel=cancel, progress=stop)
    assert path.read_bytes() == before
    if mode == "occupied":
        assert target.read_bytes() == b"keep"
    else:
        assert not target.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_packaged_slide_fixture(tmp_path):
    from tests.frozen_ocr import make_odp, verify_slides

    source = tmp_path / "Slides.odp"
    saved = source.with_suffix(".pdf")
    make_odp(source)
    receive(source, saved)
    send(saved, tmp_path / "Roundtrip.odp", last=2)
    verify_slides(tmp_path, "odp")


def group_items(root):
    for page in root.iter(DRAW + "page"):
        if len(page) < 2:
            continue
        children = list(page)
        page[:] = []
        outer = ET.SubElement(page, DRAW + "g", {DRAW + "name": "Plan"})
        inner = ET.SubElement(outer, DRAW + "g")
        inner.extend(children[:-1])
        outer.append(children[-1])


def test_nested_group_renders_like_separate_shapes(tmp_path):
    source, deck = tmp_path / "slides.pdf", tmp_path / "slides.odp"
    make_slides(source)
    send(source, deck)
    before, after = tmp_path / "before.pdf", tmp_path / "after.pdf"
    receive(deck, before)
    rewrite(deck, group_items)
    receive(deck, after)
    with pdf.open(before) as a, pdf.open(after) as b:
        assert len(a) == len(b) == 5
        for original, grouped in zip(a, b, strict=True):
            assert original.get_text() == grouped.get_text()
            assert original.get_pixmap().samples == grouped.get_pixmap().samples


@pytest.mark.parametrize("fault", ["transform", "display", "hidden", "depth", "count", "mixed"])
def test_complex_group_rejected(tmp_path, fault):
    source, deck = tmp_path / "slides.pdf", tmp_path / "slides.odp"
    make_slides(source)
    send(source, deck)

    def edit(root):
        group_items(root)
        group = root.find(".//" + DRAW + "g")
        if fault == "depth":
            for _ in range(17):
                group = ET.SubElement(group, DRAW + "g")
        elif fault == "count":
            for _ in range(2000):
                ET.SubElement(group, DRAW + "g")
        elif fault == "mixed":
            group[0].set(DRAW + "z-index", "2")
        elif fault == "hidden":
            group.set(PRES + "visibility", "hidden")
        elif fault == "display":
            group.set(DRAW + "display", "none")
        else:
            group.set(DRAW + "transform", "rotate(0.2)")

    rewrite(deck, edit)
    target = tmp_path / "result.pdf"
    with pytest.raises(ValueError):
        receive(deck, target)
    assert not target.exists()


def test_group_stacking_is_local(tmp_path):
    from copy import deepcopy

    from core.odp_import import read

    source, deck = tmp_path / "slides.pdf", tmp_path / "slides.odp"
    make_slides(source)
    send(source, deck, last=1)

    def edit(root):
        page = root.find(".//" + DRAW + "page")
        frame = page.find(DRAW + "frame")
        page[:] = []
        for index in (2, 1):
            group = ET.SubElement(page, DRAW + "g", {DRAW + "z-index": str(index)})
            for level in (8, 4):
                shape = deepcopy(frame)
                shape.set(DRAW + "z-index", str(level))
                p = shape.find(DRAW + "text-box/" + TEXT + "p")
                p[:] = []
                p.text = f"{index}-{level}"
                group.append(shape)

    rewrite(deck, edit)
    model = read(deck.read_bytes(), Event())
    assert [shape.text for shape in model.slides[0].shapes] == ["1-4", "1-8", "2-4", "2-8"]


@pytest.mark.parametrize(
    "fault", ["", "path", "mirror", "formula", "extra", "auto", "round", "shadow"]
)
def test_impress_rectangle_template(tmp_path, fault):
    from core.odp_import import STYLE, SVG

    source, deck = tmp_path / "slides.pdf", tmp_path / "slides.odp"
    make_slides(source)
    send(source, deck, last=1)

    def edit(root):
        rect = root.find(".//" + DRAW + "rect")
        rect.tag = DRAW + "custom-shape"
        geo = ET.SubElement(
            rect,
            DRAW + "enhanced-geometry",
            {
                DRAW + "type": "ooxml-rect",
                DRAW + "mirror-horizontal": "false",
                DRAW + "mirror-vertical": "false",
                DRAW + "glue-points": "?f0 0 0 ?f1 ?f0 ?f2 ?f3 ?f1",
                DRAW + "text-areas": "0 0 ?f3 ?f2",
                DRAW + "enhanced-path": "M 0 0 L ?f3 0 ?f3 ?f2 0 ?f2 Z N",
                SVG + "viewBox": "0 0 0 0",
            },
        )
        for i, expr in enumerate(("logwidth/2", "logheight/2", "logheight", "logwidth")):
            ET.SubElement(geo, DRAW + "equation", {DRAW + "name": f"f{i}", DRAW + "formula": expr})
        if fault == "path":
            geo.set(DRAW + "enhanced-path", "M 0 0 L ?f3 0 0 ?f2 Z N")
        if fault == "mirror":
            geo.set(DRAW + "mirror-vertical", "true")
        if fault == "formula":
            geo[-1].set(DRAW + "formula", "logwidth/3")
        if fault == "extra":
            ET.SubElement(geo, DRAW + "handle")
        if fault == "round":
            rect.set(DRAW + "corner-radius", "10pt")
        if fault in ("auto", "shadow"):
            name = rect.get(DRAW + "style-name")
            style = next(n for n in root.iter(STYLE + "style") if n.get(STYLE + "name") == name)
            prop = style.find(STYLE + "graphic-properties")
            if fault == "auto":
                prop.set(DRAW + "auto-grow-height", "true")
            else:
                prop.set(DRAW + "shadow", "visible")

    rewrite(deck, edit)
    dest = tmp_path / "out.pdf"
    if fault:
        with pytest.raises(ValueError):
            receive(deck, dest)
        assert not dest.exists()
    else:
        assert receive(deck, dest)["count"] == 1
