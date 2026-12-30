"""Strict static WebP input for the existing PNG creation and replacement paths."""

import warnings
from io import BytesIO
from math import isfinite
from struct import error as StructError

from PIL import Image, ImageOps, WebPImagePlugin

_INVALID = "Choose a complete, single-frame WebP image without extra data."
_META = "Use a WebP without an embedded colour profile, XMP or ambiguous metadata."
_EXIF = "Invalid WebP orientation or resolution."


class _PNG(BytesIO):
    def __init__(self, limit):
        super().__init__()
        self.limit = limit

    def write(self, block):
        if self.tell() + len(block) > self.limit:
            raise ValueError("The converted PNG is too large. Choose a smaller WebP image.")
        return super().write(block)


def _chunks(data):
    if (
        data[:4] != b"RIFF"
        or data[8:12] != b"WEBP"
        or int.from_bytes(data[4:8], "little") != len(data) - 8
    ):
        raise ValueError(_INVALID)
    parts = {}
    pos = 12
    while pos < len(data):
        tag = data[pos : pos + 4]
        length = int.from_bytes(data[pos + 4 : pos + 8], "little")
        start = pos + 8
        end = start + length
        pos = end + (length & 1)
        if not length or tag in parts or pos > len(data) or (pos > end and data[end]):
            raise ValueError(_INVALID)
        if tag in (b"ICCP", b"XMP ") or (tag == b"EXIF" and length > 1 << 20):
            raise ValueError(_META)
        if tag not in (b"VP8X", b"VP8 ", b"VP8L", b"ALPH", b"EXIF"):
            raise ValueError(_INVALID)
        parts[tag] = memoryview(data)[start:end]
    return parts


def _header(data, max_pixels):
    """Check the frame AND canvas before Pillow allocates the libwebp decoder."""
    chunks = _chunks(data)
    extended = chunks.get(b"VP8X")
    alpha = chunks.get(b"ALPH")
    lossless = b"VP8L" in chunks
    codec = b"VP8L" if lossless else b"VP8 "
    frame = chunks.get(codec)
    order = [codec]
    if extended is not None:
        order = [b"VP8X"] + ([b"ALPH"] if alpha is not None else []) + order
        if b"EXIF" in chunks:
            order.append(b"EXIF")
    if list(chunks) != order or frame is None:
        raise ValueError(_INVALID)

    if lossless:
        if len(frame) <= 5 or frame[0] != 0x2F or frame[4] & 0xE0 or alpha is not None:
            raise ValueError(_INVALID)
        bits = int.from_bytes(frame[1:5], "little")
        width, height = 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
        has_alpha = bool(frame[4] & 0x10)
    else:
        if len(frame) <= 10 or frame[3:6] != b"\x9d\x01\x2a":
            raise ValueError(_INVALID)
        tag = int.from_bytes(frame[:3], "little")
        width = int.from_bytes(frame[6:8], "little")
        height = int.from_bytes(frame[8:10], "little")
        # VP8 key frame, displayed, no scaling, with a complete first partition.
        if (
            tag & 0x19 != 0x10
            or not 0 < (tag >> 5) < len(frame) - 10
            or not (0 < width < 16384 and 0 < height < 16384)
        ):
            raise ValueError(_INVALID)
        has_alpha = alpha is not None
        if alpha is not None and (
            len(alpha) <= 1
            or alpha[0] & 0xE2
            or (not alpha[0] & 1 and len(alpha) != 1 + width * height)
        ):
            raise ValueError(_INVALID)

    if width * height > max_pixels:
        raise ValueError("The WebP exceeds the pixel limit. Choose a smaller image.")
    if extended is not None:
        flags = (16 if has_alpha else 0) | (8 if b"EXIF" in chunks else 0)
        if (
            len(extended) != 10
            or int.from_bytes(extended[:4], "little") != flags
            or 1 + int.from_bytes(extended[4:7], "little") != width
            or 1 + int.from_bytes(extended[7:10], "little") != height
        ):
            raise ValueError(_INVALID)
    return (width, height), lossless, has_alpha, chunks.get(b"EXIF")


