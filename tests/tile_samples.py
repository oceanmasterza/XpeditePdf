"""Synthetic classic tiled TIFFs. Pillow encodes each padded tile as one strip."""

from fractions import Fraction
from io import BytesIO
from struct import pack, pack_into

from PIL import Image

_CODECS = {
    "raw": 1,
    "group4": 4,
    "tiff_lzw": 5,
    "tiff_adobe_deflate": 8,
    "packbits": 32773,
    "tiff_deflate": 32946,
}
_BITS = {"1": (1,), "L": (8,), "RGB": (8, 8, 8)}
_INVERT = bytes(reversed(range(256)))


def _strip(block, codec, white_zero, predictor):
    if white_zero:
        # Invert packed samples so mode "1" works with both 1 and 255 as white.
        block.frombytes(block.tobytes().translate(_INVERT))
    tags = {278: block.height}
    if predictor == 2:
        tags[317] = predictor
    with BytesIO() as stream:
        block.info.clear()
        block.save(stream, "TIFF", compression=codec, tiffinfo=tags)
        with Image.open(stream) as encoded:
            (offset,) = encoded.tag_v2[273]
            (size,) = encoded.tag_v2[279]
            # Pillow writes Adobe Deflate for both names. Both TIFF codes
            # use the same zlib payload, so the outer directory selects one.
            assert encoded.tag_v2[259] == (8 if codec == "tiff_deflate" else _CODECS[codec])
            assert encoded.tag_v2.get(317, 1) == predictor
            return stream.getvalue()[offset : offset + size]


def tiled(
    image,
    *,
    tile=(32, 16),
    codec="raw",
    orientation=1,
    dpi=(72, 72),
    endian="<",
    white_zero=False,
    predictor=1,
):
    """Encode one PIL image or an ordered list of frames, without rotating the pixels.

    Use tiff_deflate for legacy Deflate (32946), tiff_adobe_deflate for 8.
    All offsets are absolute, including payloads in later directories.
    """
    frames = image if isinstance(image, (list, tuple)) else [image]
    tw, th = tile
    if not frames or endian not in ("<", ">") or codec not in _CODECS:
        raise ValueError("Choose frames, byte order and a supported TIFF codec.")
    if min(tw, th) <= 0 or tw % 16 or th % 16:
        raise ValueError("TIFF tile dimensions must be positive multiples of 16.")
    data = bytearray(b"II" if endian == "<" else b"MM")
    data.extend(pack(endian + "HI", 42, 0))
    link = 4

    def append(payload):
        if len(data) % 2:
            data.append(0)
        start = len(data)
        data.extend(payload)
        return start

    for frame in frames:
        if frame.mode not in _BITS or white_zero and frame.mode == "RGB":
            raise ValueError("Choose a bilevel or grey scan, or RGB without WhiteIsZero.")
        if codec == "group4" and frame.mode != "1":
            raise ValueError("Group 4 requires a bilevel image.")
        if predictor != 1 and (
            predictor != 2 or frame.mode == "1" or _CODECS[codec] not in (5, 8, 32946)
        ):
            raise ValueError("Horizontal prediction requires L or RGB with LZW or Deflate.")
        tiles = []
        for y in range(0, frame.height, th):
            for x in range(0, frame.width, tw):
                # Crop pads past the right and bottom edges to the full tile size.
                with frame.crop((x, y, x + tw, y + th)) as block:
                    tiles.append(_strip(block, codec, white_zero, predictor))

        bits = _BITS[frame.mode]
        photo = 2 if frame.mode == "RGB" else 0 if white_zero else 1
        fields = {
            256: (4, [frame.width]),
            257: (4, [frame.height]),
            258: (3, bits),
            259: (3, [_CODECS[codec]]),
            262: (3, [photo]),
            274: (3, [orientation]),
            277: (3, [len(bits)]),
            284: (3, [1]),
            296: (3, [2]),
            322: (4, [tw]),
            323: (4, [th]),
            324: (4, [0] * len(tiles)),
            325: (4, [len(payload) for payload in tiles]),
        }
        if predictor == 2:
            fields[317] = (3, [2])
        for tag, value in zip((282, 283), dpi, strict=True):
            rational = Fraction(value).limit_denominator(1_000_000)
            fields[tag] = (5, [rational.numerator, rational.denominator])

        # Reserve the sorted directory and next-directory pointer. TIFF values
        # of at most four bytes live in the entry itself, even for a single tile.
        start = append(pack(endian + "H", len(fields)) + bytes(12 * len(fields) + 4))
        pack_into(endian + "I", data, link, start)
        link = start + 2 + 12 * len(fields)
        for i, (tag, (kind, values)) in enumerate(sorted(fields.items())):
            count = len(values) if kind != 5 else 1
            payload = pack(endian + ("H" if kind == 3 else "I") * len(values), *values)
            slot = start + 2 + i * 12
            pack_into(endian + "HHI", data, slot, tag, kind, count)
            target = slot + 8
            if len(payload) > 4:
                target = append(payload)
                pack_into(endian + "I", data, slot + 8, target)
            else:
                data[target : target + len(payload)] = payload
            if tag == 324:
                offsets = target
        for i, payload in enumerate(tiles):
            pack_into(endian + "I", data, offsets + 4 * i, append(payload))
    return bytes(data)
