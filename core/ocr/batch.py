"""Recognise one inclusive, zero-based page interval as one edit.

Report pages are one-based for display. Only the successful layers enter the
journal. Replaying a checkpoint must not require the engine or its data files.
"""

from statistics import median
from time import monotonic

import pymupdf as pdf
from pymupdf import mupdf as m

from . import OcrCancelled, OcrError, overlay
from .word_store import Words, retain, unpack


def _check(cancel):
    if cancel.is_set():
        raise OcrCancelled("OCR cancelled. No pages changed.")


class _Images(m.FzDevice2):
    """Keep only visible-page image bounds. Limit work for tiled drawings."""

    def __init__(self, bounds, cancel):
        super().__init__()
        self.bounds = bounds
        self.cancel = cancel
        self.boxes = set()
        self.failed = False
        self.large = False
        self.use_virtual_fill_image()
        self.use_virtual_fill_image_mask()

    def fill_image(self, ctx, image, ctm, *args):
        if self.large or self.failed:
            return
        try:
            if self.cancel.is_set():
                self.failed = True
                return
            box = pdf.Rect(m.ll_fz_transform_rect(m.fz_unit_rect, ctm)) & self.bounds
            if box.get_area() >= self.bounds.get_area() / 4:
                self.large = True
            elif not box.is_empty:
                self.boxes.add(tuple(box))
                if len(self.boxes) > 128:
                    self.failed = True
        except Exception:
            # Exceptions must not cross the MuPDF callback boundary.
            self.failed = True

    fill_image_mask = fill_image


def _covers_quarter(boxes, area):
    """Union of axis-aligned boxes, counting overlapping strips only once."""
    edges = sorted({x for box in boxes for x in box[::2]})
    total = 0
    for left, right in zip(edges, edges[1:]):
        bottom = -float("inf")
        for top, end in sorted((y, v) for x, y, u, v in boxes if x <= left and right <= u):
            total += (right - left) * max(0, end - max(top, bottom))
            bottom = max(bottom, end)
        if total >= area / 4:
            return True
    return False


def _large_image(page, cancel):
    _check(cancel)
    bounds = page.rect
    if not 0 < bounds.get_area() < float("inf"):
        raise ValueError("Invalid page area")
    device = _Images(bounds, cancel)
    cookie = m.FzCookie()
    try:
        m.fz_run_page_contents(page.this, device, m.FzMatrix(), cookie)
    finally:
        m.fz_close_device(device)
    _check(cancel)
    if device.failed or cookie.errors() or cookie.incomplete():
        raise ValueError("Incomplete image inspection")
    return device.large or _covers_quarter(device.boxes, bounds.get_area())


def prepare(doc, op, cancel, progress, preflight=None, *, store=None):
    first, last = op["page"], op["last"]
    if not (type(first) is int and type(last) is int and 0 <= first <= last < len(doc)):
        raise ValueError("Select a valid OCR page range.")
    _check(cancel)
    numbers = range(first, last + 1)
    report = dict(recognized=[], existing=[], blank=[], scores=[])
    layers = []
    # Preflight all pages before starting the first expensive recognition.
    # A bit per page would also work, but the byte map stays small on 100k pages.
    needs_scan = bytearray(len(numbers))
    pending = 0
    if preflight:
        preflight(0, len(numbers))
    updated = monotonic()
    try:
        for offset, index in enumerate(numbers):
            _check(cancel)
            page = doc[index]
            if overlay.has_text(page):
                report["existing"].append(index + 1)
                # Never change the skip decision or add a second text layer.
                try:
                    if _large_image(page, cancel):
                        report.setdefault("mixed", []).append(index + 1)
                except (
                    ValueError,
                    m.FzErrorFormat,
                    m.FzErrorSyntax,
                    m.FzErrorArgument,
                    m.FzErrorLimit,
                    m.FzErrorUnsupported,
                ):
                    report.setdefault("unclassified", []).append(index + 1)
            elif not page.get_contents():
                report["blank"].append(index + 1)
            else:
                overlay._check_geometry(page)
                needs_scan[offset] = 1
            if preflight and monotonic() - updated > 0.08:
                preflight(offset + 1, len(numbers))
                updated = monotonic()
        progress(0, len(numbers))
        updated = monotonic()
        for offset, index in enumerate(numbers):
            _check(cancel)
            if needs_scan[offset]:
                words = overlay.prepare(doc[index], op["language"], cancel, skip_white=True)
                pending += 1
                if pending == 4:
                    pdf.TOOLS.store_shrink(100)
                    pending = 0
                if words:
                    saved = retain(words, len(numbers), store, cancel)
                    layers.append(dict(page=index, words=saved))
                    report["recognized"].append(index + 1)
                    report["scores"].append(round(median(w["confidence"] for w in words), 1))
                else:
                    report["blank"].append(index + 1)
            if needs_scan[offset] or offset + 1 == len(numbers) or monotonic() - updated > 0.08:
                progress(offset + 1, len(numbers))
                updated = monotonic()
        _check(cancel)
    except (OcrCancelled, InterruptedError):
        raise
    except Exception as exc:
        raise OcrError(f"Page {index + 1} failed. No pages changed. {exc}") from exc
    finally:
        # The worker owns one document. Retaining decoded 300 dpi scans
        # between jobs consumed memory even after closing the page objects.
        pdf.TOOLS.store_shrink(100)
    report["blank"].sort()
    op["layers"] = layers
    return report


def validate(op):
    last = op["last"]
    previous = op["page"] - 1
    if type(last) is not int or not isinstance(op["layers"], list) or not op["layers"]:
        raise ValueError("Invalid OCR layer list.")
    for layer in op["layers"]:
        if not isinstance(layer, dict) or type(layer["page"]) is not int:
            raise ValueError("Invalid OCR layer.")
        if (
            not previous < layer["page"] <= last
            or not isinstance(layer["words"], (list, Words))
            or not layer["words"]
        ):
            raise ValueError("Invalid OCR page or words.")
        previous = layer["page"]


def apply(doc, op, cancel):
    if op["last"] >= len(doc):
        raise OcrError("The document no longer contains this OCR range.")
    for layer in op["layers"]:
        _check(cancel)
        index = layer["page"]
        try:
            overlay.apply(doc[index], unpack(layer["words"], cancel))
        except Exception as exc:
            raise OcrError(f"Page {index + 1} failed. No pages changed. {exc}") from exc