def _resolution(image, raw):
    if raw is None:
        return None
    if image.info.get("exif") != raw:
        raise ValueError(_EXIF)
    # TIFF IFD0. Pillow alone accepts repeated tags by keeping the last value.
    if raw[:6] == b"Exif\0\0":
        raw = raw[6:]
    if raw[:4] not in (b"II*\0", b"MM\0*"):
        raise ValueError(_EXIF)
    endian = "little" if raw[:2] == b"II" else "big"
    offset = int.from_bytes(raw[4:8], endian)
    count = int.from_bytes(raw[offset : offset + 2], endian)
    if offset < 8 or offset + 6 + count * 12 > len(raw):
        raise ValueError(_EXIF)
    seen = set()
    for i in range(offset + 2, offset + 2 + count * 12, 12):
        tag = int.from_bytes(raw[i : i + 2], endian)
        if tag in seen or tag in (700, 34675):  # embedded XMP or ICC profile
            raise ValueError(_META)
        seen.add(tag)
        if tag in (274, 282, 283, 296):
            kind = 5 if tag in (282, 283) else 3  # one RATIONAL or SHORT
            if (
                int.from_bytes(raw[i + 2 : i + 4], endian) != kind
                or int.from_bytes(raw[i + 4 : i + 8], endian) != 1
            ):
                raise ValueError(_EXIF)
    exif = image.getexif()
    if not seen.issubset(exif):
        raise ValueError(_EXIF)
    orientation, unit = exif.get(274, 1), exif.get(296, 2)
    if type(orientation) is not int or not 1 <= orientation <= 8 or unit not in (1, 2, 3):
        raise ValueError(_EXIF)
    if 282 not in seen and 283 not in seen:
        return None
    if not {282, 283} <= seen:
        raise ValueError(_EXIF)
    factor = 2.54 if unit == 3 else 1
    dpi = tuple(float(exif[key]) * factor for key in (282, 283))
    if not all(isfinite(n) and 1 <= round(n / 0.0254) < 1 << 31 for n in dpi):
        raise ValueError(_EXIF)
    if unit == 1:
        return None
    return dpi[::-1] if orientation >= 5 else dpi


def normalize(data: bytes, *, max_pixels: int, max_bytes: int) -> bytes:
    """Return upright 8-bit PNG pixels and physical DPI only, never the EXIF contents."""
    if not WebPImagePlugin.SUPPORTED:
        raise ValueError("The WebP codec is unavailable. Reinstall the application.")
    if type(max_pixels) is not int or type(max_bytes) is not int or min(max_pixels, max_bytes) < 1:
        raise ValueError("Invalid WebP image limits.")
    if not isinstance(data, bytes) or not 0 < len(data) <= max_bytes:
        raise ValueError("Choose a nonempty WebP within the file size limit.")
    size, lossless, alpha, exif = _header(data, max_pixels)
    with BytesIO(data) as stream, _PNG(max_bytes) as result, warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        # RFC 9649 section 3.4 treats VP8L's alpha bit as a hint. Pillow 13
        # otherwise discards real transparency when the encoder cleared it.
        if lossless and not alpha:
            # Byte 4 of the VP8L header, shifted by the optional 18-byte
            # VP8X chunk. Set its corresponding alpha flag too, in memory only.
            for pos in (20, 42) if data[12:16] == b"VP8X" else (24,):
                stream.seek(pos)
                stream.write(bytes([data[pos] | 0x10]))
            stream.seek(0)
        try:
            with Image.open(stream, formats=["WEBP"]) as image:
                if (
                    image.size != size
                    or image.n_frames != 1
                    or image.is_animated
                    or image.mode != ("RGBA" if lossless or alpha else "RGB")
                ):
                    raise ValueError(_INVALID)
                dpi = _resolution(image, exif)
                image.load()
                ImageOps.exif_transpose(image, in_place=True)
                image.info.clear()
                options = {"dpi": dpi} if dpi else {}
                if lossless and not alpha and image.getextrema()[3] == (255, 255):
                    with image.convert("RGB") as rgb:
                        rgb.save(result, "PNG", **options)
                else:
                    image.save(result, "PNG", **options)
        except (
            OSError,
            SyntaxError,
            EOFError,
            LookupError,
            ArithmeticError,
            TypeError,
            Warning,
            StructError,
            Image.DecompressionBombError,
        ) as exc:
            raise ValueError(_INVALID) from exc
        return result.getvalue()
