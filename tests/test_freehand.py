"""Check PDF Ink coordinates, rendered geometry and journal integrity independently."""

from contextlib import closing
from copy import deepcopy
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops, ImageDraw
from pypdf import PdfReader
from pypdf.generic import IndirectObject

from core import freehand
from core.engine import Session

CROP = (30, 18, 270, 178)
COMMENT = "Vérifier la pente\n入口 🖊"
STROKES = [
    [[9.5, 12.5], [58.5, 12.5], [58.5, 29.5]],
    [[25, 50], [42, 37], [63, 55], [25, 50]],
]


def make(tmp_path, rotation=0, unit=1, *, shared=False):
    path = tmp_path / "Plan.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=200)
        doc.xref_set_key(page.xref, "CropBox", "[30 18 270 178]")
        doc.xref_set_key(page.xref, "UserUnit", str(unit))
        page.set_rotation(rotation)
        doc.new_page(width=300, height=200)
        if shared:
            number = doc.get_new_xref()
            doc.update_object(number, "[]")
            for p in doc:
                doc.xref_set_key(p.xref, "Annots", f"{number} 0 R")
            # The original turn is itself an indirect PDF integer.
            angle = doc.get_new_xref()
            doc.update_object(angle, str(rotation))
            doc.xref_set_key(doc.page_xref(0), "Rotate", f"{angle} 0 R")
        doc.save(path)
    return path


def drawing(**options):
    return dict(strokes=deepcopy(STROKES), width=2, colour="#1859C4", comment=COMMENT) | options


def raw(x, y, angle, unit):
    """From top-left display points to unscaled bottom-left PDF operands."""
    x, y = x / unit, y / unit
    left, bottom, right, top = CROP
    return {
        0: (left + x, top - y),
        90: (left + y, bottom + x),
        180: (right - x, bottom + y),
        270: (right - y, top - x),
    }[angle]


def render(path, size, *, annots=True):
    with closing(pdfium.PdfDocument(path)) as doc, closing(doc[0]) as page:
        # PDFium exposes dimensions in default user space. Draw exactly
        # four pixels per physical point regardless of /UserUnit.
        scale = 4 * size[0] / page.get_width()
        with closing(page.render(scale=scale, draw_annots=annots)) as bitmap:
            frame = bitmap.to_pil().convert("RGB")
            assert frame.size == tuple(round(x * 4) for x in size)
            return frame


def check_pixels(before, after, strokes, width, colour):
    delta = ImageChops.difference(before, after)
    assert delta.getbbox()
    area = Image.new("L", before.size)
    pen = ImageDraw.Draw(area)
    radius = width * 2 + 2
    for stroke in strokes:
        chain = [(round(x * 4), round(y * 4)) for x, y in stroke]
        pen.line(chain, fill=255, width=radius * 2 + 1)
        for x, y in chain:
            pen.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
            assert after.getpixel((x, y)) == pytest.approx(tuple(bytes.fromhex(colour[1:])), abs=4)
    assert Image.composite(Image.new("RGB", before.size), delta, area).getbbox() is None
    # The first horizontal segment is isolated from the second path.
    y = round(strokes[0][0][1] * 4)
    span = [after.getpixel((150, iy)) for iy in range(max(0, y - 12), y + 13)]
    assert sum(min(pixel) < 190 for pixel in span) == pytest.approx(width * 4, abs=1)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("unit,width", [(0.5, 1), (1, 2), (2, 4)])
