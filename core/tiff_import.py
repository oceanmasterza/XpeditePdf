"""Preflight classic TIFF scans, then decode one normalized page at a time."""

import warnings
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from math import isfinite
from struct import Struct
from struct import error as StructError

import pymupdf as pdf
from PIL import Image

from .engine import guard

# TIFF 6.0 compression identifiers for the supported scan formats.
RAW, GROUP4, LZW, DEFLATE, PACKBITS, LEGACY_DEFLATE = 1, 4, 5, 8, 32773, 32946
MAX_TOTAL_PIXELS = 600_000_000


@dataclass(frozen=True)
class Frame:
    size: tuple[int, int]
    mode: str
    points: tuple[float, float]
    storage_pixels: int


@dataclass(frozen=True)
class _Layout:
    width: int
    rows: int
    height: int
    tiled: bool
    starts: tuple[int, ...]
    sizes: tuple[int, ...]
    stride: int

    def blocks(self):
        for i, (start, size) in enumerate(zip(self.starts, self.sizes, strict=True)):
            # Edge tiles include padding. A final strip ends at the last image row.
            lines = self.rows if self.tiled else min(self.rows, self.height - i * self.rows)
            yield start, size, lines * self.stride

    @property
    def pixels(self):
        return self.width * (self.rows * len(self.starts) if self.tiled else self.height)


