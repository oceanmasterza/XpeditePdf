"""Suggest a small clockwise correction to a scan. Never edit the page.

Run in the serial document worker. Share only the binding, never a PIX. The
native calls have no interrupt hook, so bound their input and poll between them.
"""

import ctypes as c
import io
import math
import sys
from collections import Counter
from functools import cache
from hashlib import file_digest
from itertools import groupby, pairwise
from pathlib import Path

from PIL import Image, ImageChops

from ..storage import lock_source
from . import _NATIVE, _ROOT, OcrCancelled, OcrError

_DLL = "leptonica-1.87.0.dll"
_UNAVAILABLE = "Cannot verify the offline scan engine. Reinstall the application."
_WEAK = "No reliable angle found. Check the page manually."
_LEVEL = 0.15


class _Pix(c.Structure):
    """Opaque Leptonica type. Only the library may allocate or free it."""


@cache
def _library():
    path = _ROOT / _DLL
    if sys.platform != "win32" or c.sizeof(c.c_void_p) != 8:
        raise OcrError(_UNAVAILABLE)
    try:
        if path != path.resolve(strict=True):
            raise OcrError(_UNAVAILABLE)
        with lock_source(path) as stream:
            if file_digest(stream, "sha256").hexdigest() != _NATIVE[_DLL]:
                raise OcrError(_UNAVAILABLE)
            # Absolute DLL path, dependencies in System32 only.
            dll = c.CDLL(str(path), winmode=0x800)
            name = c.WinDLL("kernel32").GetModuleFileNameW
            name.argtypes = (c.c_void_p, c.c_wchar_p, c.c_uint32)
            name.restype = c.c_uint32
            buf = c.create_unicode_buffer(32768)
            if not 0 < name(dll._handle, buf, len(buf)) < len(buf) or Path(buf.value) != path:
                raise OcrError(_UNAVAILABLE)

        # Public 1.87.0 allheaders.h signatures. No PIX layout assumptions.
        pix = c.POINTER(_Pix)
        number, real, out = c.c_int32, c.c_float, c.POINTER(c.c_float)
        signatures = {
            "pixReadMemPng": (pix, (c.c_char_p, c.c_size_t)),
            "pixGetDepth": (number, (pix,)),
            "pixGetWidth": (number, (pix,)),
            "pixGetHeight": (number, (pix,)),
            "pixFindSkew": (number, (pix, out, out)),
            "pixFindSkewSweepAndSearch": (
                number,
                (pix, out, out, number, number, real, real, real),
            ),
            "pixDestroy": (None, (c.POINTER(pix),)),
        }
        for key, (result, args) in signatures.items():
            function = getattr(dll, key)
            function.restype, function.argtypes = result, args
        return dll
    except (AttributeError, OSError, RuntimeError):
        raise OcrError(_UNAVAILABLE) from None


def _check(cancel):
    if cancel.is_set():
        raise OcrCancelled("Scan angle check cancelled.")


def _angles(mask, cancel):
    # Only encode our own bounded 1-bit image. Never send an embedded image
    # stream or its metadata to the DLL.
    mask.info.clear()
    stream = io.BytesIO()
    mask.save(stream, "PNG", compress_level=1)
    data = stream.getvalue()
    _check(cancel)
    lib = _library()
    _check(cancel)
    pix = lib.pixReadMemPng(data, len(data))
    if not pix:
        raise OcrError("Could not prepare the scan for angle detection.")
    try:
        if lib.pixGetDepth(pix) != 1 or (lib.pixGetWidth(pix), lib.pixGetHeight(pix)) != mask.size:
            raise OcrError("Unexpected scan dimensions or depth.")
        # Default 4x sweep and 2x search, then repeat at twice the resolution.
        # Both use a seven-degree sweep in order to detect out-of-range peaks.
        result = []
        for find, args in (
            (lib.pixFindSkew, ()),
            (lib.pixFindSkewSweepAndSearch, (2, 1, 7, 1, 0.01)),
        ):
            _check(cancel)
            angle, score = c.c_float(), c.c_float()
            status = find(pix, c.byref(angle), c.byref(score), *args)
            _check(cancel)
            if status or not math.isfinite(angle.value) or not math.isfinite(score.value):
                return None
            result.append((angle.value, score.value))
        return result
    finally:
        lib.pixDestroy(c.byref(pix))


def _rows(image):
    edges = ImageChops.difference(image, ImageChops.offset(image, 1, 0))
    return edges.resize((1, image.height), Image.Resampling.BOX).tobytes()


def _concentration(rows):
    # Mean edge density at an ink transition. Unlike dark pixel counts, a
    # solid horizontal rule contributes only its ends, not the entire line.
    return sum(n * n for n in rows) / max(1, sum(rows))