def test_ink_matches_display_under_crop_rotation_and_scale(tmp_path, rotation, unit, width):
    source = make(tmp_path, rotation, unit)
    original = source.read_bytes()
    target = tmp_path / "Review.pdf"
    size = [160 * unit, 240 * unit] if rotation % 180 else [240 * unit, 160 * unit]
    colour = freehand.COLOURS[rotation // 90]
    with closing(Session(source)) as session:
        info = freehand.info(session, Event(), index=0, revision=0)
        assert info == dict(index=0, revision=0, size=size, unit=unit)
        assert not session.doc.is_dirty
        command = drawing(width=width, colour=colour)
        session.edit("freehand", 0, Event(), None, **command)
        command["strokes"][0][0][1] = 0  # No references back into UI input.
        identifier = session.past[0]["identifier"]
        (review,) = session.marks(0, Event())["marks"]
        assert review["kind"] == "Ink" and review["identifier"] == identifier
        assert review["comment"] == COMMENT
        session.save(target, Event())
    assert source.read_bytes() == original
    with closing(PdfReader(target, strict=True)) as reader:
        page = reader.pages[0]
        assert page.rotation == rotation and tuple(page.cropbox) == CROP
        (ref,) = page["/Annots"]
        mark = ref.get_object()
        assert mark["/Subtype"] == "/Ink" and mark["/F"] == 4
        assert mark.raw_get("/P") == page.indirect_reference
        assert mark["/Contents"] == COMMENT and mark["/NM"] == identifier
        assert not mark.keys() & {"/T", "/M", "/Popup", "/CreationDate", "/CA", "/OC"}
        assert mark["/C"] == pytest.approx([v / 255 for v in bytes.fromhex(colour[1:])])
        assert mark["/BS"]["/S"] == "/S"
        assert mark["/BS"]["/W"] * unit == pytest.approx(width)
        for points, stroke in zip(mark["/InkList"], STROKES, strict=True):
            expected = [v for x, y in stroke for v in raw(x, y, rotation, unit)]
            assert list(points) == pytest.approx(expected, abs=0.001)
    before = render(source, size)
    assert render(target, size, annots=False).tobytes() == before.tobytes()
    check_pixels(before, render(target, size), STROKES, width, colour)


def test_unpainted_padding_can_cross_edges_and_shared_list_stays_private(tmp_path):
    source = make(tmp_path, 90, 2, shared=True)
    copy = tmp_path / "Edges.pdf"
    size = [320, 480]
    pad = freehand.margin(4)
    left, top, right, bottom = pad, pad, size[0] - pad, size[1] - pad
    strokes = [[[left, top], [right, top], [right, bottom], [left, bottom], [left, top]]]
    with closing(Session(source)) as session:
        session.edit("freehand", 0, Event(), None, **drawing(width=4, strokes=strokes, comment=""))
        assert not session.doc[1].annot_xrefs()
        session.save(copy, Event())
    with closing(PdfReader(copy, strict=True)) as reader:
        page = reader.pages[0]
        assert isinstance(page.raw_get("/Rotate"), IndirectObject) and page.rotation == 90
        assert reader.pages[1]["/Annots"] == []
        mark = page["/Annots"][0].get_object()
        assert "/Contents" not in mark and mark["/Rect"][0] < CROP[0]
    check_pixels(render(source, size), render(copy, size), strokes, 4, "#1859C4")


def test_review_recover_revise_and_remove_after_turn(tmp_path):
    source = make(tmp_path, 270, 1.3)
    original = source.read_bytes()
    target = tmp_path / "Recovered.pdf"
    with closing(Session(source)) as session:
        session.edit("freehand", 0, Event(), None, **drawing(comment=""))
        key = session.past[0]["identifier"]
        session.edit("comment", 0, Event(), None, identifier=key, comment=COMMENT)
        session.edit("rotate", 0, Event(), None, angle=90)
    with closing(Session(source)) as restored:
        (checkpoint,) = restored.journal.scan()
        assert restored.recover(checkpoint["id"], Event())["dirty"]
        (item,) = restored.marks(0, Event())["marks"]
        assert item["identifier"] == key and item["comment"] == COMMENT
        restored.edit("remove_mark", 0, Event(), None, identifier=key)
        assert not restored.marks(0, Event())["marks"]
        restored.edit("undo", 0, Event(), None)
        assert restored.marks(0, Event())["marks"] == [item]
        restored.edit("redo", 0, Event(), None)
        assert not restored.doc[0].annot_xrefs()
        restored.edit("undo", 0, Event(), None)
        restored.save(target, Event())
    with closing(Session(target)) as reopened:
        (item,) = reopened.marks(0, Event())["marks"]
        assert item["identifier"] is None and item["comment"] == COMMENT
        assert reopened.doc[0].rotation == 0
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    "options",
    [
        {"width": True},
        {"width": 3},
        {"width": 1.0},
        {"width": -2},
        {"colour": "#1859c4"},
        {"colour": "#1859C400"},
        {"colour": 1},
        {"comment": None},
        {"comment": " "},
        {"comment": "Hidden\0"},
        {"comment": "one\rtwo"},
        {"identifier": "mark-" + "0" * 32},
        {"mark": "ink"},
        {"extra": 1},
        {"strokes": []},
        {"strokes": [[]]},
        {"strokes": [[[1, 2]]]},
        {"strokes": [[[20, 30], [20, 30]]]},
        {"strokes": [[[20, 30], [40]]]},
        {"strokes": [[[20, 30], [1.049, 40]]]},
        {"strokes": [[[20, 30], [50, 159]]]},
        {"strokes": [[[20, 30], [239, 40]]]},
        *(
            {"strokes": [[[20, 30], [40, n]]]}
            for n in (None, True, float("nan"), float("inf"), -1, 0, 2_000_001)
        ),
    ],
)
def test_invalid_input_never_marks_or_checkpoints(tmp_path, options):
    source = make(tmp_path)
    with closing(Session(source)) as session:
        status = session.state()
        with pytest.raises(ValueError):
            session.edit("freehand", 0, Event(), None, **drawing(**options))
        assert session.state() == status and not session.doc.is_dirty
        assert not session.journal.scan() and not session.doc[0].annot_xrefs()