def _layout(tags):
    if tags.get(284, 1) != 1 or 330 in tags or tags.get(32997, 1) != 1 or tags.get(32998, 1) != 1:
        raise ValueError("Use a two-dimensional TIFF without separate planes or subimages.")
    width, height = tags[256], tags[257]
    tiled = any(key in tags for key in (322, 323, 324, 325))
    if tiled:
        if any(key in tags for key in (273, 278, 279)):
            raise ValueError("Cannot combine TIFF strip and tile layouts on one page.")
        block, rows = tags[322], tags[323]
        if (
            type(block) is not int
            or type(rows) is not int
            or block <= 0
            or rows <= 0
            or block % 16
            or rows % 16
        ):
            raise ValueError("TIFF tile dimensions must be positive multiples of 16.")
        starts, sizes = tags[324], tags[325]
    else:
        block, rows = width, tags.get(278, height)
        starts, sizes = tags[273], tags[279]
    if type(rows) is not int or rows <= 0:
        raise ValueError("Invalid TIFF strip height.")
    count = ((width + block - 1) // block) * ((height + rows - 1) // rows)
    if len(starts) != count or len(sizes) != count:
        raise ValueError("Incomplete TIFF tiles or strips.")
    stride = (block * sum(tags.get(258, (1,))) + 7) // 8
    return _Layout(block, rows, height, tiled, starts, sizes, stride)


@contextmanager
def _open(data):
    if not data.startswith((b"II*\0", b"MM\0*")):
        raise ValueError("Choose a classic TIFF scan.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=["TIFF"]) as image:
                yield image
    except InterruptedError:
        raise
    except (
        OSError,
        EOFError,
        LookupError,
        SyntaxError,
        TypeError,
        ArithmeticError,
        StructError,
        Warning,
        Image.DecompressionBombError,
    ) as exc:
        raise ValueError("Cannot read a complete, supported TIFF scan.") from exc


def _resolution(tags):
    unit = tags.get(296, 2)
    if unit not in (1, 2, 3) or (282 in tags) != (283 in tags):
        raise ValueError("Invalid TIFF resolution tags.")
    if 282 not in tags:
        return 96, 96
    factor = 2.54 if unit == 3 else 1
    dpi = float(tags[282]) * factor, float(tags[283]) * factor
    if not all(isfinite(d) and d > 0 for d in dpi):
        raise ValueError("Invalid TIFF resolution.")
    if unit == 1:
        if dpi[0] != dpi[1]:
            raise ValueError("Specify a physical resolution for non-square TIFF pixels.")
        return 96, 96
    return dpi


def _end_code(strip, width, value):
    # Check the final code with up to seven bits of zero padding.
    tail = int.from_bytes(strip[-4:], "big")
    return len(strip) * 8 >= width and any(
        tail & ((1 << (width + pad)) - 1) == value << pad for pad in range(8)
    )


def _packed_size(strip, cancel):
    """Validate PackBits run lengths without materializing the expanded pixels."""
    cursor = total = ticks = 0
    while cursor < len(strip):
        if not ticks % 65536:
            guard(cancel)
        ticks += 1
        n = strip[cursor]
        cursor += 1
        if n < 128:
            cursor += n + 1
            total += n + 1
        elif n > 128:
            cursor += 1
            total += 257 - n
    return total if cursor == len(strip) else -1


def _complete_deflate(strip, expected, cancel):
    # Some native decoders return pixels without checking the zlib trailer.
    # Keep validation bounded even if the declared dimensions are wrong.
    decoder = zlib.decompressobj()
    for start in range(0, len(strip), 65536):
        chunk = strip[start : start + 65536]
        while chunk:
            guard(cancel)
            try:
                expected -= len(decoder.decompress(chunk, min(expected + 1, 2**20)))
            except zlib.error:
                return False
            if expected < 0 or decoder.unused_data:
                return False
            chunk = decoder.unconsumed_tail
    return expected == 0 and decoder.eof


def _decoded_size(strip, codec, width, expected, cancel):
    """Some TIFF decoders silently fill missing fax rows after a valid end code."""
    m = pdf.mupdf
    # The input memoryview stays alive for the lifetime of both native streams.
    try:
        source = m.fz_open_memory(m.python_buffer_data(strip), len(strip))
        if codec == GROUP4:
            # Decode until EOFB, independently of the advertised height.
            stream = source.fz_open_faxd(-1, 0, 0, width, 0, 1, 1)
        else:
            stream = source.fz_open_lzwd(1, 9, 0, 0)
        chunk = bytearray(min(expected + 1, 65536))
        while expected >= 0:
            guard(cancel)
            count = stream.fz_read(m.python_buffer_data(chunk), min(len(chunk), expected + 1))
            if not count:
                return not source.m_internal.error and not stream.m_internal.error and expected == 0
            expected -= count
    except m.FzErrorBase:
        return False
    return False


def _check_compression(tags, data, cancel):
    codec = tags.get(259, RAW)
    if codec == RAW:
        return
    layout = _layout(tags)
    for start, size, expected in layout.blocks():
        guard(cancel)
        strip = memoryview(data)[start : start + size]
        if codec == GROUP4:
            valid = _end_code(strip, 24, 0x001001)
        elif codec == LZW:
            # TIFF LZW starts with 9-bit Clear. The 9 least significant
            # bits of the EndOfInformation code are 257 at all code widths.
            valid = int.from_bytes(strip[:2], "big") >> 7 == 256 and _end_code(strip, 9, 257)
        elif codec == PACKBITS:
            valid = _packed_size(strip, cancel) == expected
        else:
            valid = _complete_deflate(strip, expected, cancel)
        if valid and codec in (GROUP4, LZW):
            valid = _decoded_size(strip, codec, layout.width, expected, cancel)
        if not valid:
            raise ValueError("A compressed TIFF strip or tile is incomplete or unsupported.")


def _frame(image, length, max_pixels, cancel):
    tags = image.tag_v2
    w, h = tags[256], tags[257]
    if w <= 0 or h <= 0 or w * h > max_pixels:
        raise ValueError("Use a TIFF frame of at most 50 megapixels.")
    bits = tags.get(258, (1,))
    codec = tags.get(259, RAW)
    if codec not in (RAW, GROUP4, LZW, DEFLATE, PACKBITS, LEGACY_DEFLATE):
        raise ValueError("Use raw, Group 4, Deflate, LZW or PackBits TIFF compression.")
    if tags.get(254, 0) not in (0, 2) or tags.get(255, 1) not in (1, 3):
        raise ValueError("Choose TIFF pages without embedded masks or reduced images.")
    if 34675 in tags:
        raise ValueError("TIFF scans with embedded colour profiles are not supported.")
    if tags.get(266, 1) != 1 or tags.get(317, 1) not in (
        (1, 2) if codec in (LZW, DEFLATE, LEGACY_DEFLATE) and min(bits) == 8 else (1,)
    ):
        raise ValueError("Unsupported TIFF fill order or predictor.")
    modes = {"1": (1,), "L": (8,), "RGB": (8, 8, 8)}
    if (
        modes.get(image.mode) != bits
        or tags.get(277, 1) != len(bits)
        or tags.get(262) not in ((2,) if image.mode == "RGB" else (0, 1))
        or (codec == GROUP4 and image.mode != "1")
        or tags.get(338)
        or any(s != 1 for s in tags.get(339, (1,)))
    ):
        raise ValueError("Use bilevel, 8-bit greyscale or 8-bit RGB TIFF scans without alpha.")
    layout = _layout(tags)
    if layout.pixels > max_pixels:
        raise ValueError("Use at most 50 megapixels per TIFF frame including tile padding.")
    for i, (start, size, expected) in enumerate(layout.blocks()):
        if i % 512 == 0:
            guard(cancel)
        if (
            type(start) is not int
            or type(size) is not int
            or start < 8
            or size <= 0
            or start + size > length
        ):
            raise ValueError("A TIFF strip or tile is missing or truncated.")
        if codec == RAW and size != expected:
            raise ValueError("Incorrect uncompressed TIFF strip or tile length.")
    orientation = tags.get(274, 1)
    if type(orientation) is not int or not 1 <= orientation <= 8:
        raise ValueError("Invalid TIFF orientation.")
    x, y = _resolution(tags)
    points = w * 72 / x, h * 72 / y
    # Pillow 13.0 reports the upright size before load, applies orientation
    # during load and removes tag 274. Physical width and height follow suit.
    if orientation >= 5:
        w, h = h, w
        points = points[::-1]
    if image.size != (w, h):
        raise ValueError("Inconsistent TIFF dimensions.")
    return Frame(image.size, image.mode, points, layout.pixels)


def _directories(data, cancel, max_pages, max_pixels):
    """Bound raw tile descriptor allocation before Pillow opens or seeks a frame."""
    if not data.startswith((b"II*\0", b"MM\0*")) or len(data) < 8:
        raise ValueError("Choose a classic TIFF scan.")
    order = "<" if data[:2] == b"II" else ">"
    short, long, field = (Struct(order + fmt) for fmt in ("H", "I", "HHI"))
    directory = long.unpack_from(data, 4)[0]
    offsets = []
    seen = set()
    # A valid tile covers at least 16 x 16 storage pixels. Reject oversized
    # offset/count arrays before Pillow creates Python objects for their entries.
    remaining = MAX_TOTAL_PIXELS // 256
    while directory:
        guard(cancel)
        if len(offsets) >= max_pages:
            raise ValueError("Choose at most 1,000 pages, including TIFF frames.")
        if directory in seen or not 8 <= directory <= len(data) - 6:
            raise ValueError("Invalid TIFF page directory link.")
        seen.add(directory)
        offsets.append(directory)
        count = short.unpack_from(data, directory)[0]
        end = directory + 2 + 12 * count
        if end + 4 > len(data):
            raise ValueError("Incomplete TIFF page directory.")
        tags = {}
        for pos in range(directory + 2, end, 12):
            tag, kind, number = field.unpack_from(data, pos)
            if tag in tags:
                raise ValueError("Duplicate TIFF directory field.")
            tags[tag] = number
            if tag in (322, 323) and (kind not in (3, 4) or number != 1):
                raise ValueError("Invalid TIFF tile dimension field.")
            if tag in (324, 325):
                if kind not in (3, 4) or not 0 < number <= min(max_pixels // 256, remaining):
                    raise ValueError("Invalid TIFF tile table size.")
        if 324 in tags or 325 in tags:
            if (
                not {322, 323, 324, 325} <= tags.keys()
                or tags.keys() & {273, 278, 279}
                or tags[324] != tags[325]
            ):
                raise ValueError("Incomplete or conflicting TIFF tile layout.")
            remaining -= tags[324]
        directory = long.unpack_from(data, end)[0]
    if not offsets:
        raise ValueError("Missing TIFF page directory.")
    return offsets


def inspect(data, cancel, *, max_pages, max_pixels):
    """Require a complete directory chain before reporting a page count."""
    offsets = _directories(data, cancel, max_pages, max_pixels)
    result = []
    available = len(data)
    with _open(data) as im:
        for index, offset in enumerate(offsets):
            guard(cancel)
            im.seek(index)
            info = im.tag_v2
            if info.offset != offset:
                raise ValueError("Inconsistent TIFF page directory.")
            result.append(_frame(im, len(data), max_pixels, cancel))
            # Reused offsets must not multiply the compressed bytes walked.
            available -= sum(info[325] if 325 in info else info[279])
            if available < 0:
                raise ValueError("TIFF strip or tile data exceeds the file size.")
    return tuple(result)


def encode(data, frames, cancel):
    """Yield only upright pixel data. Discard TIFF metadata after reading it."""
    with _open(data) as image:
        for i, frame in enumerate(frames):
            guard(cancel)
            image.seek(i)
            _check_compression(image.tag_v2, data, cancel)
            image.load()
            if image.size != frame.size or image.mode != frame.mode:
                raise ValueError("Decoded TIFF frame differs from its header.")
            guard(cancel)
            packet = BytesIO()
            with image.copy() as clean:
                clean.info.clear()
                clean.save(packet, format="PNG", compress_level=1)
            yield packet.getvalue()
