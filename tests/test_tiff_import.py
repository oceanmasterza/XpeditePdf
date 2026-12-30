"""Check physical page geometry and orientation independently of TIFF decoding."""

from contextlib import contextmanager
from io import BytesIO
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops, TiffImagePlugin
from pypdf import PdfReader

from core.creation import create

T = Image.Transpose
ROTATIONS = (
    None,
    T.FLIP_LEFT_RIGHT,
    T.ROTATE_180,
    T.FLIP_TOP_BOTTOM,
    T.TRANSPOSE,
    T.ROTATE_270,
    T.TRANSVERSE,
    T.ROTATE_90,
)


@contextmanager
def writing(path):
    with path.open("x+b") as stream:
        writer = TiffImagePlugin.AppendingTiffWriter(stream)
        try:
            yield writer
        finally:
            BytesIO.close(writer)


def card(i):
    w, h = 120 + 24 * i, 96 + 12 * i
    im = Image.new("RGB", (w, h), "white")
    im.paste("#2938f0", (0, 0, w // 2, h // 2))
    im.paste("#ce2920", (0, h // 2, w // 2, h))
    im.paste("#3b777a", (w // 2, h // 2, w, h))
    im.paste("black", (w - 10 - i, 2, w - 3, h // 2))
    return im


def create_and_open(tmp_path, inputs, count):
    out = tmp_path / "Scans.pdf"
    original = {p: p.read_bytes() for p in inputs}
    progress = []
    result = create(out, Event(), lambda n, total: progress.append((n, total)), images=inputs)
    assert result == {"path": str(out), "count": count}
    assert progress == [(i, count) for i in range(count + 1)]
    assert all(p.read_bytes() == blob for p, blob in original.items())
    parsed = PdfReader(out, strict=True)
    assert len(parsed.pages) == count
    assert len({page.indirect_reference.idnum for page in parsed.pages}) == count
    return out, parsed


@pytest.mark.parametrize("compression", ["raw", "tiff_deflate", "tiff_lzw", "packbits", "group4"])
def test_all_orientation_tags_and_codecs(tmp_path, compression):
    source = tmp_path / "scans.TiFf"
    mode = "1" if compression == "group4" else "RGB"
    expected = []
    with writing(source) as writer:
        for i, transform in enumerate(ROTATIONS):
            original = card(i).convert(mode)
            original.save(
                writer,
                format="TIFF",
                compression=compression,
                dpi=(144, 144),
                tiffinfo={274: i + 1},
            )
            writer.newFrame()
            expected.append(
                (original.transpose(transform) if transform is not None else original).convert(
                    "RGB"
                )
            )
    out, parsed = create_and_open(tmp_path, [source], 8)
    with pdfium.PdfDocument(out) as doc:
        for i, want in enumerate(expected):
            page = doc[i]
            assert page.get_size() == pytest.approx((want.width / 2, want.height / 2), abs=0.001)
            got = page.render(scale=2).to_pil().convert("RGB")
            assert got.size == want.size
            assert ImageChops.difference(got, want).getbbox() is None


def test_mixed_resolution_units_sizes_and_repeated_sequence(tmp_path):
    first = tmp_path / "cover.png"
    card(0).save(first, dpi=(72, 72))
    pair = tmp_path / "scan.tif"
    expected = []
    with writing(pair) as writer:
        # No physical resolution in the last frame. Do not inherit the
        # preceding frame's centimetre unit, EXIF transform or resolution.
        for i, (mode, orient, codec, dpi, tags) in enumerate(
            [
                ("L", 6, "tiff_deflate", (144, 72), {282: 144, 283: 72, 296: 2}),
                ("RGB", 8, "raw", (254, 127), {282: 100, 283: 50, 296: 3}),
                ("1", 1, "group4", (96, 96), {}),
            ]
        ):
            im = card(i + 1).convert(mode)
            im.save(writer, format="TIFF", compression=codec, tiffinfo={274: orient, **tags})
            writer.newFrame()
            w, h = im.width * 72 / dpi[0], im.height * 72 / dpi[1]
            trans = ROTATIONS[orient - 1]
            expected.append(
                (
                    (h, w) if orient >= 5 else (w, h),
                    (im.transpose(trans) if trans is not None else im).convert("RGB"),
                )
            )
    cover = (card(0).size, card(0))
    pages = [cover, *expected, cover, *expected]
    out, parsed = create_and_open(tmp_path, [first, pair, first, pair], len(pages))
    with pdfium.PdfDocument(out) as rendered:
        for i, (size, pixels) in enumerate(pages):
            assert rendered[i].get_size() == pytest.approx(size, abs=0.001)
            image = parsed.pages[i].images[0].image.convert("RGB")
            assert image.size == pixels.size
            assert ImageChops.difference(image, pixels).getbbox() is None
