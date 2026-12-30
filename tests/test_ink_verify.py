"""Check the visible freehand drawing and reject damaged staged copies."""

from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core import engine, freehand, mark_verify, snapshot, storage

STROKES = [
    [[44, 60], [94, 60], [94, 87]],
    [[48, 102], [84.5, 109.5], [111, 120], [140, 128]],
]
COMMENT = "Réviser ici\n入口 🙂"


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))


@pytest.mark.parametrize(
    "rotation,unit,width,colour,comment",
    [
        (0, 1, 2, "#1859C4", ""),
        (90, 0.5, 1, "#CB3138", COMMENT),
        (180, 1.3, 2, "#16775B", COMMENT),
        (270, 3, 4, "#222B37", ""),
    ],
)
def test_raw_placement_and_visible_pen_lift(tmp_path, rotation, unit, width, colour, comment):
    source, out = tmp_path / "Page.pdf", tmp_path / "Ink.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=480, height=580)
        page.set_cropbox(pdf.Rect(20, 30, 440, 530))
        page.set_rotation(rotation)
        doc.xref_set_key(page.xref, "UserUnit", str(unit))
        doc.save(source)
    original = source.read_bytes()
    with closing(engine.Session(source)) as session:
        session.edit(
            "freehand",
            0,
            Event(),
            None,
            strokes=STROKES,
            width=width,
            colour=colour,
            comment=comment,
        )
        session.save(out, Event())
    assert source.read_bytes() == original

    def raw(x, y):
        x, y = x / unit, y / unit
        x, y = {
            0: (x, y),
            90: (y, 500 - x),
            180: (420 - x, 500 - y),
            270: (420 - y, x),
        }[rotation]
        return 20 + x, 550 - y

    with closing(PdfReader(out, strict=True)) as saved:
        (ref,) = saved.pages[0]["/Annots"]
        ink = ref.get_object()
        assert ink["/Subtype"] == "/Ink" and ink["/F"] == 4
        assert ink.get("/Contents", "") == comment and ("/Contents" in ink) == bool(comment)
        assert ink["/BS"]["/S"] == "/S"
        assert ink["/BS"]["/W"] * unit == pytest.approx(width)
        assert ink["/Rect"] == ink["/AP"]["/N"]["/BBox"]
        for path, stroke in zip(ink["/InkList"], STROKES, strict=True):
            expected = [value for point in stroke for value in raw(*point)]
            assert path == pytest.approx(expected, abs=0.001)
    # PDFium measures in raw page units. A diagonal connector between the two
    # strokes would cross (71, 94.5). The actual gap should be entirely white.
    scale = 2 if unit < 2 else 1
    with (
        pdfium.PdfDocument(out) as saved,
        closing(saved[0]) as page,
        closing(page.render(scale=unit * scale, draw_annots=True)) as frame,
    ):
        rgb = frame.to_pil().convert("RGB")
        ink = rgb.getpixel((70 * scale, 60 * scale))
        assert ink == pytest.approx(tuple(bytes.fromhex(colour[1:])), abs=2)
        assert rgb.getpixel((71 * scale, int(94.5 * scale))) == (255, 255, 255)


def _op():
    return dict(
        kind="freehand",
        mark="ink",
        identifier="mark-" + "a" * 32,
        page=0,
        strokes=STROKES,
        colour="#1859C4",
        width=2,
        comment=COMMENT,
    )


def test_scaled_paper_allows_single_precision_appearance_padding():
    unit = 500
    op = _op()
    paths = [[(40, 50), (90, 40), (120, 60)], [(64, 80), (45, 82)]]
    op.update(width=1, strokes=[[[x * unit, y * unit] for x, y in row] for row in paths])
    wanted = {0: {op["identifier"]: op}}
    with pdf.open() as doc:
        page = doc.new_page(width=640, height=500)
        doc.xref_set_key(page.xref, "UserUnit", str(unit))
        freehand.apply(doc[0], op, Event())
        data = doc.tobytes(garbage=1)
        with (
            pdf.open(stream=data) as native,
            closing(PdfReader(BytesIO(data), strict=True)) as other,
        ):
            mark_verify.check(doc, native, wanted, Event())
            mark_verify.check(doc, other.pages, wanted, Event())


