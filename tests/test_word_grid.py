"""Ruled PDF tables stay editable without losing text or rewriting PDF objects."""

from collections import Counter
from threading import Event

import pymupdf as pdf
import pytest

from core.word_grid import grids
from core.word_layout import Paragraph, Table, layout


def _sheet(angle=0, mode="lines"):
    with pdf.open() as doc:
        page = doc.new_page(width=420, height=340)
        page.insert_text((32, 33), "Outside")
        pen = page.new_shape()
        for n in range(4):
            x, y = 30 + n * 70, 52 + n * 25
            if not (mode == "missing" and n == 0):
                pen.draw_line((x, 77 if mode == "merged" and n == 1 else 52), (x, 127))
            pen.draw_line((30, y), (240, y))
        pen.finish(closePath=False, stroke_opacity=int(mode != "invisible"))
        pen.commit()
        for r in range(3):
            for c in range(3):
                x = 94 if mode == "crossing" and not (r or c) else 36 + 70 * c
                page.insert_text((x, 68 + 25 * r), f"R{r}C{c}", fontsize=10)
        page.set_cropbox(pdf.Rect(10, 12, 395, 325))
        doc.xref_set_key(page.xref, "UserUnit", "2")
        if angle == 90:
            node = pdf.mupdf.pdf_lookup_page_obj(pdf._as_pdf_document(doc), 0)
            pdf.mupdf.pdf_dict_dels(node, "Rotate")
            parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
            doc.xref_set_key(parent, "Rotate", "90")
        elif angle == 270:
            ref = doc.get_new_xref()
            doc.update_object(ref, "270")
            doc.xref_set_key(page.xref, "Rotate", f"{ref} 0 R")
        else:
            page.set_rotation(angle)
        return doc.tobytes()


def _objects(doc):
    return [(doc.xref_object(n), doc.xref_stream_raw(n)) for n in range(1, doc.xref_length())]


def _text(p):
    return "".join(span["text"] for span in p.spans)


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_word_grid_exact_cells_and_unchanged_objects(angle, capsys):
    with pdf.open(stream=_sheet(angle)) as doc:
        page = doc[0]
        assert page.rotation == angle
        if angle == 90:
            assert "Rotate" not in doc.xref_get_keys(page.xref)
        elif angle == 270:
            assert doc.xref_get_key(page.xref, "Rotate")[0] == "xref"
        before = _objects(doc)
        (rows,) = grids(page)
        assert not doc.is_dirty and not hasattr(page, "table_settings")
        assert _objects(doc) == before
        assert rows[0][0] == pdf.Rect(40, 80, 180, 130)
        assert rows[-1][-1] == pdf.Rect(320, 180, 460, 230)
        items, text = layout(page, Event())
        assert text and _objects(doc) == before
        header, table = items
        assert isinstance(header, Paragraph) and _text(header) == "Outside"
        assert isinstance(table, Table)
        assert [[[_text(p) for p in cell] for cell in row] for row in table.rows] == [
            [[f"R{r}C{c}"] for c in range(3)] for r in range(3)
        ]
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("mode", ["missing", "merged", "invisible", "crossing", "failed"])
def test_word_grid_fallback_keeps_text_once(mode, monkeypatch):
    if mode == "failed":
        monkeypatch.setattr(pdf.Page, "find_tables", lambda *a, **kw: None)
    with pdf.open(stream=_sheet(mode=mode)) as doc:
        page = doc[0]
        assert bool(grids(page)) == (mode == "crossing")
        items, text = layout(page, Event())
        assert text and all(isinstance(item, Paragraph) for item in items)
        assert Counter(_text(item) for item in items) == Counter(
            ["Outside", *(f"R{r}C{c}" for r in range(3) for c in range(3))]
        )
