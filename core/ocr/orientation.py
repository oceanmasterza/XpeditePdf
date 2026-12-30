"""Review-only quarter-turn suggestions for visible, image-only Western scans.

Angles are clockwise corrections relative to the current view. Only aggregate
evidence and the current grayscale preview leave the worker.
"""

import io
import math
from collections import defaultdict
from contextlib import closing
from statistics import median
from time import monotonic

import pymupdf as pdf
from PIL import Image

from . import OcrCancelled, OcrError, overlay, recognize

_TIMEOUT = 20.0
_PIXELS = 2_000_000
_EDGE = 2800
_TURN = {
    0: None,
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}


def _remaining(cancel, deadline):
    if cancel.is_set():
        raise OcrCancelled("Orientation check cancelled.")
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise OcrError("Orientation check timed out.")
    return remaining


def _raster(session, index, cancel, deadline):
    # Guard against existing text, including hidden words and comments, just
    # as for OCR. Even a failed native trace must leave the live PDF untouched.
    with closing(session._candidate(session.past, cancel)) as probe:
        _remaining(cancel, deadline)
        page = probe[index]
        overlay._check_page(page)
        _remaining(cancel, deadline)
        return _render(page, lambda: _remaining(cancel, deadline))


def _render(page, check):
    """Bound each review raster before handing it to OCR or skew measurement."""
    area = page.rect
    dpi = int(
        min(
            180,
            72 * math.sqrt(_PIXELS / area.get_area()),
            72 * _EDGE / max(area.width, area.height),
        )
    )
    # The rasterizer rounds the two dimensions outward independently.
    while dpi >= 1:
        width = math.ceil(area.width * dpi / 72)
        height = math.ceil(area.height * dpi / 72)
        if width * height <= _PIXELS and max(width, height) <= _EDGE:
            pix = page.get_pixmap(dpi=dpi, colorspace=pdf.csGRAY, alpha=False, annots=False)
            check()
            if pix.width * pix.height <= _PIXELS and max(pix.width, pix.height) <= _EDGE:
                return pix, dpi
        dpi -= 1
    raise OcrError("This page is too large for a scan preview.")


def _evidence(words, clockwise):
    lines = defaultdict(list)
    for word in words:
        lines[word.line].append(word)
    good = []
    horizontal = 0
    for line in lines.values():
        # Tesseract can read sideways words with the same scores as upright
        # ones. Require left-to-right progression on each supporting line.
        if len(line) < 2:
            continue
        centres = [(w.x + w.width / 2, w.y + w.height / 2) for w in line]
        if any(x2 - x1 <= 2 * abs(y2 - y1) for (x1, y1), (x2, y2) in zip(centres, centres[1:])):
            continue
        evidence = []
        for word in line:
            if word.confidence < 75:
                continue
            try:
                word.text.encode("cp1252")
            except UnicodeEncodeError:
                continue
            letters = sum(c.isalpha() for c in word.text)
            if letters >= 2:
                evidence.append((word.confidence, min(letters, 12)))
        if len(evidence) >= 2:
            horizontal += 1
            good.extend(evidence)
    return dict(
        clockwise=clockwise,
        lines=horizontal,
        words=len(good),
        letters=sum(length for _, length in good),
        median=median(conf for conf, _ in good) if good else None,
    )


def _strong(item):
    return (
        item["lines"] >= 2 and item["words"] >= 5 and item["letters"] >= 20 and item["median"] >= 85
    )


def _decision(evidence):
    ranked = sorted(evidence, key=lambda item: item["letters"], reverse=True)
    first, second = ranked[:2]
    if not _strong(first):
        return dict(state="uncertain", clockwise=None, reason="weak", evidence=evidence)
    if any(map(_strong, ranked[1:])) or first["letters"] < 3 * second["letters"]:
        return dict(state="uncertain", clockwise=None, reason="conflict", evidence=evidence)
    angle = first["clockwise"]
    return dict(state="review" if angle else "upright", clockwise=angle, evidence=evidence)


def inspect(session, index, language, cancel, progress):
    """Return the suggested turn and current RGB preview without applying a change."""
    deadline = monotonic() + _TIMEOUT
    _remaining(cancel, deadline)
    if session.reason:
        raise OcrError(session.reason)
    if type(index) is not int or not 0 <= index < len(session.doc):
        raise ValueError("Choose a valid page.")
    progress(0, 4)
    _remaining(cancel, deadline)
    try:
        gray, dpi = _raster(session, index, cancel, deadline)
    except InterruptedError as exc:
        raise OcrCancelled("Orientation check cancelled.") from exc
    image = Image.frombytes("L", (gray.width, gray.height), gray.samples)
    low, high = image.getextrema()
    evidence = []
    for clockwise, method in _TURN.items():
        _remaining(cancel, deadline)
        if high - low >= 12:
            rotated = image.transpose(method) if method is not None else image
            stream = io.BytesIO()
            rotated.save(stream, format="PNG", dpi=(dpi, dpi), compress_level=1)
            words = recognize(
                stream.getvalue(), language, cancel=cancel, timeout=_remaining(cancel, deadline)
            )
            _remaining(cancel, deadline)
            evidence.append(_evidence(words, clockwise))
        progress(clockwise // 90 + 1, 4)
    _remaining(cancel, deadline)
    if low == 255:
        data = dict(state="blank", clockwise=None, reason="white", evidence=[])
    elif not evidence:
        data = dict(state="uncertain", clockwise=None, reason="contrast", evidence=[])
    else:
        data = _decision(evidence)
    rgb = pdf.Pixmap(pdf.csRGB, gray)
    data.update(width=rgb.width, height=rgb.height)
    _remaining(cancel, deadline)
    return data, rgb
