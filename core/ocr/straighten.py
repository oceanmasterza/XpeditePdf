"""Review a small tilt using a disposable copy of the current revision."""

from contextlib import closing
from time import monotonic

import pymupdf as pdf
from PIL import Image

from .. import deskew
from . import OcrCancelled, OcrError, skew
from .orientation import _render


def inspect(session, index, revision, cancel, progress):
    """Return a review suggestion and an upright-screen grayscale preview in RGB."""
    deadline = monotonic() + 20

    def check():
        if cancel.is_set():
            raise OcrCancelled("Scan check cancelled.")
        if monotonic() > deadline:
            raise OcrError("Scan check timed out.")

    check()
    if session.reason:
        raise OcrError(session.reason)
    if type(revision) is not int or revision != session.revision:
        raise ValueError("The document changed. Check the scan again.")
    if type(index) is not int or not 0 <= index < len(session.doc):
        raise ValueError("Choose a valid page.")
    progress(0, 3)
    check()
    try:
        with closing(session._candidate(session.past, cancel)) as probe:
            check()
            page = probe[index]
            deskew.check(page, cancel)
            area = page.rect
            progress(1, 3)
            check()
            gray, _ = _render(page, check)
            if probe.is_repaired:
                raise ValueError("Could not read the scan reliably.")
        progress(2, 3)
        check()
        with Image.frombytes("L", (gray.width, gray.height), gray.samples) as image:
            data = skew.measure(image, cancel)
    except InterruptedError as exc:
        raise OcrCancelled("Scan check cancelled.") from exc
    check()
    rgb = pdf.Pixmap(pdf.csRGB, gray)
    data.update(width=rgb.width, height=rgb.height, paper=[area.width, area.height])
    progress(3, 3)
    check()
    return data, rgb