def _damage(doc, change):
    page = doc[0]
    ink = next(page.annots(types=(pdf.PDF_ANNOT_INK,)))
    ref = ink.xref
    normal = int(doc.xref_get_key(ref, "AP/N")[1].split()[0])
    if change == "regroup":
        # All fourteen coordinates remain in order. Only the pen lift moves.
        doc.xref_set_key(
            ref, "InkList", "[[44 440 94 440][94 413 48 398 84.5 390.5 111 380 140 372]]"
        )
    elif change == "paint only":
        before = doc.xref_stream(normal)
        after = before.replace(b"48 398 m", b"48 398 l")
        assert before != after
        doc.update_stream(normal, after)
    elif change == "hidden width":
        doc.xref_set_key(ref, "BS", "<</W 0 /S /S>>")
    elif change == "appearance width":
        before = doc.xref_stream(normal)
        assert before.startswith(b"2 w")
        doc.update_stream(normal, b"4 w" + before[3:])
    else:
        value = {
            "InkList": "[[44 440 94 440 93 413][48 398 84.5 390.5 111 380 140 372]]",
            "BS": "<</W 2 /S /D /D [1 4]>>",
            "C": "[1 0 0]",
            "Contents": "(Other)",
            "NM": "(not-owned)",
            "RD": "[8 8 8 9]",
            "F": "4.75",
            "CA": "0",
            "P": f"{doc.page_xref(1)} 0 R",
            "Rect": "[20 40 60 80]",
            "BBox": "[20 40 60 80]",
            "Matrix": "[1 0 0 1 3 0]",
            "Rotate": "90",
            "UserUnit": "2",
            "CropBox": "[10 10 290 490]",
        }[change]
        if change in ("BBox", "Matrix"):
            ref = normal
        elif change in ("Rotate", "UserUnit", "CropBox"):
            ref = page.xref
        doc.xref_set_key(ref, change, value)


@pytest.mark.parametrize(
    "change",
    [
        "InkList",
        "regroup",
        "paint only",
        "hidden width",
        "appearance width",
        "BS",
        "C",
        "Contents",
        "NM",
        "RD",
        "F",
        "CA",
        "P",
        "Rect",
        "BBox",
        "Matrix",
        "Rotate",
        "UserUnit",
        "CropBox",
    ],
)
def test_both_readers_reject_tampering(change):
    op = _op()
    wanted = {0: {op["identifier"]: op}}
    with pdf.open() as doc:
        doc.new_page(width=300, height=500)
        doc.new_page()
        freehand.apply(doc[0], op, Event())
        pristine = doc.tobytes(garbage=1)
        with pdf.open(stream=pristine) as trial:
            _damage(trial, change)
            changed = trial.tobytes()
        with (
            pdf.open(stream=changed) as native,
            closing(PdfReader(BytesIO(changed), strict=True)) as other,
        ):
            for reader in (native, other.pages):
                with pytest.raises(ValueError, match="mark verification failed"):
                    mark_verify.check(doc, reader, wanted, Event())
            # A comparison of two equally broken AP streams is insufficient.
            if change in ("regroup", "paint only", "appearance width", "hidden width"):
                with pytest.raises(ValueError, match="mark verification failed"):
                    mark_verify.check(native, other.pages, wanted, Event())


@pytest.mark.parametrize("large", [False, True])
def test_coherent_position_shift_blocked_then_retry(tmp_path, monkeypatch, large):
    if large:
        if not storage._protected_staging(tmp_path):
            pytest.skip("Forced large-file reader requires protected staging")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    source, out = tmp_path / "Page.pdf", tmp_path / "Marked.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=500)
        page.insert_text((36, 180), "Check this line")
        doc.save(source)
    original = source.read_bytes()
    write = snapshot.write

    with closing(engine.Session(source)) as session:
        word = session.render(0, 1)[0]["words"][0]
        session.edit("markup", 0, Event(), None, mark="underline", rects=[word[:4]], comment="Keep")
        session.edit(
            "freehand",
            0,
            Event(),
            None,
            strokes=STROKES,
            colour="#1859C4",
            width=2,
            comment=COMMENT,
        )
        op = session.past[-1]
        (checkpoint,) = tmp_path.rglob("*.dpapi")
        before = checkpoint.read_bytes()

        def fault(document, target, cancel):
            write(document, target, cancel)
            if isinstance(target, Path):
                raw = target.read_bytes()
            else:
                target.seek(0)
                raw = target.read()
            with pdf.open(stream=raw) as staged:
                page = staged[0]
                page.delete_annot(next(page.annots(types=(pdf.PDF_ANNOT_INK,))))
                # Coherent replacement, including fresh bounds and drawing.
                shifted = [[[x + 9, y] for x, y in stroke] for stroke in STROKES]
                freehand.apply(page, dict(op, strokes=shifted), cancel)
                changed = staged.tobytes(garbage=1)
            if isinstance(target, Path):
                target.write_bytes(changed)
            else:
                target.seek(0)
                target.write(changed)
                target.truncate()

        with monkeypatch.context() as patch:
            patch.setattr(snapshot, "write", fault)
            with pytest.raises(ValueError, match="mark verification failed"):
                session.save(out, Event())
        assert not out.exists() and not list(tmp_path.glob(".pdf-work-*"))
        assert session.state()["dirty"] and checkpoint.read_bytes() == before
        session.save(out, Event())
        session.edit("crop_page", 0, Event(), None, margins=[20, 20, 20, 20])
        session.save(tmp_path / "Cropped.pdf", Event())
    with closing(PdfReader(out, strict=True)) as check:
        underline, drawing = (ref.get_object() for ref in check.pages[0]["/Annots"])
        assert underline["/Subtype"] == "/Underline" and underline["/Contents"] == "Keep"
        assert drawing["/InkList"][0][:2] == [44, 440] and drawing["/Contents"] == COMMENT
    assert source.read_bytes() == original and not checkpoint.exists()
