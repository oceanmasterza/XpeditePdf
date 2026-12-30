"""P05 synthetic survey dossier. Write only to a new, disposable local path.

Each 576 x 720 point page holds its own uncompressed 192 dpi RGB image.
The visible ID is searchable PDF text. Everything else is generated from
integer samples, a page-specific seed and Pillow's bundled default font.
At 1,280 pages the image payload alone is 10.546875 GiB, without holes.
The caller owns deletion of successful output after its measurements.
"""

import hashlib
import os
import shutil
import struct
from functools import cache
from pathlib import Path
from random import Random

from PIL import Image, ImageDraw, ImageFont, ImageOps

PAGE_COUNT = 1280
WIDTH, HEIGHT = 1536, 1920
PAGE_WIDTH, PAGE_HEIGHT = 576, 720
IMAGE_BYTES = WIDTH * HEIGHT * 3
MARGIN = 2 * 1024**3
SEED = 20261228


def allocated(path):
    """On NTFS check the allocation itself as well as the logical byte count."""
    if os.name != "nt":
        return path.stat().st_blocks * 512
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class FileStandardInfo(ctypes.Structure):
        _fields_ = [
            ("allocation", ctypes.c_longlong),
            ("size", ctypes.c_longlong),
            ("links", wintypes.DWORD),
            ("pending", wintypes.BOOLEAN),
            ("directory", wintypes.BOOLEAN),
        ]

    info = FileStandardInfo()
    api = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    with path.open("rb") as stream:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
        if not api(handle, 1, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
    return info.allocation


def marker(index):
    """RGB within 64 image pixels of (768, 960). Index is zero-based."""
    code = index * 719 % PAGE_COUNT
    return 24 + 14 * (code % 16), 24 + 14 * (code // 16 % 16), 30 + 48 * (code // 256)


@cache
def _font(size):
    return ImageFont.load_default(size=size)


def _pixels(index):
    """Original simulated field-strength map with six corresponding transects."""
    rng = Random(SEED + index)
    values = rng.randbytes(96 * 36)
    ink, teal, grid = "#122c42", "#08736b", "#cbdadf"
    with Image.new("RGB", (WIDTH, HEIGHT), "#f6f9f8") as image:
        draw = ImageDraw.Draw(image)

        def label(x, y, text, size=28, colour=ink):
            draw.text((x, y), text, font=_font(size), fill=colour)

        draw.rectangle((0, 0, WIDTH, 34), ink)
        label(96, 204, "Signal intensity    /    96 stations across 36 lines", 34, teal)
        label(1208, 130, f"GRID  {index + 1:04d}", 30, teal)
        with Image.frombytes("L", (96, 36), values) as field:
            field = ImageOps.colorize(field, ink, "#faac68", mid="#18847c")
            image.paste(field.resize((1344, 504), Image.Resampling.BILINEAR), (96, 290))
        for x in range(96, 1441, 168):
            draw.line((x, 290, x, 794), grid, 1)
        for y in range(290, 795, 84):
            draw.line((96, y, 1440, y), grid, 1)
        label(96, 894, "Sheet colour key", 35)
        label(96, 956, "RGB   %03d   %03d   %03d" % marker(index), 31, teal)
        draw.rectangle((680, 872, 856, 1048), marker(index))
        label(982, 894, "Average signal", 35)
        label(982, 956, f"{sum(values) / len(values):.2f}   /   255", 31, teal)
        label(96, 1124, "Transects    /    selected rows, west to east", 34, teal)
        for k in range(6):
            row = 3 + 6 * k
            y = 1212 + 96 * k
            label(96, y + 18, f"L{row + 1:02d}")
            line = values[row * 96 : (row + 1) * 96]
            draw.line((196, y + 60, 1431, y + 60), grid, 2)
            points = [(196 + 13 * x, y + 64 - v // 4) for x, v in enumerate(line)]
            draw.line(points, ink if k % 2 else teal, 4)
        draw.line((96, 1810, 1440, 1810), grid, 3)
        label(96, 1835, "Synthetic data    /    field survey archive", 25)
        return image.tobytes()


def _write(stream, count, progress):
    offsets = [0]
    digest = hashlib.sha256()

    def write(data):
        if isinstance(data, str):
            data = data.encode("ascii")
        if stream.write(data) != len(data):
            raise OSError("Incomplete fixture write.")
        digest.update(data)

    def begin():
        offsets.append(stream.tell())
        write(f"{len(offsets) - 1} 0 obj\n")

    def obj(body):
        begin()
        write(body + "\nendobj\n")

    write(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    obj("<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{4 + 3 * i} 0 R" for i in range(count))
    obj(
        f"<< /Type /Pages /Count {count} /Kids [{kids}] "
        f"/MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] >>"
    )
    obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    if progress:
        progress(0, count)
    for i in range(count):
        page = 4 + i * 3
        obj(
            f"<< /Type /Page /Parent 2 0 R /Contents {page + 1} 0 R "
            "/Resources << /Font << /F1 3 0 R >> "
            f"/XObject << /Im0 {page + 2} 0 R >> >> >>"
        )
        text = (
            f"q {PAGE_WIDTH} 0 0 {PAGE_HEIGHT} 0 0 cm /Im0 Do Q\n"
            f"BT /F1 22 Tf 36 660 Td (Field report ID{i + 1:06d}) Tj ET"
        )
        obj(f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")
        begin()
        write(
            f"<< /Type /XObject /Subtype /Image /Width {WIDTH} /Height {HEIGHT} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Length {IMAGE_BYTES} >>\nstream\n"
        )
        write(_pixels(i))
        write("\nendstream\nendobj\n")
        if progress:
            progress(i + 1, count)
    begin()
    write(
        f"<< /Type /XRef /Root 1 0 R /Size {len(offsets)} /W [1 8 2] "
        f"/Length {len(offsets) * 11} >>\nstream\n"
    )
    write(struct.pack(">BQH", 0, 0, 65535))
    for offset in offsets[1:]:
        write(struct.pack(">BQH", 1, offset, 0))
    write(f"\nendstream\nendobj\nstartxref\n{offsets[-1]}\n%%EOF\n")
    return dict(sha256=digest.hexdigest(), bytes=stream.tell(), xref=offsets[-1])


def make_pdf(path, count=PAGE_COUNT, progress=None):
    """Stream a new file and return its provenance. Raise in progress to cancel."""
    if type(count) is not int or not 1 <= count <= PAGE_COUNT:
        raise ValueError(f"Use 1 to {PAGE_COUNT} pages.")
    path = Path(path)
    required = count * (IMAGE_BYTES + 1024) + 65536 + MARGIN
    if shutil.disk_usage(path.parent).free < required:
        raise OSError("Insufficient free space for the dense PDF and 2 GiB reserve.")
    info = None
    stream = path.open("xb")
    try:
        with stream:
            info = os.fstat(stream.fileno())
            result = _write(stream, count, progress)
            stream.flush()
            os.fsync(stream.fileno())
        physical = allocated(path)
        if path.stat().st_size != result["bytes"] or physical < result["bytes"]:
            raise OSError("Dense PDF creation requires fully allocated storage.")
        return dict(count=count, seed=SEED, allocated=physical, **result)
    except BaseException:
        if info is not None and path.exists() and os.path.samestat(info, path.stat()):
            path.unlink()
        raise
