"""DOCX occlusion guards must track PDF clips across graphics-state restores."""

from threading import Event

import pymupdf as pdf
import pytest

from core.word_layout import layout

_CUT = b"0 0 300 100 re W n "  # In PDF coordinates, below the text.
_FULL = b"0 0 300 240 re W n "
_STROKE = b"1 G 320 w 0 112 m 300 112 l S "


def _source(commands):
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=240)
        page.insert_text((20, 45), "Keep")
        (ref,) = page.get_contents()
        doc.update_stream(ref, doc.xref_stream(ref) + b"\n" + commands)
        page.set_rotation(90)
        doc.xref_set_key(page.xref, "UserUnit", "2")
        return doc.tobytes()


@pytest.mark.parametrize(
    "commands, exposed",
    [
        (b"q " + _CUT + _STROKE + b"Q", True),
        (b"q " + _CUT + b"q " + _FULL + _STROKE + b"Q " + _STROKE + b"Q", True),
        (b"q " + _FULL + b"q " + _CUT + _STROKE + b"Q " + _STROKE + b"Q", False),
        (b"q " + _CUT + _STROKE + b"Q q " + _FULL + _STROKE + b"Q", False),
        (b"q " + _CUT + _STROKE + b"Q " + _STROKE, False),
        # A path with multiple rectangles cannot be narrowed to its first one.
        (b"q 0 0 300 100 re 0 180 300 60 re W n " + _STROKE + b"Q", False),
    ],
)
def test_word_clip_scopes(commands, exposed):
    with pdf.open(stream=_source(commands)) as doc:
        page = doc[0]
        (ref,) = page.get_contents()
        before = doc.xref_object(page.xref), doc.xref_stream_raw(ref)
        # Independent evidence of whether the label still has any black ink.
        assert (min(page.get_pixmap().samples) < 128) == exposed
        if exposed:
            items, text = layout(page, Event())
            assert text and len(items) == 1 and items[0].spans[0]["text"] == "Keep"
        else:
            with pytest.raises(ValueError, match="cover text"):
                layout(page, Event())
        assert before == (doc.xref_object(page.xref), doc.xref_stream_raw(ref))
