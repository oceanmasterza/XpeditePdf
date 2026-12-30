"""Independent saved-page checks for overlapping header and footer ranges."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth

from core.engine import Session
from tests.test_number_pages_independent import image_and_text

_ANGLES = (90, 0, 90, 180, 270, 0)
_CROP = (35, 22, 435, 322)


def _source(path):
    with pdf.open() as doc:
        for n, angle in enumerate(_ANGLES, 1):
            page = doc.new_page(width=480, height=360)
            page.insert_text((210, 180), f"Body {n}")
            page.set_rotation(angle)
            doc.xref_set_key(page.xref, "CropBox", "[" + " ".join(map(str, _CROP)) + "]")
        doc.save(path)


def _check_edge(diff, label, edge, side):
    # PDFium renders at two pixels per point in displayed orientation.
    width, height = diff.size
    y = 0 if edge == "top" else height - 100
    box = diff.crop((0, y, width, y + 100)).getbbox()
    if not label:
        assert box is None
        return
    assert box is not None
    left, top, right, bottom = box
    advance = 2 * stringWidth(label, "Helvetica", 11)
    space = width - advance
    x = {"left": 48, "center": space / 2, "right": space - 48}[side]
    baseline = 64 if edge == "top" else 36
    assert left == pytest.approx(x, abs=4)
    assert right == pytest.approx(x + advance, abs=4)
    assert baseline - 22 <= top <= baseline - 12
    assert baseline - 2 <= bottom <= baseline + 6


@pytest.mark.parametrize("top,bottom", [("left", "right"), ("center", "left"), ("right", "center")])
@pytest.mark.parametrize("footer_first", [1, 2])
def test_physical_headers_and_footers_survive_replay_and_save(tmp_path, top, bottom, footer_first):
    source, target = tmp_path / "Crop.pdf", tmp_path / "Report.pdf"
    _source(source)
    initial = source.read_bytes()
    with closing(Session(source)) as session:
        for position, first, template in [
            (f"top-{top}", 1, "Site {page} of {pages}"),
            (f"bottom-{bottom}", footer_first, "Log {page}/{pages}"),
        ]:
            session.edit(
                "number_pages",
                3,
                Event(),
                None,
                first=first,
                last=5,
                position=position,
                template=template,
            )
        session.edit("undo", 3, Event(), None)
        text = session.doc[3].get_text()
        assert "Site 4 of 6" in text and "Log" not in text
        session.edit("undo", 3, Event(), None)
        assert not session.state()["dirty"]
        assert session.doc[3].get_text().strip() == "Body 4"
        session.edit("redo", 3, Event(), None)
        session.edit("redo", 3, Event(), None)
        session.save(target, Event())
    assert source.read_bytes() == initial

    with (
        PdfReader(source, strict=True) as before,
        PdfReader(target, strict=True) as after,
        pdfium.PdfDocument(source) as original,
        pdfium.PdfDocument(target) as saved,
    ):
        assert len(after.pages) == len(saved) == len(_ANGLES)
        for i, angle in enumerate(_ANGLES):
            page = after.pages[i]
            assert page.rotation == angle and tuple(page.cropbox) == _CROP
            header = f"Site {i + 1} of 6" if 1 <= i < 5 else ""
            footer = f"Log {i + 1}/6" if footer_first <= i < 5 else ""
            image, body = image_and_text(original, i)
            result, text = image_and_text(saved, i)
            assert body == f"Body {i + 1}"
            expected = sorted(label for label in (body, header, footer) if label)
            assert sorted(text.splitlines()) == sorted(page.extract_text().splitlines()) == expected
            diff = ImageChops.difference(image, result)
            if not header:
                assert diff.getbbox() is None
                assert page.get_contents().get_data() == before.pages[i].get_contents().get_data()
                continue
            assert diff.crop((0, 100, diff.width, diff.height - 100)).getbbox() is None
            _check_edge(diff, header, "top", top)
            _check_edge(diff, footer, "bottom", bottom)