def _varied_spacing(image, y):
    # Ruler ticks and dotted guides give very strong peaks, but their leading
    # edges repeat at the same pitch. Allow one pixel either way for sampling.
    line = image.crop((0, y, image.width, y + 1)).tobytes()
    starts = [i for i, (a, b) in enumerate(pairwise(line)) if a > b]
    if len(starts) < 8:
        return False
    # Dash-dot patterns repeat after several leading edges. Require three
    # cycles and bound the work even for very dense scans.
    for step in range(1, min(8, len(starts) // 3) + 1):
        gaps = Counter(b - a for a, b in zip(starts, starts[step:]))
        dominant = max(gaps[k - 1] + gaps[k] + gaps[k + 1] for k in gaps)
        if dominant >= 0.7 * (len(starts) - step):
            return False
    return True


def _aligned(flat, rows, across):
    # Ticks outside this band can dominate the full-page score. If a slight
    # turn either way aligns its text edges better, withhold the suggestion.
    start, stop = rows[0], rows[-1] + 1
    strip = flat.crop((0, start, flat.width, stop))
    limit = 1.01 * _concentration(across[start:stop])
    return all(
        _concentration(_rows(strip.rotate(turn, expand=True, fillcolor=255))) <= limit
        for turn in (-0.5, 0.5)
    )


def _lines(mask, angle, cancel):
    # A rule or frame alone can score higher than real text. Require two
    # distinct text-like bands and reject turns that disperse the text edges.
    flat = mask.rotate(-angle, fillcolor=255).convert("L")
    w, h = flat.size
    across = _rows(flat)
    if abs(angle) >= _LEVEL:
        # A tilted guide through level text can improve this score slightly
        # just by aligning its ticks. Require a gain beyond that small change.
        before = _concentration(_rows(mask.convert("L")))
        if _concentration(across) < 1.03 * before:
            return False
    cols = ImageChops.difference(flat, ImageChops.offset(flat, 0, 1))
    down = cols.resize((w, 1), Image.Resampling.BOX).tobytes()
    # Compare the strongest 1% of each profile, ignoring isolated peaks.
    peak = sorted(across)[-max(3, h // 100)]
    if peak < 1.25 * sorted(down)[-max(3, w // 100)]:
        return False
    threshold = max(3, round(20 * 255 / w))
    count = 0
    for ink, band in groupby(range(h), key=lambda y: across[y] >= threshold):
        if not ink:
            continue
        _check(cancel)
        rows = list(band)
        if not 4 <= len(rows) <= h // 3:
            continue
        # A few dense rows of ruler ticks can bleed into a band of slanted
        # text. Check the middle third, allowing sparse ascenders and descenders.
        margin = len(rows) // 3
        if min(across[y] for y in rows[margin:-margin]) < peak / 2:
            continue
        # Check the interior, since type can overlap just part of a ruler.
        sample = rows[1 : -1 : max(1, len(rows) // 10)]
        if not all(_varied_spacing(flat, y) for y in sample):
            continue
        if not _aligned(flat, rows, across):
            return False
        count += 1
        if count == 2:
            return True
    return False


def _estimate(mask, cancel):
    pair = _angles(mask, cancel)
    if pair:
        (coarse, support), (angle, score) = pair
        if support >= 3 and score >= 5 and abs(coarse - angle) <= 0.2:
            return angle, score
    return None


def _conflict(mask, angle, cancel):
    # Two separately scanned sections can have opposing, equally strong
    # angles. A global peak alone would silently favour one of them.
    w, h = mask.size
    boxes = []
    if h >= 256:
        boxes.extend(((0, 0, w, h // 2), (0, h // 2, w, h)))
    if w >= 768:
        boxes.extend(((0, 0, w // 2, h), (w // 2, 0, w, h)))
    for box in boxes:
        _check(cancel)
        part = mask.crop(box)
        if part.getextrema() == (0, 255):
            estimate = _estimate(part, cancel)
            if estimate and abs(estimate[0] - angle) > 0.3:
                return True
    return False


def measure(image, cancel):
    """Return signed clockwise hundredths or None. Confidence is a ratio, not a percentage."""
    _check(cancel)
    if (
        not isinstance(image, Image.Image)
        or image.mode != "L"
        or min(image.size) < 1
        or max(image.size) > 2800
        or image.width * image.height > 2_000_000
    ):
        raise ValueError("Expected a bounded grayscale preview.")

    def answer(angle, reason, score=0.0):
        _check(cancel)
        return dict(clockwise=angle, confidence=score, reason=reason)

    if image.width < 256 or image.height < 128:
        return answer(None, "The preview is too small to estimate an angle.")
    low, high = image.getextrema()
    if high - low < 24:
        return answer(None, "Too little contrast. Check the page manually.")
    counts = image.histogram()
    area = image.width * image.height
    # Leptonica's usual threshold and a second choice for faded ink.
    threshold = 160 if sum(counts[:160]) >= 0.002 * area else 200
    if not 0.002 <= sum(counts[:threshold]) / area <= 0.28:
        return answer(None, _WEAK)
    mask = image.point([0] * threshold + [255] * (256 - threshold), mode="1")
    estimate = _estimate(mask, cancel)
    if not estimate:
        return answer(None, _WEAK)
    angle, score = estimate
    if abs(angle) > 5:
        return answer(None, "The estimated tilt exceeds five degrees.", score)
    if not _lines(mask, angle, cancel):
        return answer(None, "Check for horizontal text and the correct page orientation.")
    if _conflict(mask, angle, cancel):
        return answer(
            None, "Different areas tilt in different directions. Check the page manually."
        )
    if abs(angle) < _LEVEL:
        return answer(0, "The text appears level.", score)
    return answer(round(angle * 100), "Review the suggested angle before applying it.", score)
