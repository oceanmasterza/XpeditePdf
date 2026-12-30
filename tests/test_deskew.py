"""Independent direction, fit and sample checks on synthetic scan pages."""

from contextlib import closing
from io import BytesIO
from math import cos, radians, sin
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core import creation, deskew
from core.engine import Session

MARKS = ((0, 0, "red"), (616, 0, "blue"), (0, 376, "lime"), (616, 376, "magenta"))


def scan():
    image = Image.new("RGB", (640, 400), "white")
    draw = ImageDraw.Draw(image)
    for x, y, color in MARKS:
        draw.rectangle((x, y, x + 23, y + 23), fill=color)
    draw.line((70, 169, 570, 195), fill="black", width=4)
    return image


def source(path, rotation=0, alter=None):
    buf = BytesIO()
    scan().save(buf, format="PNG")
    with pdf.open() as doc:
        page = doc.new_page(width=320, height=200)
        image = page.insert_image(page.rect, stream=buf.getvalue())
        page.set_rotation(rotation)
        # Deliberately share both the scan and its indirect Contents array.
        body = page.get_contents()[0]
        array = doc.get_new_xref()
        doc.update_object(array, f"[{body} 0 R]")
        doc.xref_set_key(page.xref, "Contents", f"{array} 0 R")
        second = doc.new_page(width=320, height=200)
        for key in ("Resources", "Contents"):
            doc.xref_set_key(second.xref, key, doc.xref_get_key(doc.page_xref(0), key)[1])
        if alter:
            alter(doc, doc[0], image, body)
        doc.save(path, garbage=1)
    return path


def raster(path, index):
    with (
        closing(pdfium.PdfDocument(path)) as doc,
        closing(doc[index]) as page,
        closing(page.render(scale=3)) as pixels,
    ):
        return pixels.to_pil().convert("RGB")


