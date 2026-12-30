"""Run python -m benchmarks.text_appearance to compare simple substitutions with PDFium."""

import json
import os
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import pypdfium2 as pdfium
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session

ROOT = Path(__file__).resolve().parents[1] / "build"
faces = [
    family + variant
    for family, variants in {
        "Helvetica": ["", "-Bold", "-Oblique", "-BoldOblique"],
        "Courier": ["", "-Bold", "-Oblique", "-BoldOblique"],
        "Times": ["-Roman", "-Bold", "-Italic", "-BoldItalic"],
    }.items()
    for variant in variants
]


def fixture(path, word):
    draw = Canvas(str(path), invariant=True, pagesize=(360, 180))
    for face in faces:
        draw.setFillColorRGB(0.125, 0.375, 0.625)
        draw.setFont(face, 16)
        draw.drawString(52, 90, word)
        draw.showPage()
    draw.save()


def render(document, index):
    page = document[index]
    bitmap = page.render(scale=2)
    try:
        return bitmap.to_pil().tobytes()
    finally:
        bitmap.close()
        page.close()


def trial(td):
    path = Path(td)
    source = path / "in.pdf"
    target = path / "reference.pdf"
    fixture(source, "Reports")
    fixture(target, "Tests")
    rows = []
    with closing(Session(source)) as s, pdfium.PdfDocument(target) as expected:
        for i, face in enumerate(faces):
            r = s.doc[i].get_text("words")[0][:4]
            try:
                s.edit("replace", i, Event(), lambda *_: None, rects=[r], value="Tests")
                actual = s.doc[i].get_texttrace()[0]
                with pdfium.PdfDocument(s.doc.tobytes()) as doc:
                    same = render(doc, i) == render(expected, i)
                rows.append(
                    dict(
                        source=face,
                        result=actual["font"],
                        rgb=actual["color"],
                        size=actual["size"],
                        pixels=same,
                    )
                )
            except ValueError as e:
                rows.append(dict(source=face, error=str(e)))
        s.journal.clear()
    return rows


if __name__ == "__main__":
    ROOT.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT) as td, patch.dict(os.environ, LOCALAPPDATA=td):
        rows = trial(td)
    print(
        json.dumps(
            dict(cases=rows, exact_pixels=sum(row.get("pixels", False) for row in rows)), indent=2
        )
    )
