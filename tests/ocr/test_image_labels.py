"""Never replace searchable text supplied by an image or its structure element."""

from contextlib import closing
from threading import Event
from unittest.mock import patch

import pymupdf as pdf
import pytest

from core.engine import Session
from core.ocr import OcrError, orientation
from tests.test_invalid_angle import sheet
from tests.test_search_images import make_sheet


@pytest.mark.parametrize("mode", ["direct", "structure", "property", "inline"])
def test_preserve_searchable_image_labels(tmp_path, mode):
    path = tmp_path / "Label.pdf"
    with pdf.open() as doc:
        make_sheet(doc, mode)
        page = doc[0]
        doc.update_stream(page.get_contents()[-1], b"")
        parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
        doc.xref_set_key(parent, "Rotate", "-90")
        doc.update_object(page.xref, doc.xref_object(page.xref).replace("/Rotate 0", ""))
        doc.save(path)
    before = path.read_bytes()
    with (
        closing(Session(path)) as session,
        patch.object(orientation, "recognize") as check,
        patch("core.ocr.overlay.recognize") as read,
    ):
        ref = session.doc[0].xref
        assert "Rotate" not in session.doc.xref_get_keys(ref)
        original = session.doc.xref_object(ref)
        assert session.render(0, 1)[0]["rotation"] == 270
        assert session.find(0, "TargetOne", 1, Event(), print)["hits"]
        with pytest.raises(OcrError, match="already has text"):
            orientation.inspect(session, 0, "eng", Event(), print)
        with pytest.raises(OcrError, match="already has text"):
            session.edit("ocr", 0, Event(), print, language="eng")
        result = session.edit("ocr_range", 0, Event(), print, last=0, language="eng")
        assert result["ocr_report"]["existing"] == [1]
        assert session.doc.xref_object(ref) == original
        assert not session.past and not session.state()["dirty"]
        check.assert_not_called()
        read.assert_not_called()
    assert path.read_bytes() == before


def test_orientation_rejects_invalid_inherited_angle(tmp_path):
    path = tmp_path / "Malformed.pdf"
    sheet(path, "45", inherited=True, indirect=True)
    with closing(Session(path)) as session, patch.object(orientation, "recognize") as check:
        with pytest.raises(ValueError, match="rotation"):
            orientation.inspect(session, 0, "eng", Event(), print)
        assert not session.past and not session.doc.is_dirty
        check.assert_not_called()


def test_full_page_label_outside_default_clip(tmp_path):
    from core.ocr import overlay

    from .targets import SAMPLES
    from .test_orientation import _scan

    path = tmp_path / "Full bleed.pdf"
    with pdf.open(stream=_scan(SAMPLES["eng"]), filetype="pdf") as doc:
        page = doc[0]
        ref = page.get_contents()[0]
        label = b"/Figure << /ActualText (Original invoice 7821) >> BDC\n"
        doc.update_stream(ref, label + doc.xref_stream(ref) + b"\nEMC\n")
        page.set_rotation(90)
        doc.save(path)
    with closing(Session(path)) as session, patch.object(orientation, "recognize") as check:
        assert overlay.has_text(session.doc[0])
        with pytest.raises(OcrError, match="already has text"):
            orientation.inspect(session, 0, "eng", Event(), print)
        check.assert_not_called()
