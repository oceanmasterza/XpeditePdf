"""Replacing an image must not leave old accessible descriptions searchable."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from PIL import Image

from core.editing import images
from core.engine import Session
from tests.test_search_images import make_sheet


@pytest.mark.parametrize(
    "mode", ["direct", "structure", "property", "stream_array", "escaped", "mixed"]
)
@pytest.mark.parametrize("single", [False, True])
def test_labelled_graphic_blocks_replacement(tmp_path, mode, single):
    source, replacement = tmp_path / "labelled.pdf", tmp_path / "new.png"
    with pdf.open() as doc:
        make_sheet(doc, mode)
        doc.save(source)
    Image.new("RGB", (24, 24), (255, 55, 79)).save(replacement)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        session.edit("rotate", 0, Event(), lambda *_: None, angle=90)
        page = session.doc[0]
        assert page.search_for("TargetOne")
        (item,) = images(page)
        assert "label" in item["blocked"]
        opts = {"xref": item["xref"], "path": str(replacement)}
        if single:
            # The picker may already have detected an unsafe tagged document.
            opts["occurrence"] = 0
        saved = session.state()
        (journal,) = tmp_path.rglob("*.dpapi")
        protected = journal.read_bytes()
        with pytest.raises(ValueError, match="label|description"):
            session.edit("image", 0, Event(), lambda *_: None, **opts)
        assert session.state() == saved
        assert session.doc[0].search_for("TargetOne")
        assert journal.read_bytes() == protected
        session.edit("undo", 0, Event(), lambda *_: None)
        assert session.doc[0].rotation == 0
    assert source.read_bytes() == original