def assert_markers(pixels, rotation, angle):
    """Compute independently in top-left display coordinates, using the four corners."""
    w, h = (200, 320) if rotation % 180 else (320, 200)
    assert pixels.size == (w * 3, h * 3)
    theta = radians(angle / 100)
    a, b = cos(theta), sin(theta)
    fit = min((w - 0.5) / (w * a + h * abs(b)), (h - 0.5) / (h * a + w * abs(b)))
    for left, top, color in MARKS:
        x, y = left / 2 + 6 - 160, top / 2 + 6 - 100
        for _ in range(rotation // 90):
            x, y = -y, x
        u, v = w / 2 + fit * (a * x - b * y), h / 2 + fit * (b * x + a * y)
        # PDFium's tilted-image interpolation can quantise a solid 255 to
        # 253. The raw and decoded source bytes are compared exactly below.
        expected = Image.new("RGB", (1, 1), color).getpixel((0, 0))
        assert pixels.getpixel((round(u * 3), round(v * 3))) == pytest.approx(expected, abs=3)
    for x, y in ((0, 0), (0, h * 3 - 1), (w * 3 - 1, 0), (w * 3 - 1, h * 3 - 1)):
        assert pixels.getpixel((x, y)) == (255, 255, 255)


def image_ref(page):
    objects = page["/Resources"]["/XObject"]
    (name,) = objects.keys()
    return objects.raw_get(name)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("angle", [-300, 300])
def test_wrap_without_resampling_or_touching_shared_page(tmp_path, rotation, angle):
    original = source(tmp_path / "original.pdf", rotation)
    before = original.read_bytes()
    out = tmp_path / "result.pdf"
    with closing(Session(original)) as session:
        deskew.check(session.doc[0], Event())
        assert not session.doc.is_dirty
        session.edit("deskew", 0, Event(), None, clockwise=angle)
        session.save(out, Event())

    assert_markers(raster(out, 0), rotation, angle)
    assert raster(out, 1).tobytes() == raster(original, 1).tobytes()
    with (
        closing(PdfReader(original, strict=True)) as old,
        closing(PdfReader(out, strict=True)) as new,
    ):
        page = new.pages[0]
        assert page.rotation == rotation
        assert tuple(page.mediabox) == tuple(page.cropbox) == (0, 0, 320, 200)
        start, body, end = page["/Contents"]
        expected_head, expected_tail = deskew.streams(320, 200, angle)
        assert start.get_object().get_data() == expected_head
        assert end.get_object().get_data() == expected_tail
        previous = old.pages[0]["/Contents"][0]
        assert body.idnum == previous.idnum == new.pages[1]["/Contents"][0].idnum
        assert body.get_object()._data == previous.get_object()._data
        image = image_ref(page)
        original_image = image_ref(old.pages[0])
        assert image.idnum == original_image.idnum == image_ref(new.pages[1]).idnum
        assert image.get_object()._data == original_image.get_object()._data
        assert image.get_object().get_data() == scan().tobytes()
    assert original.read_bytes() == before


def test_reportlab_scan_including_inert_text_setup(tmp_path):
    path = tmp_path / "report.pdf"
    writer = Canvas(str(path), pagesize=(320, 200), invariant=True)
    writer.drawImage(ImageReader(scan()), 0, 0, 320, 200)
    writer.save()
    out = tmp_path / "copy.pdf"
    with closing(Session(path)) as session:
        session.edit("deskew", 0, Event(), None, clockwise=-300)
        session.save(out, Event())
    assert_markers(raster(out, 0), 0, -300)
    # The line was tilted clockwise by ~3 degrees. Its black pixels should
    # now span a narrow horizontal band across the page.
    middle = raster(out, 0).crop((150, 180, 810, 390))
    x0, y0, x1, y1 = middle.convert("L").point(lambda p: 255 if p < 90 else 0).getbbox()
    assert x1 - x0 > 600 and y1 - y0 <= 9


@pytest.mark.parametrize("kind", ["jpeg", "tiff", "gray"])
def test_own_rotated_scan_copies_keep_encoded_stream(tmp_path, kind):
    image = scan()
    if kind == "gray":
        image = image.convert("L")
    sample = tmp_path / ("scan.png" if kind == "gray" else f"scan.{kind}")
    exif = Image.Exif()
    if kind == "jpeg":
        exif[274] = 6
    image.save(sample, dpi=(144, 144), exif=exif)
    source_path, out = tmp_path / "source.pdf", tmp_path / "corrected.pdf"
    creation.create(source_path, Event(), lambda *_: None, images=[str(sample)])
    with closing(Session(source_path)) as session:
        session.edit("rotate", 0, Event(), None, angle=270)
        session.edit("deskew", 0, Event(), None, clockwise=250)
        session.save(out, Event())
    with (
        closing(PdfReader(source_path, strict=True)) as old,
        closing(PdfReader(out, strict=True)) as new,
    ):
        assert new.pages[0].rotation == 270
        original = image_ref(old.pages[0]).get_object()._data
        assert image_ref(new.pages[0]).get_object()._data == original
        if kind == "jpeg":
            assert original == sample.read_bytes()
            assert raster(out, 0).size == (960, 600)
        else:
            assert raster(out, 0).size == (600, 960)


@pytest.mark.parametrize("size", [(12, 14_400), (14_400, 12), (595.2756, 841.8898)])
@pytest.mark.parametrize("angle", [-500, -1, 1, 500])
def test_all_source_corners_inside_paper_at_limits(size, angle):
    w, h = size
    header, footer = deskew.streams(w, h, angle)
    assert header.startswith(b"q\n") and header.endswith(b" cm\n") and footer == b"\nQ\n"
    a, b, c, d, e, f = map(float, header.split()[1:-1])
    assert a == d and b == -c and b * angle < 0
    for x, y in ((0, 0), (w, 0), (0, h), (w, h)):
        assert 0.249 < a * x + c * y + e < w - 0.249
        assert 0.249 < b * x + d * y + f < h - 0.249


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "rotate"},
        {"page": False},
        {"page": -1},
        {"extra": 1},
        *({"clockwise": x} for x in (0, 501, -501, True, 1.0, "1", None)),
    ],
)
def test_replay_rejects_ambiguous_commands(bad):
    with pytest.raises(ValueError):
        deskew.validate(dict(kind="deskew", page=0, clockwise=-1) | bad)


