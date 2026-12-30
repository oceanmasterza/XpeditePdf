"""Prepare OCR once, then replay invisible text in the edit history."""

import itertools
from collections import defaultdict
from math import sqrt
from statistics import median
from threading import Event

import pymupdf as pdf

from ..page_objects import check_rotation, detach_text_resources, page_text, text_trace
from . import OcrCancelled, OcrError, recognize


def has_text(page: pdf.Page):
    # Image replacement text in a marked stream or structure tree may be
    # searchable even when the paint trace contains no glyph operations.
    check_rotation(page)
    return bool(text_trace(page) or page_text(page, clip=pdf.INFINITE_RECT()).strip())


def _check_page(page: pdf.Page):
    if has_text(page):
        raise OcrError("This page already has text. Choose an image-only scan.")
    _check_geometry(page)


def _check_geometry(page: pdf.Page):
    if page.rotation not in (0, 90, 180, 270):
        raise OcrError("Only quarter-turn page rotations support OCR.")
    if page.parent.xref_get_key(page.xref, "UserUnit")[0] != "null":
        raise OcrError("OCR does not yet support custom page units.")
    if page.mediabox.x0 or page.mediabox.y0:
        raise OcrError("OCR does not yet support a displaced media box.")
    if page.rect.is_empty or page.rect.is_infinite:
        raise OcrError("No visible page area to recognize.")


def _encode(text: str, *, add_space: bool = False) -> str:
    # The simple Helvetica font uses PDF WinAnsi. Generate the complete hex
    # literal ourselves, including when the OCR text resembles PDF operators.
    try:
        encoded = text.encode("cp1252")
    except UnicodeEncodeError:
        raise OcrError(
            "The OCR text layer currently supports Western European text only."
        ) from None
    if not encoded or not text.isprintable() or any(c.isspace() for c in text):
        raise OcrError("Unsupported characters in an OCR word.")
    if add_space:
        encoded += b" "
    return f"[<{encoded.hex()}>]"


def _is_white(raster, cancel):
    """Exact gray sample check in bounded C-level chunks, with no Python pixel loop."""
    # PyMuPDF owns and releases this view in the Pixmap destructor.
    samples = raster.samples_mv
    for offset in range(0, len(samples), 262144):
        if cancel.is_set():
            raise OcrCancelled("OCR cancelled.")
        chunk = samples[offset : offset + 262144].tobytes()
        if chunk.count(255) != len(chunk):
            return False
    return True


def prepare(page: pdf.Page, language: str, cancel: Event, *, skip_white=False) -> list[dict]:
    """Recognize a scan without changing the PDF. Save visible point coordinates."""
    if cancel.is_set():
        raise OcrCancelled("OCR cancelled.")
    _check_page(page)
    area = page.rect
    dpi = int(
        min(
            300,
            72 * sqrt(16_000_000 / area.get_area()),
            72 * 8192 / max(area.width, area.height),
        )
    )
    if dpi < 1:
        raise OcrError("OCR cannot render this page safely at the current dimensions.")
    raster = page.get_pixmap(dpi=dpi, colorspace=pdf.csGRAY, alpha=False, annots=False)
    if cancel.is_set():
        raise OcrCancelled("OCR cancelled.")
    # A failed recognition on non-white ink must never become a silent skip.
    if skip_white and _is_white(raster, cancel):
        return []
    scale = 72 / dpi
    png = raster.tobytes("png")
    del raster
    words = recognize(png, language, cancel=cancel)
    if not words:
        raise OcrError("No words recognized. Check the page orientation and language.")
    if median(w.confidence for w in words) < 50:
        raise OcrError(
            "Recognition confidence is too low. Check the page orientation and language."
        )
    for first, second in itertools.pairwise(words):
        if first.line == second.line:
            dx = second.x + second.width / 2 - first.x - first.width / 2
            dy = second.y + second.height / 2 - first.y - first.height / 2
            if dx < abs(dy):
                raise OcrError("OCR needs horizontal text. Rotate sideways scans upright first.")
    records = []
    for w in words:
        _encode(w.text)
        box = [
            w.x * scale,
            w.y * scale,
            min((w.x + w.width) * scale, area.width),
            min((w.y + w.height) * scale, area.height),
        ]
        records.append(
            {
                "text": w.text,
                "rect": box,
                "line": list(w.line),
                "confidence": w.confidence,
            }
        )
    return records


def apply(page: pdf.Page, words: list[dict]) -> None:
    """Replay a prepared operation on a private candidate document.

    Uses one content stream per page and no external fonts. Callers must
    discard the candidate when an exception occurs, including after commit.
    """
    _check_page(page)
    if not words:
        raise OcrError("Cannot add an empty OCR layer.")
    detach_text_resources(page)
    occupied = {entry[4] for entry in page.get_fonts()}
    alias = next((name for name in ("helv", "Helvetica", "HELV") if name not in occupied), None)
    if alias is None:
        raise OcrError("Conflicting page font names prevent a safe OCR layer.")
    font = pdf.Font("helv")
    # A common baseline keeps words in the same searchable phrase even when
    # individual ink boxes vary with capitals, descenders and punctuation.
    lines = defaultdict(pdf.Rect)
    for word in words:
        box = pdf.Rect(word["rect"])
        if box.is_empty or box not in page.rect:
            raise OcrError("OCR results no longer fit this page.")
        lines[tuple(word["line"])] |= box
    shape = page.new_shape()
    rotation, inverse = page.rotation, page.derotation_matrix
    for index, word in enumerate(words):
        text = word["text"]
        # Some extractors do not infer whitespace from rotated text positions.
        continues = index + 1 < len(words) and words[index + 1]["line"] == word["line"]
        literal = _encode(text, add_space=continues)
        line = lines[tuple(word["line"])]
        box = pdf.Rect(word["rect"])
        size = line.height / (font.ascender - font.descender)
        origin = pdf.Point(box.x0, line.y0 + font.ascender * size) * inverse
        stretch = box.width / font.text_length(text, fontsize=size)
        matrix = pdf.Matrix(1, stretch) if rotation % 180 else pdf.Matrix(stretch, 1)
        written = shape.insert_text(
            origin,
            literal,
            fontname=alias,
            fontsize=size,
            render_mode=3,
            rotate=rotation,
            morph=(origin, matrix),
        )
        if written != 1:
            raise OcrError("Could not align the OCR text to the scan.")
    shape.commit()
    if "".join(page_text(page).split()) != "".join(w["text"] for w in words):
        raise OcrError("The OCR text layer could not be verified.")
