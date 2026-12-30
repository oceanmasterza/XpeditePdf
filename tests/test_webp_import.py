"""Generated still WebP bytes with independent Qt decoding and bounded PNG output."""

from io import BytesIO

import pytest
from PIL import Image, ImageDraw, WebPImagePlugin
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QImageReader

from core.webp_import import normalize

_LIMIT = dict(max_pixels=65536, max_bytes=1 << 20)
_T = Image.Transpose
_TURN = {
    2: _T.FLIP_LEFT_RIGHT,
    3: _T.ROTATE_180,
    4: _T.FLIP_TOP_BOTTOM,
    5: _T.TRANSPOSE,
    6: _T.ROTATE_270,
    7: _T.TRANSVERSE,
    8: _T.ROTATE_90,
}


def _source(lossless=True, alpha=False, tags=None, **options):
    with Image.new("RGBA" if alpha else "RGB", (127, 87), "#fcfaf9") as panel:
        draw = ImageDraw.Draw(panel)
        draw.rectangle((5, 4, 108, 25), fill="#126853")
        draw.polygon([(12, 57), (57, 31), (77, 46), (113, 32), (119, 73)], fill="#234190")
        if alpha:
            draw.ellipse((1, 13, 68, 80), fill=(233, 112, 85, 119))
            draw.rectangle((93, 66, 120, 71), fill=(55, 112, 81, 0))
        if tags:
            exif = Image.Exif()
            for key, value in tags.items():
                exif[key] = value
            options["exif"] = exif
        result = BytesIO()
        panel.save(result, "WEBP", lossless=lossless, exact=True, quality=84, **options)
        return result.getvalue()


def _qt_pixels(data):
    if b"webp" not in [bytes(f) for f in QImageReader.supportedImageFormats()]:
        pytest.skip("Independent Qt WebP image plugin unavailable.")
    stream = QBuffer()
    stream.setData(data)
    assert stream.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(stream, b"webp")
    reader.setAutoTransform(False)
    image = reader.read().convertToFormat(QImage.Format.Format_RGBA8888)
    assert not image.isNull(), reader.errorString()
    return Image.frombytes("RGBA", (image.width(), image.height()), bytes(image.constBits()))


@pytest.mark.parametrize("lossless", [True, False])
@pytest.mark.parametrize("alpha", [False, True])
@pytest.mark.parametrize("orientation", range(1, 9))
def test_upright_pixels_against_qt_and_dpi_axes(lossless, alpha, orientation):
    tags = {274: orientation, 282: 300, 283: 180, 296: 2, 315: "ORIGINAL PHOTO AUTHOR"}
    data = _source(lossless, alpha, tags)
    reference = _qt_pixels(data)
    if orientation != 1:
        reference = reference.transpose(_TURN[orientation])
    output = normalize(data, **_LIMIT)
    assert b"ORIGINAL PHOTO AUTHOR" not in output
    with Image.open(BytesIO(output), formats=["PNG"]) as check:
        check.verify()
    with Image.open(BytesIO(output)) as converted:
        assert converted.mode == ("RGBA" if alpha else "RGB")
        assert converted.size == reference.size
        assert converted.convert("RGBA").tobytes() == reference.tobytes()
        assert converted.info.keys() == {"dpi"}
        assert converted.info["dpi"] == pytest.approx(
            (180, 300) if orientation >= 5 else (300, 180), abs=0.013
        )


@pytest.mark.parametrize("lossless", [True, False])
@pytest.mark.parametrize("alpha", [False, True])
def test_no_exif_leaves_default_dpi_and_static_pixels(lossless, alpha):
    data = _source(lossless, alpha)
    with Image.open(BytesIO(normalize(data, **_LIMIT))) as png, Image.open(BytesIO(data)) as source:
        assert not png.info and png.mode == source.mode
        assert png.tobytes() == source.tobytes()


def test_centimetre_resolution_and_unitless_resolution():
    for unit in (1, 3):
        raw = _source(tags={282: 100, 283: 50, 296: unit})
        with Image.open(BytesIO(normalize(raw, **_LIMIT))) as png:
            if unit == 1:
                assert "dpi" not in png.info
            else:
                assert png.info["dpi"] == pytest.approx((254, 127), abs=0.013)


@pytest.mark.parametrize("extended", [True, False])
def test_lossless_advisory_hint_never_flattens_actual_transparency(extended):
    data = _source(alpha=True, tags={274: 1} if extended else None)
    modified = bytearray(data)
    for offset in (20, 42) if extended else (24,):
        modified[offset] &= ~0x10
    wrong_hint = bytes(modified)
    with (
        Image.open(BytesIO(normalize(wrong_hint, **_LIMIT))) as png,
        Image.open(BytesIO(data)) as original,
    ):
        assert png.mode == "RGBA" and png.tobytes() == original.tobytes()
        assert png.getpixel((98, 70)) == (55, 112, 81, 0)
    assert wrong_hint == modified


def _riff(*chunks):
    payload = b"WEBP" + b"".join(chunks)
    return b"RIFF" + len(payload).to_bytes(4, "little") + payload


def _chunk(name, payload):
    return name + len(payload).to_bytes(4, "little") + payload + b"\0" * (len(payload) % 2)


