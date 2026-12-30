"""Lossless WebP for one flattened page, verified on the publisher's held stream."""

from contextlib import closing
from struct import unpack

from PIL import Image, WebPImagePlugin

from .engine import guard

_FAILED = "The WebP failed verification. No image was saved."


def _framing(stream, width, height):
    # Require exactly one simple VP8L chunk. No extended canvas, alpha hint,
    # animation, EXIF, XMP, colour profile, other chunks or trailing bytes.
    size = stream.seek(0, 2)
    stream.seek(0)
    header = stream.read(25)
    if len(header) != 25:
        raise ValueError(_FAILED)
    riff, length, kind, chunk, payload, signature, bits = unpack("<4sI4s4sIBI", header)
    if (
        riff != b"RIFF"
        or kind != b"WEBP"
        or chunk != b"VP8L"
        or length + 8 != size
        or payload <= 5
        or 20 + payload + (payload & 1) != size
        or signature != 0x2F
        or bits != ((width - 1) | ((height - 1) << 14))
    ):
        raise ValueError(_FAILED)
    if payload & 1:
        stream.seek(-1, 2)
        if stream.read(1) != b"\0":
            raise ValueError(_FAILED)
    stream.seek(0)


def _verify(pix, stream, cancel):
    _framing(stream, pix.width, pix.height)
    guard(cancel)
    with Image.open(stream, formats=["WEBP"]) as image:
        if image.mode != "RGB" or image.size != (pix.width, pix.height) or image.n_frames != 1:
            raise ValueError(_FAILED)
        image.load()
        # Compare all RGB components without allocating a second full-size
        # tobytes() result. Never retain the samples view beyond the pixmap.
        rows = max(1, (1 << 20) // pix.stride)
        source = pix.samples_mv
        for top in range(0, pix.height, rows):
            guard(cancel)
            end = min(pix.height, top + rows)
            with closing(image.crop((0, top, pix.width, end))) as band:
                if band.tobytes() != source[top * pix.stride : end * pix.stride]:
                    raise ValueError(_FAILED)
    guard(cancel)


def write(pix, stream, cancel):
    """Encode a bounded RGB pixmap into a new, seekable binary export stream."""
    guard(cancel)
    if not WebPImagePlugin.SUPPORTED:
        raise ValueError("The WebP codec is unavailable. Reinstall the application.")
    if (
        pix.n != 3
        or pix.alpha
        or pix.colorspace.name != "DeviceRGB"
        or pix.stride != 3 * pix.width
        or not 0 < pix.width < 16384
        or not 0 < pix.height < 16384
    ):
        raise ValueError("WebP requires an opaque RGB page within the supported size.")
    if stream.seek(0, 2):
        raise ValueError("WebP requires an empty export file.")
    # libwebp processes one complete frame per call. Release the encoder's
    # image before the decoder allocates its canvas.
    with closing(Image.frombytes("RGB", (pix.width, pix.height), pix.samples_mv)) as image:
        guard(cancel)
        image.save(stream, format="WEBP", lossless=True, method=2)
    guard(cancel)
    stream.flush()
    _verify(pix, stream, cancel)
