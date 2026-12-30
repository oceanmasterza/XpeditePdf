"""Project OCR layers through page operations without modifying past revisions.

Corrections address the current page and word position. During candidate replay
they are folded into the original invisible layer. The source is never redacted,
a second searchable string is never appended, and undo retains the old values.
"""

from dataclasses import dataclass, replace

import pymupdf as pdf

from ..history import reindex
from . import OcrError, overlay
from .word_store import Words, unpack


@dataclass(frozen=True)
class Layer:
    key: tuple[int, int]
    words: list[dict] | Words
    turn: int = 0


def check_changes(changes):
    if not isinstance(changes, list) or not changes:
        raise ValueError("Choose an OCR word to correct.")
    seen = set()
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"word", "text"}:
            raise ValueError("Invalid OCR correction.")
        word, text = change["word"], change["text"]
        if type(word) is not int or word < 0 or word in seen or not isinstance(text, str):
            raise ValueError("Invalid or repeated OCR word.")
        seen.add(word)
        overlay._encode(text)


def _lookup(pages, index):
    if type(index) is not int or index not in pages:
        raise ValueError("Choose a page recognised with OCR in this editing session.")
    current = pages[index]
    if sum(layer.key == current.key for layer in pages.values()) > 1:
        raise ValueError("Correct this OCR layer before duplicating the page.")
    return current


def project(history):
    """Return the current per-page layer and the corrected recognition inputs."""
    pages = {}
    revisions = {}
    for step, op in enumerate(history):
        kind, index = op["kind"], op["page"]
        if kind == "ocr":
            pages[index] = Layer((step, index), op["words"])
        elif kind == "ocr_range":
            for layer in op["layers"]:
                page = layer["page"]
                pages[page] = Layer((step, page), layer["words"])
        elif kind == "correct_ocr":
            current = _lookup(pages, index)
            check_changes(op["changes"])
            words = unpack(current.words).copy()
            for change in op["changes"]:
                position, text = change["word"], change["text"]
                if position >= len(words):
                    raise ValueError("No such OCR word on this page.")
                if words[position]["text"] == text:
                    raise ValueError("The OCR word is unchanged.")
                words[position] = dict(words[position], text=text, corrected=True)
            revisions[current.key] = words
            pages[index] = replace(current, words=words)
        elif kind == "resize_page" and index in pages:
            raise ValueError(
                "Resize before running OCR, or save and reopen a searchable copy first."
            )
        elif kind == "crop_page" and index in pages:
            raise ValueError(
                "Crop before running OCR on this page. To keep the recognised words, "
                "save a copy and open it before cropping."
            )
        elif kind == "rotate" and index in pages:
            layer = pages[index]
            pages[index] = replace(layer, turn=(layer.turn + op["angle"]) % 360)
        else:
            pages = reindex(pages, op)
    return pages, revisions


def edits(history):
    if not any(op["kind"] == "correct_ocr" for op in history):
        yield from history
        return
    _, revisions = project(history)
    for step, op in enumerate(history):
        if op["kind"] == "correct_ocr":
            continue
        if op["kind"] == "ocr" and (step, op["page"]) in revisions:
            yield dict(op, words=revisions[step, op["page"]])
        elif op["kind"] == "ocr_range":
            layers = [
                dict(layer, words=revisions.get((step, layer["page"]), layer["words"]))
                for layer in op["layers"]
            ]
            yield dict(op, layers=layers)
        else:
            yield op


def review(doc, history, index):
    layer = _lookup(project(history)[0], index)
    area = doc[index].rect
    if layer.turn not in (0, 90, 180, 270):
        raise OcrError("Review requires quarter-turn rotation.")
    dx = area.width if layer.turn in (90, 180) else 0
    dy = area.height if layer.turn in (180, 270) else 0
    transform = pdf.Matrix(layer.turn) * pdf.Matrix(1, 0, 0, 1, dx, dy)
    return dict(
        words=[
            dict(
                text=w["text"],
                confidence=w["confidence"],
                corrected=w.get("corrected", False),
                rect=list(pdf.Rect(w["rect"]) * transform),
            )
            for w in unpack(layer.words)
        ]
    )