def _extended(flags, width=127, height=87):
    size = (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    return _chunk(b"VP8X", flags.to_bytes(4, "little") + size)


def test_uncompressed_alpha_plane_matches_qt():
    plane = bytes(i % 256 for i in range(127 * 87))
    data = _riff(_extended(16), _chunk(b"ALPH", b"\0" + plane), _source(lossless=False)[12:])
    with Image.open(BytesIO(normalize(data, **_LIMIT))) as png:
        assert png.getchannel("A").tobytes() == plane
        assert png.tobytes() == _qt_pixels(data).tobytes()


def test_even_one_actual_animation_frame_is_refused():
    frame = bytes(6) + (126).to_bytes(3, "little") + (86).to_bytes(3, "little")
    frame += bytes([100, 0, 0, 0]) + _source()[12:]
    data = _riff(_extended(2), _chunk(b"ANIM", bytes(6)), _chunk(b"ANMF", frame))
    with Image.open(BytesIO(data)) as image:
        image.load()
        assert image.n_frames == 1 and not image.is_animated
    with pytest.raises(ValueError, match="single-frame"):
        normalize(data, **_LIMIT)


def test_malformed_containers_refused_before_decoder_allocation(monkeypatch):
    source = _source()
    body = source[12:]
    vp8 = _source(lossless=False)[12:]
    odd = _chunk(b"EXIF", b"abc")
    bad = [
        b"",
        source[:20],
        source[1:],
        source + b"\0",
        source + source,
        source[:-1],
        _riff(body + b"x"),
        _riff(body + body),
        _riff(body + vp8),
        _riff(_chunk(b"VP8L", b"\x2f\xff\xff\xff\x0f\0")),
        _riff(_extended(0, width=500), body),
        _riff(_extended(0, width=16384, height=16384), body),
        _riff(_extended(2), body),
        _riff(_extended(16), body),
        _riff(_extended(8), body),
        _riff(_extended(256), body),
        _riff(_extended(8), body, odd[:-1]),
        _riff(_extended(8), body, odd[:-1] + b"x"),
        _riff(_extended(8), body, odd, odd),
        _riff(_extended(16), _chunk(b"ALPH", b"\0abc"), vp8),
        _riff(_extended(16), _chunk(b"ALPH", b"\x01abc"), body),
        _riff(body, _chunk(b"JUNK", b"extra")),
        _riff(_extended(32), _chunk(b"ICCP", b"profile"), body),
        _riff(_extended(4), body, _chunk(b"XMP ", b"metadata")),
        _riff(_extended(0), _chunk(b"ANIM", bytes(6)), body),
        _riff(_extended(0), body, _chunk(b"ANMF", bytes(16))),
        _riff(vp8[:8] + b"\x01" + vp8[9:]),
        _riff(vp8[:11] + b"\xff" + vp8[12:]),
        _riff(body[:12] + b"\xf0" + body[13:]),
    ]
    monkeypatch.setattr(Image, "open", lambda *_a, **_kw: pytest.fail("Opened an invalid WebP"))
    for raw in bad:
        with pytest.raises(ValueError):
            normalize(raw, **_LIMIT)
    with pytest.raises(ValueError, match="pixel"):
        normalize(source, max_pixels=127 * 87 - 1, max_bytes=len(source))
    with pytest.raises(ValueError, match="size"):
        normalize(source, max_pixels=127 * 87, max_bytes=len(source) - 1)


@pytest.mark.parametrize("lossless", [True, False])
def test_truncated_entropy_inside_correctly_sized_riff_fails(lossless):
    raw = _source(lossless)
    broken = _riff(_chunk(raw[12:16], raw[20 : len(raw) // 2]))
    with pytest.raises(ValueError):
        normalize(broken, **_LIMIT)


@pytest.mark.parametrize(
    "tags",
    [
        {274: 0},
        {274: 9},
        {282: 300},
        {283: 100},
        {282: 0, 283: 12},
        {282: 120, 283: 180, 296: 7},
    ],
)
def test_reject_invalid_exif(tags):
    with pytest.raises(ValueError, match="orientation|resolution"):
        normalize(_source(tags=tags), **_LIMIT)


def test_invalid_or_ambiguous_exif_does_not_default_to_upright():
    body = _source()[12:]
    entry = bytes.fromhex("0112 0003 00000001 0006 0000")
    prefix = b"MM\0*\0\0\0\x08"
    exif = prefix + b"\0\x01" + entry + bytes(4)
    for payload in (
        b"not exif",
        exif[:-2],
        prefix + b"\0\x02" + entry + entry + bytes(4),
        exif.replace(b"\x01\x12\0\x03", b"\x01\x12\0\x04"),
    ):
        with pytest.raises(ValueError):
            normalize(_riff(_extended(8), body, _chunk(b"EXIF", payload)), **_LIMIT)
    valid = _riff(_extended(8), body, _chunk(b"EXIF", b"Exif\0\0" + exif))
    with Image.open(BytesIO(normalize(valid, **_LIMIT))) as png:
        assert png.size == (87, 127) and not png.getexif()


def test_png_expansion_and_exact_output_limit():
    raw = _source()
    converted = normalize(raw, **_LIMIT)
    assert len(converted) > len(raw)
    with pytest.raises(ValueError, match="PNG"):
        normalize(raw, max_pixels=127 * 87, max_bytes=len(converted) - 1)
    assert normalize(raw, max_pixels=127 * 87, max_bytes=len(converted)) == converted


def test_unavailable_codec_and_unusable_limits(monkeypatch):
    raw = _source()
    for key in _LIMIT:
        with pytest.raises(ValueError, match="limits"):
            normalize(raw, **(_LIMIT | {key: float("nan")}))
    monkeypatch.setattr(WebPImagePlugin, "SUPPORTED", False)
    with pytest.raises(ValueError, match="codec"):
        normalize(raw, **_LIMIT)