@pytest.mark.parametrize(
    "case",
    [
        "crop",
        "offset",
        "unit",
        "hidden",
        "clip",
        "ocr",
        "extra",
        "inset",
        "skew",
        "annot",
        "link",
        "form",
        "signature",
        "layer",
        "alternate",
        "mask",
        "action",
        "big",
        "external",
        "custom",
        "rotation",
        "empty",
        "profile",
        "alternate_ink",
        "default_ink",
        "alias",
        "xobject",
        "inherited_crop",
        "inherited_rotation",
        "marked",
        "same_stream_text",
    ],
)
def test_unsupported_page_never_mutated(tmp_path, case):
    def alter(doc, page, image, body):
        program = doc.xref_stream(body)
        replacements = {
            "hidden": b"321 0 0 200 -1 0",
            "inset": b"319 0 0 200 0 0",
            "skew": b"319 0 1 200 0 0",
        }
        if case in replacements:
            doc.update_stream(body, program.replace(b"320 0 0 200 0 0", replacements[case]))
        elif case == "clip":
            doc.update_stream(body, b"10 0 310 200 re W n\n" + program)
        elif case == "marked":
            doc.update_stream(body, b"/Artifact BMC\n" + program + b"EMC")
        elif case == "same_stream_text":
            doc.update_stream(body, program + b"\nBT 3 Tr (Secret) Tj ET")
        elif case.startswith("inherited"):
            parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
            if case == "inherited_crop":
                doc.xref_set_key(parent, "CropBox", "[1 1 319 199]")
            else:
                doc.xref_set_key(parent, "Rotate", "17")
        elif case == "ocr":
            page.insert_text((45, 64), "Secret", render_mode=3)
        elif case == "extra":
            doc.update_stream(body, program * 2)
        elif case == "annot":
            page.add_text_annot((30, 30), "Note")
        elif case in ("profile", "alternate_ink"):
            color = int(doc.xref_get_key(image, "ColorSpace")[1].split()[0])
            profile = int(doc.xref_object(color).split()[2])
            if case == "profile":
                doc.update_stream(profile, b"\0" * 256)
            else:
                doc.xref_set_key(profile, "Alternate", "/DeviceGray")
        elif case == "default_ink":
            resource = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
            doc.xref_set_key(resource, "ColorSpace", "<< /DefaultRGB /DeviceGray >>")
        elif case == "link":
            doc[1].insert_link(
                dict(
                    kind=pdf.LINK_GOTO,
                    page=0,
                    to=pdf.Point(5, 5),
                    **{"from": pdf.Rect(1, 1, 10, 10)},
                )
            )
        else:
            root = doc.pdf_catalog()
            doc.xref_set_key(
                *{
                    "crop": (page.xref, "CropBox", "[0 0 319 200]"),
                    "offset": (page.xref, "MediaBox", "[5 0 325 200]"),
                    "unit": (page.xref, "UserUnit", "2"),
                    "custom": (page.xref, "ArtBox", "[0 0 310 200]"),
                    "rotation": (page.xref, "Rotate", "9"),
                    "empty": (page.xref, "Contents", "[]"),
                    "form": (root, "AcroForm", "<< /Fields [] >>"),
                    "signature": (root, "Perms", "<< /DocMDP << >> >>"),
                    "layer": (root, "OCProperties", "<< /OCGs [] >>"),
                    "action": (doc.page_xref(1), "AA", "<< >>"),
                    "alternate": (image, "Alternates", "[]"),
                    "mask": (image, "Mask", "[0 0 0 0 0 0]"),
                    "big": (image, "Width", "40000"),
                    "external": (body, "F", "(unused)"),
                    "alias": (image, "ColorSpace", "/LocalInk"),
                    "xobject": (image, "Subtype", "/Form"),
                }[case]
            )

    path = source(tmp_path / "scan.pdf", alter=alter)
    with pdf.open(path) as doc:
        page = doc[0]
        size = doc.xref_length()
        with pytest.raises(ValueError):
            deskew.apply(page, dict(kind="deskew", page=0, clockwise=100), Event())
        assert not doc.is_dirty and doc.xref_length() == size


@pytest.mark.parametrize("cancel", [False, True])
def test_failed_postcondition_discards_only_candidate(tmp_path, monkeypatch, cancel):
    path = source(tmp_path / "scan.pdf")
    original = path.read_bytes()
    event = Event()
    placement = deskew._placement
    seen = []

    def fail_after_write(page, image):
        result = placement(page, image)
        seen.append(len(page.get_contents()))
        if len(seen) == 2:
            if cancel:
                event.set()
            else:
                result.e += 1
        return result

    with closing(Session(path)) as session:
        session.edit("rotate", 0, event, None, angle=90)
        doc, state = session.doc, session.state()
        with monkeypatch.context() as patch:
            patch.setattr(deskew, "_placement", fail_after_write)
            with pytest.raises(InterruptedError if cancel else ValueError):
                session.edit("deskew", 0, event, None, clockwise=100)
        assert seen == [1, 3]
        assert session.doc is doc and session.state() == state
        assert len(doc[0].get_contents()) == 1 and doc[0].rotation == 90
        event.clear()
        session.edit("deskew", 0, event, None, clockwise=-100)
        assert len(session.doc[0].get_contents()) == 3
        with pytest.raises(ValueError):
            session.edit("deskew", 0, event, None, clockwise=-200)
        session.edit("undo", 0, event, None)
        assert len(session.doc[0].get_contents()) == 1
        session.edit("redo", 0, event, None)
        assert len(session.doc[0].get_contents()) == 3
    assert path.read_bytes() == original
