"""Independent pypdf and PDFium checks of blank PDFs and image imports."""

from io import BytesIO
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops, ImageDraw
from pypdf import PdfReader

from benchmarks.photos import generate
from core.creation import create

T = Image.Transpose
ORIENT = {
    2: T.FLIP_LEFT_RIGHT,
    3: T.ROTATE_180,
    4: T.FLIP_TOP_BOTTOM,
    5: T.TRANSPOSE,
    6: T.ROTATE_270,
    7: T.TRANSVERSE,
    8: T.ROTATE_90,
}


def publish(path, count, **kwargs):
    progress = []
    result = create(path, Event(), lambda n, total: progress.append((n, total)), **kwargs)
    assert result == {"path": str(path), "count": count}
    assert progress[0] == (0, count) and progress[-1] == (count, count)
    reader = PdfReader(path, strict=True)
    assert len(reader.pages) == count
    return reader


def page_size(page, rendered_page, size):
    for box in (page.mediabox, page.cropbox):
        assert tuple(map(float, box)) == pytest.approx((0, 0, *size), abs=0.001)
    assert rendered_page.get_size() == pytest.approx(size, abs=0.001)


@pytest.mark.parametrize("width,height,count", [(612, 792, 1), (841.89, 595.28, 3)])
def test_blank_geometry(tmp_path, width, height, count):
    path = tmp_path / "Blank stationery.pdf"
    reader = publish(path, count, blank=dict(width=width, height=height, count=count))
    with pdfium.PdfDocument(path) as doc:
        assert len(doc) == count
        for parsed, page in zip(reader.pages, doc, strict=True):
            page_size(parsed, page, (width, height))
            assert not parsed.extract_text()
            assert not parsed.get("/Resources", {}).get("/XObject")
            assert not list(page.get_objects())
            assert page.render(scale=1).to_pil().convert("L").getextrema() == (255, 255)


def image_object(page):
    # Follow the invoked resource, rather than an unused entry in the dictionary.
    (resource,) = [args[0] for args, op in page.get_contents().operations if op == b"Do"]
    image = page["/Resources"]["/XObject"][resource]
    assert image["/Subtype"] == "/Image"
    return image


def verify(page, rendered_page, source, dpi):
    image = image_object(page)
    with Image.open(source) as original:
        code = original.getexif().get(274, 1)
        decoded = original.convert("RGBA")
        upright = decoded if code == 1 else decoded.transpose(ORIENT[code])
        if original.format == "JPEG":
            assert image["/Filter"] == "/DCTDecode"
            assert image.get_data() == source.read_bytes()
        if "A" in original.getbands() or "transparency" in original.info:
            mask = image["/SMask"]
            assert mask["/ColorSpace"] == "/DeviceGray"
            assert (mask["/Width"], mask["/Height"]) == upright.size
            alpha = mask.get_data()
            if mask["/Filter"] == "/CCITTFaxDecode":
                # pypdf returns a TIFF container for a bilevel fax stream.
                with Image.open(BytesIO(alpha), formats=["TIFF"]) as bilevel:
                    alpha = bilevel.convert("L").tobytes()
            assert alpha == upright.getchannel("A").tobytes()
    expected = Image.alpha_composite(Image.new("RGBA", upright.size, "white"), upright)
    if isinstance(dpi, tuple):
        # Non-square pixels cannot map one-to-one to a square-pixel renderer.
        # Verify the physical dimensions and sample the distinct colour areas.
        x, y = dpi
        page_size(page, rendered_page, (upright.width * 72 / x, upright.height * 72 / y))
        actual = rendered_page.render(scale=4).to_pil().convert("RGB")
        for u, v in ((0.1, 0.1), (0.9, 0.1), (0.1, 0.9), (0.9, 0.9), (0.4, 0.7)):
            color = actual.getpixel((int(actual.width * u), int(actual.height * v)))
            reference = expected.getpixel((int(upright.width * u), int(upright.height * v)))
            assert color == pytest.approx(reference[:3], abs=1)
        return
    size = (upright.width * 72 / dpi, upright.height * 72 / dpi)
    page_size(page, rendered_page, size)
    actual = rendered_page.render(scale=dpi / 72).to_pil().convert("RGB")
    assert actual.size == upright.size
    delta = ImageChops.difference(expected.convert("RGB"), actual)
    # JPEG bytes pass through losslessly. White compositing of 8-bit soft
    # masks can round a channel differently by one level in PDFium.
    tolerance = 1 if "/SMask" in image else 0
    assert max(high for low, high in delta.getextrema()) <= tolerance


def roundtrip(path, sources):
    original = {source: source.read_bytes() for source, _ in sources}
    reader = publish(path, len(sources), images=[str(source) for source, _ in sources])
    with pdfium.PdfDocument(path) as document:
        assert len(document) == len(sources)
        for i, (source, dpi) in enumerate(sources):
            verify(reader.pages[i], document[i], source, dpi)
    assert all(source.read_bytes() == data for source, data in original.items())
    return reader