def test_replay_shape_and_size_boundaries():
    op = dict(kind="freehand", mark="ink", page=0, identifier="mark-" + "a" * 32, **drawing())
    freehand.validate(op)
    segment = [[3, 5], [6, 9]]
    valid = [segment] * freehand.MAX_STROKES
    freehand.validate(dict(op, strokes=valid))
    for change in (
        {"kind": "note"},
        {"mark": "Ink"},
        {"identifier": "mark-123"},
        {"page": -1},
        {"page": True},
        {"extra": True},
        {"strokes": valid + [segment]},
        {"strokes": [segment * (freehand.MAX_POINTS // 2), segment]},
    ):
        with pytest.raises(ValueError):
            freehand.validate(op | change)
    for key in op:
        partial = op.copy()
        partial.pop(key)
        with pytest.raises(ValueError):
            freehand.validate(partial)


def test_replay_rechecks_geometry_and_identity(tmp_path):
    source = make(tmp_path)
    with closing(Session(source)) as session:
        for index, revision in [(2, 0), (True, 0), (0, 1), (0, False)]:
            with pytest.raises(ValueError):
                freehand.info(session, Event(), index=index, revision=revision)
        op = dict(kind="freehand", page=0, **drawing())
        freehand.prepare(session, op, Event())
        with pdf.open(source) as candidate:
            with pytest.raises(ValueError):
                freehand.apply(candidate[1], op, Event())
            with pytest.raises(ValueError):
                freehand.apply(candidate[0], op | {"strokes": [[[0, 5], [8, 9]]]}, Event())
            assert not candidate.is_dirty
            freehand.apply(candidate[0], op, Event())
            with pytest.raises(ValueError, match="identity"):
                freehand.apply(candidate[0], op, Event())
            assert len(candidate[0].annot_xrefs()) == 1


def test_cancel_after_native_creation_keeps_working_copy_and_checkpoint(tmp_path, monkeypatch):
    source = make(tmp_path, 90)
    original = source.read_bytes()
    cancel = Event()
    create = pdf.Page.add_ink_annot

    def interrupt(*args):
        ink = create(*args)
        cancel.set()
        return ink

    with closing(Session(source)) as session:
        before = session.edit("rotate", 0, Event(), None, angle=90)
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(pdf.Page, "add_ink_annot", interrupt)
            with pytest.raises(InterruptedError):
                session.edit("freehand", 0, cancel, None, **drawing())
        assert cancel.is_set() and session.state() == before
        assert not session.doc[0].annot_xrefs() and journal.read_bytes() == checkpoint
        session.edit("freehand", 0, Event(), None, **drawing())
        assert len(session.doc[0].annot_xrefs()) == 1
    assert source.read_bytes() == original
