"""Check tiled TIFF imports and PNG covers against their source pixels."""

from io import BytesIO
from random import Random
from struct import pack

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageCms
from pypdf import PdfReader

from tests.test_tiff_import import ROTATIONS, create_and_open
from tests.tile_samples import tiled


def pattern(mode, size, seed):
    # Unrelated neighbours expose a shifted scan line, swapped channels or
    # padding leaking into either adjoining tile, even in a one-pixel corner.
    width, height = size
    stride = {"1": (width + 7) // 8, "L": width, "RGB": width * 3}[mode]
    return Image.frombytes(mode, size, Random(seed).randbytes(stride * height))


def check_pages(tmp_path, inputs, expected, *, scale=1):
    # create_and_open checks progress, original bytes and distinct page objects.
    out, parsed = create_and_open(tmp_path, inputs, len(expected))
    with pdfium.PdfDocument(out) as document:
        assert len(document) == len(expected)
        for index, image in enumerate(expected):
            want = image.convert("RGB")
            page = document[index]
            assert page.get_size() == pytest.approx((want.width / scale, want.height / scale))
            embedded = parsed.pages[index].images[0].image.convert("RGB")
            rendered = page.render(scale=scale).to_pil().convert("RGB")
            for actual in (embedded, rendered):
                assert actual.size == want.size, index
                assert actual.tobytes() == want.tobytes(), index


@pytest.mark.parametrize(
    "mode,codec,white_zero,predictor",
    [
        ("1", "raw", True, 1),
        ("1", "packbits", False, 1),
        ("1", "tiff_deflate", True, 1),
        ("1", "tiff_lzw", False, 1),
        ("1", "group4", True, 1),
        ("1", "group4", False, 1),
        ("L", "raw", False, 1),
        ("L", "packbits", True, 1),
        ("L", "tiff_deflate", True, 2),
        ("L", "tiff_lzw", True, 2),
        ("RGB", "raw", False, 1),
        ("RGB", "packbits", False, 1),
        ("RGB", "tiff_deflate", False, 1),
        ("RGB", "tiff_adobe_deflate", False, 2),
        ("RGB", "tiff_lzw", False, 2),
    ],
)
def test_tiled_orientations_and_partial_edges(tmp_path, mode, codec, white_zero, predictor):
    inputs, expected = [], []
    for orientation, transform in enumerate(ROTATIONS, 1):
        # Every sheet uses three tile columns and three rows. The last
        # column and row vary from one visible pixel to wider strips.
        source = pattern(mode, (63 + 2 * orientation, 31 + 2 * orientation), orientation)
        path = tmp_path / f"Sheet {orientation}.TiFf"
        endian = ">" if orientation % 2 else "<"
        path.write_bytes(
            tiled(
                source,
                codec=codec,
                orientation=orientation,
                dpi=(144, 144),
                endian=endian,
                white_zero=white_zero,
                predictor=predictor,
            )
        )
        with Image.open(path) as probe:
            tags = probe.tag_v2
            assert (tags[322], tags[323]) == (32, 16)
            assert len(tags[324]) == len(tags[325]) == 9 and 273 not in tags
            assert tags.get(317, 1) == predictor
            assert tags[262] == (2 if mode == "RGB" else int(not white_zero))
            assert tags.get(274, 1) == orientation
        inputs.append(path)
        expected.append(source.transpose(transform) if transform is not None else source)
    check_pages(tmp_path, inputs, expected, scale=2)


def test_mixed_tiled_frames_and_repeated_input(tmp_path):
    cover, scan, end = tmp_path / "Cover.png", tmp_path / "Maps.tif", tmp_path / "End.tif"
    first = pattern("RGB", (42, 58), 1)
    last = pattern("L", (55, 47), 2)
    first.save(cover, dpi=(72, 72))
    last.save(end, compression="packbits", dpi=(72, 72))
    # First sheet fits within a single padded tile, second fills exactly
    # four tiles and the last requires partial tiles on both edges.
    frames = [
        pattern("RGB", (13, 21), 3),
        pattern("L", (32, 64), 4),
        pattern("1", (49, 37), 5),
    ]
    scan.write_bytes(tiled(frames, tile=(16, 32), codec="tiff_deflate", orientation=6))
    upright = [frame.transpose(Image.Transpose.ROTATE_270) for frame in frames]
    check_pages(tmp_path, [cover, scan, end, scan], [first, *upright, last, *upright])


@pytest.mark.parametrize("size", [(7, 13), (32, 16), (1, 1), (1, 65), (64, 1)])
def test_small_full_and_thin_tiled_pages(tmp_path, size):
    # A one-pixel edge at 72 dpi must survive the intermediate PDF, even
    # when its default resolution would put that edge below one point.
    inputs, expected = [], []
    for mode in ("1", "L", "RGB"):
        source = pattern(mode, size, 3)
        path = tmp_path / f"Thin {mode}.tif"
        path.write_bytes(tiled(source, orientation=7))
        inputs.append(path)
        expected.append(source.transpose(Image.Transpose.TRANSVERSE))
    check_pages(tmp_path, inputs, expected)


@pytest.mark.parametrize("orientation", [1, 6])
def test_anisotropic_tiled_scan(tmp_path, orientation):
    source = pattern("RGB", (111, 55), 23)
    path = tmp_path / "Non-square pixels.tif"
    path.write_bytes(tiled(source, orientation=orientation, dpi=(144, 72), codec="tiff_lzw"))
    out, parsed = create_and_open(tmp_path, [path], 1)
    upright = source if orientation == 1 else source.transpose(Image.Transpose.ROTATE_270)
    embedded = parsed.pages[0].images[0].image.convert("RGB")
    assert embedded.size == upright.size and embedded.tobytes() == upright.tobytes()
    # At 144 dpi each source row should be duplicated, not interpolated.
    # The quarter-turn moves that doubling to the horizontal axis.
    size = (111, 110) if orientation == 1 else (110, 111)
    expected = upright.resize(size, Image.Resampling.NEAREST)
    with pdfium.PdfDocument(out) as document:
        page = document[0]
        assert page.get_size() == pytest.approx((size[0] / 2, size[1] / 2))
        image = page.render(scale=2, no_smoothimage=True).to_pil().convert("RGB")
        assert image.size == size and image.tobytes() == expected.tobytes()


def test_unprofiled_palette_png(tmp_path):
    path = tmp_path / "Palette.png"
    source = Image.frombytes("P", (64, 64), bytes(range(256)) * 16)
    source.putpalette(Random(13).randbytes(768))
    source.save(path, dpi=(72, 72))
    check_pages(tmp_path, [path], [source])


@pytest.mark.parametrize("mode", ["RGB", "L"])
def test_unprofiled_png_rotations_keep_samples(tmp_path, mode):
    # A synthetic ICC profile can shift even 8-bit RGB values at 1:1 scale.
    # Compare against samples before the PNG was written, for every transform.
    source = pattern(mode, (92, 109), 1)
    inputs, expected = [], []
    for orientation, transform in enumerate(ROTATIONS, 1):
        path = tmp_path / f"Cover {orientation}.png"
        exif = Image.Exif()
        exif[274] = orientation
        source.save(path, dpi=(72, 72), exif=exif)
        inputs.append(path)
        expected.append(source.transpose(transform) if transform is not None else source)
    check_pages(tmp_path, inputs, expected)


def gray_profile():
    # LittleCMS via Pillow cannot create a greyscale profile. Use the pinned
    # converter's greyscale profile with a distinct ICC creation timestamp
    # so losing it and substituting the converter default fails this check.
    buf = BytesIO()
    Image.new("L", (8, 8)).save(buf, format="PNG")
    with pdf.open(stream=buf.getvalue()) as image:
        sample = PdfReader(BytesIO(image.convert_to_pdf()), strict=True)
    cs = sample.pages[0].images[0].indirect_reference.get_object()["/ColorSpace"]
    data = cs[1].get_object().get_data()
    assert data[16:20] == b"GRAY"
    return data[:24] + pack(">6H", 2026, 1, 2, 3, 4, 5) + data[36:]


@pytest.mark.parametrize("mode", ["RGB", "L", "1"])
@pytest.mark.parametrize("orientation", [1, 6])
def test_profiled_png_retains_original_icc(tmp_path, mode, orientation):
    source = pattern(mode, (92, 109), 1)
    path = tmp_path / "Profiled cover.png"
    profile = (
        gray_profile()
        if mode in ("L", "1")
        else ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    )
    exif = Image.Exif()
    exif[274] = orientation
    source.save(path, dpi=(72, 72), icc_profile=profile, exif=exif)
    out, parsed = create_and_open(tmp_path, [path], 1)
    image = parsed.pages[0].images[0]
    color = image.indirect_reference.get_object()["/ColorSpace"]
    assert color[0] == "/ICCBased"
    assert color[1].get_object()["/N"] == len(source.getbands())
    assert color[1].get_object().get_data() == profile
    upright = source if orientation == 1 else source.transpose(Image.Transpose.ROTATE_270)
    assert image.image.convert("RGB").tobytes() == upright.convert("RGB").tobytes()
    with pdfium.PdfDocument(out) as document:
        assert document[0].get_size() == upright.size
