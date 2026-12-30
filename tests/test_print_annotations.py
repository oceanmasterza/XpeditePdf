"""Check the worker's screen and print RGB frames without Qt or a printer."""

import json
from contextlib import closing
from threading import Event
from types import SimpleNamespace

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader

from core import worker

# All combinations of Invisible, Hidden, Print, NoView. Also omit /F once.
FLAGS = [None, *range(8), *range(32, 40)]
WIDTH, HEIGHT = 32 * len(FLAGS), 96


def sample(image, rotation):
    """Sample a solid interior patch after crop and clockwise rotation."""
    w, h = image.size
    scale = w // (HEIGHT if rotation % 180 else WIDTH)
    assert scale > 0
    result = []
    for i, flag in enumerate(FLAGS):
        x, y = (32 * i + 16) * scale, 32 * scale
        pt = {0: (x, y), 90: (w - y, x), 180: (w - x, h - y), 270: (y, h - x)}[rotation]
        color = image.getpixel(pt)[:3]
        assert color in ((255, 0, 0), (255, 255, 255))
        if color == (255, 0, 0):
            result.append(flag)
    return result


def frames(path, rotation, fit):
    w, h = (HEIGHT, WIDTH) if rotation % 180 else (WIDTH, HEIGHT)
    screen = dict(action="render", index=0, zoom=1)
    paper = dict(action="print_page", index=0, zoom=2)
    if fit:
        paper["fit_points"] = [2 * w, 2 * h]
    requests = iter(
        [dict(action="open", path=str(path)), screen, paper, screen, dict(action="stop")]
    )
    out = []
    pipe = SimpleNamespace(
        recv_bytes=lambda: json.dumps(next(requests)).encode(),
        send_bytes=lambda b: out.append(bytes(b)),
        close=lambda: None,
    )
    worker.run(pipe, Event())
    parts = iter(out)
    assert json.loads(next(parts))["data"]["can_print"]
    for scale in (1, 4 if fit else 2, 1):
        header = json.loads(next(parts))
        assert header["pixels"]
        data = header["data"]
        size = data["width"], data["height"]
        assert size == (scale * w, scale * h)
        raw = bytearray()
        while len(raw) < size[0] * size[1] * 3:
            chunk = next(parts)
            assert 0 < len(chunk) <= worker.STRIP_BYTES
            raw.extend(chunk)
        assert len(raw) == size[0] * size[1] * 3
        yield Image.frombytes("RGB", size, bytes(raw))
    assert not list(parts)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("fit", [False, True])
def test_print_annotation_visibility(tmp_path, monkeypatch, rotation, fit):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "marks.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=WIDTH + 30, height=HEIGHT + 30)
        for i, flags in enumerate(FLAGS):
            x = 15 + 32 * i
            mark = page.add_rect_annot((x + 4, 35, x + 28, 59))
            mark.set_colors(stroke=(1, 0, 0), fill=(1, 0, 0))
            mark.update()
            if flags is None:
                mark.this.pdf_annot_obj().pdf_dict_dels("F")
            else:
                mark.set_flags(flags)
        page.set_cropbox((15, 15, 15 + WIDTH, 15 + HEIGHT))
        page.set_rotation(rotation)
        doc.save(path)
    original = path.read_bytes()
    with path.open("rb") as stream:
        page = PdfReader(stream, strict=True).pages[0]
        assert [ref.get_object().get("/F") for ref in page["/Annots"]] == FLAGS
    before, printed, after = frames(path, rotation, fit)
    assert sample(before, rotation) == [None, 0, 4]
    assert sample(printed, rotation) == [4, 36]
    assert after.tobytes() == before.tobytes()
    with closing(pdfium.PdfDocument(path)) as reference, closing(reference[0]) as page:
        for intent, actual in [(None, before), ("print", printed)]:
            with closing(page.render(draw_annots=True, optimize_mode=intent)) as bitmap:
                expected = sample(bitmap.to_pil(), rotation)
                # Recognized Square + Invisible is shown by PDFium, hidden by MuPDF.
                assert sample(actual, rotation) == [f for f in expected if not ((f or 0) & 1)]
    assert path.read_bytes() == original
