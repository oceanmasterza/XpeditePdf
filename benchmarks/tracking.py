"""Measure whole-word replacement inside an already tracked line."""

from contextlib import closing
from io import BytesIO
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import pymupdf as pdf
import pypdfium2 as pdfium
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session

FACES = sorted(set(pdf.Base14_fontnames) - {"Symbol", "ZapfDingbats"})
START, MONTH, AFTER, TARGET = "Open ", "October", " plan", "August"
SIZE = 18


def line(face, step, changed=False):
    dest = BytesIO()
    c = Canvas(dest, pagesize=(380, 140), invariant=True)
    c.setFont(face, SIZE)
    c.setFillColorRGB(0.125, 0.375, 0.625)

    def advance(value):
        return c.stringWidth(value) + step * len(value)

    if changed:
        x = 40
        for value, old in [(START, START), (TARGET, MONTH), (AFTER, AFTER)]:
            c.drawString(x, 80, value, charSpace=step)
            x += advance(old)
    else:
        c.drawString(40, 80, START + MONTH + AFTER, charSpace=step)
    c.showPage()
    c.save()
    return dest.getvalue()


def pixels(data):
    with pdfium.PdfDocument(data) as document:
        return document[0].render(scale=2).to_pil().convert("RGB").tobytes()


def positions(data):
    with pdf.open(stream=data, filetype="pdf") as document:
        return [
            (ch[0], ch[2][0], ch[2][1]) for s in document[0].get_texttrace() for ch in s["chars"]
        ]


def trial(folder, face, step):
    source, output = folder / "original.pdf", folder / "copy.pdf"
    original, reference = line(face, step), line(face, step, True)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        words = session.render(0, 1)[0]["words"]
        assert [w[4] for w in words] == ["Open", MONTH, "plan"]
        rects = [words[1][:4]]
        try:
            session.edit("replace", 0, Event(), lambda *_: None, rects=rects, value=TARGET)
        except ValueError as error:
            assert not session.state()["dirty"] and source.read_bytes() == original
            return "refused", str(error)
        session.save(output, Event())
    assert source.read_bytes() == original
    data = output.read_bytes()
    expected, saved = positions(reference), positions(data)
    if len(saved) != len(expected) or any(
        a != b or not isclose(x, u, abs_tol=0.01) or not isclose(y, v, abs_tol=0.01)
        for (a, x, y), (b, u, v) in zip(saved, expected, strict=True)
    ):
        return "different glyph positions", face
    if PdfReader(output, strict=True).pages[0].extract_text().split() != ["Open", TARGET, "plan"]:
        return "different extraction", face
    if pixels(data) != pixels(reference):
        return "different pixels", face
    return "exact", ""


if __name__ == "__main__":
    import json
    from collections import Counter

    build = Path("build")
    build.mkdir(exist_ok=True)
    report = {}
    for step in (-0.5, 0, 0.75):
        checks = []
        for face in FACES:
            with (
                TemporaryDirectory(dir=build) as wd,
                patch.dict("os.environ", LOCALAPPDATA=str(Path(wd).resolve())),
            ):
                result, detail = trial(Path(wd), face, step)
                checks.append((result, detail))
        report[str(step)] = dict(Counter(result for result, detail in checks))
        report[str(step)]["reasons"] = sorted({detail for _, detail in checks if detail})
    print(json.dumps(report, indent=2))
    if any(group.get("exact") != len(FACES) for group in report.values()):
        raise SystemExit(
            "Tracked line does not match the independent appearance and extraction reference."
        )