def test_postcards_preserve_order_and_duplicate_pages(tmp_path):
    coast, mountain = generate(tmp_path)
    with Image.open(coast) as jpg, Image.open(mountain) as png:
        assert jpg.size == png.size == (720, 1080)
        assert jpg.getexif()[274] == 6 and jpg.info["dpi"] == (180, 180)
        assert png.info["dpi"] == pytest.approx((144, 144), abs=0.013)
        assert set(png.getchannel("A").get_flattened_data()) == {0, 80, 255}
    duplicate = tmp_path / "Harbour.jpg"
    duplicate.write_bytes(coast.read_bytes())
    pages = [(mountain, 144), (coast, 180), (mountain, 144), (duplicate, 180)]
    reader = roundtrip(tmp_path / "Voyage.pdf", pages)
    assert len({page.indirect_reference.idnum for page in reader.pages}) == 4
    ids = [image_object(page).indirect_reference.idnum for page in reader.pages]
    assert len(set(ids)) == 2 and ids == ids[:2] * 2


def pattern(path, orientation=None, dpi=None, **metadata):
    # Different corner colours, widths and opacity make flips observable.
    image = Image.new("RGB" if path.suffix == ".jpg" else "RGBA", (240, 144), "#b04127")
    draw = ImageDraw.Draw(image)
    draw.rectangle((75, 0, 239, 89), fill="#005aa4")
    draw.rectangle((0, 90, 120, 143), fill="#efb941")
    draw.rectangle((121, 90, 239, 143), fill="#006544")
    if image.mode == "RGBA":
        draw.rectangle((14, 10, 48, 70), fill=(0, 0, 0, 0))
        draw.rectangle((127, 33, 202, 134), fill=(190, 71, 91, 128))
    options = dict(quality=95, subsampling=0)
    if orientation:
        tags = Image.Exif()
        tags[274] = orientation
        for name, value in metadata.items():
            tags[{"x": 282, "y": 283, "unit": 296}[name]] = value
        options["exif"] = tags
    if dpi:
        options["dpi"] = dpi
    image.save(path, **options)
    return path


@pytest.mark.parametrize("suffix", [".jpg", ".png"])
@pytest.mark.parametrize("orientation", range(1, 9))
def test_all_exif_orientations(tmp_path, orientation, suffix):
    source = pattern(tmp_path / ("oriented" + suffix), orientation, (192, 192))
    roundtrip(tmp_path / "orientation.pdf", [(source, 192)])


@pytest.mark.parametrize(
    "suffix,mode,background,detail",
    [
        (".jpg", "L", 15, 100),
        (".png", "1", 0, 1),
        (".png", "L", 64, 190),
        (".png", "LA", (21, 0), (184, 96)),
        (".png", "P", 0, 1),
        (".png", "RGB", (28, 45, 33), (171, 123, 128)),
    ],
)
def test_greyscale_and_png_transparency(tmp_path, suffix, mode, background, detail):
    source = tmp_path / ("swatch" + suffix)
    image = Image.new(mode, (96, 144), background)
    image.paste(detail, (4, 21, 63, 139))
    exif = Image.Exif()
    exif[274] = 7
    options = {}
    if mode == "P":
        image.putpalette([128, 0, 32, 255, 32, 80])
        options["transparency"] = bytes([80, 0])
    elif suffix == ".png" and mode in ("L", "RGB"):
        options["transparency"] = detail
    image.save(source, dpi=(144, 144), exif=exif, **options)
    roundtrip(tmp_path / "swatch.pdf", [(source, 144)])


@pytest.mark.parametrize("suffix", [".jpg", ".png"])
@pytest.mark.parametrize("orientation", [None, 6])
def test_missing_dpi_uses_96_even_with_orientation(tmp_path, suffix, orientation):
    source = pattern(tmp_path / ("no resolution" + suffix), orientation)
    roundtrip(tmp_path / "fallback.pdf", [(source, 96)])


@pytest.mark.parametrize("suffix", [".jpg", ".png"])
def test_anisotropic_rotated_page(tmp_path, suffix):
    source = pattern(tmp_path / ("two axes" + suffix), 6, (180, 120))
    roundtrip(tmp_path / "asymmetric.pdf", [(source, (120, 180))])


@pytest.mark.parametrize("unit,dpi", [(1, 96), (2, (120, 180)), (3, (120 * 2.54, 180 * 2.54))])
def test_jpeg_with_exif_resolution_and_no_jfif_units(tmp_path, unit, dpi):
    source = pattern(tmp_path / "EXIF.jpg", 6, x=180, y=120, unit=unit)
    roundtrip(tmp_path / "EXIF.pdf", [(source, dpi)])


@pytest.mark.parametrize("unit,scale", [(1, 1), (2, 2.54)])
def test_jfif_physical_density_precedes_conflicting_exif(tmp_path, unit, scale):
    source = pattern(tmp_path / "JFIF.jpg", 6, (180, 120), x=72, y=72, unit=2)
    if unit == 2:
        # Pillow emits inch units in APP0. Change only the density unit to cm.
        data = bytearray(source.read_bytes())
        assert data[6:11] == b"JFIF\x00" and data[13] == 1
        data[13] = 2
        source.write_bytes(data)
    roundtrip(tmp_path / "JFIF.pdf", [(source, (120 * scale, 180 * scale))])
