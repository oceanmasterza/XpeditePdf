"""Compare PDF character spacing edits to independently positioned ReportLab text."""

import ctypes
from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_api
import pytest
from PIL import ImageChops
from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session
from tests.test_text_fidelity import FACES, pixels

TOKEN = "October"
SIZE = 18
CASES = [
    (0.75, None, "August", 0),
    (-0.5, None, "September", 90),
    (0.75, -0.25, "August", 180),
    (-0.5, 0.5, "September", 270),
]


def notice(face, spacing, angle, value=None, requested=None, pairs=()):
    """Single source run, or a reference with three absolute text origins."""
    data = BytesIO()
    page = Canvas(data, pagesize=(168, 420) if angle % 180 else (420, 168), invariant=True)
    page.setPageRotation(angle)
    page.setFillColorRGB(0.9375, 0.96875, 0.96875)
    page.rect(16, 20, 388, 118, stroke=0, fill=1)
    page.setFillColorRGB(0.125, 0.375, 0.625)

    def line(x, text, tracking, size=SIZE):
        obj = page.beginText(x, 90)
        obj.setFont(face, size)
        obj.setCharSpace(tracking)
        obj.textOut(text)
        page.drawText(obj)

    def advance(text):
        # The last character also advances the cursor before the next run.
        return stringWidth(text, face, SIZE) + spacing * len(text)

    prefix, suffix = "Permit ", " filed"
    size = SIZE
    if value is None:
        line(38, prefix + TOKEN + suffix, spacing)
    else:
        target = 38 + advance(prefix)
        tracking = spacing if requested is None else requested
        available = advance(TOKEN) - tracking * len(value) - sum(v for _, v in pairs)
        size *= min(1, available / stringWidth(value, face, SIZE))
        line(38, prefix, spacing)
        last = 0
        x = target
        for i, delta in pairs:
            segment = value[last:i]
            line(x, segment, tracking, size)
            x += stringWidth(segment, face, size) + len(segment) * tracking + delta
            last = i
        line(x, value[last:], tracking, size)
        line(target + advance(TOKEN), suffix, spacing)

    # A separate text object inherits both font and Tc. A leaked setting
    # changes this second line even if the first line still looks plausible.
    following = page.beginText(38, 50)
    following.textOut("Annex approved")
    page.drawText(following)
    page.showPage()
    page.save()
    return data.getvalue(), size


def geometry(raw):
    # The order of PDFium extraction on rotated pages can depend on text
    # object grouping. Compare in PDF baseline order and check stream order
    # separately through pypdf.
    result = []
    with pdfium.PdfDocument(raw) as document:
        page = document[0]
        text = page.get_textpage()
        words = text.get_text_range().split()
        x, y = ctypes.c_double(), ctypes.c_double()
        for index in range(text.count_chars()):
            char = chr(pdfium_api.FPDFText_GetUnicode(text, index))
            if char.isspace():
                continue
            assert pdfium_api.FPDFText_GetCharOrigin(text, index, ctypes.byref(x), ctypes.byref(y))
            result.append((char, x.value, y.value))
    return words, sorted(result, key=lambda item: (-item[2], item[1]))


def styles(page):
    """Read effective font, size and tracking of our simple ASCII text operands."""
    fonts = page["/Resources"]["/Font"]
    face, size, spacing = None, None, 0
    for args, operator in page.get_contents().operations:
        if operator == b"Tc":
            spacing = float(args[0])
        elif operator == b"Tf":
            face, size = fonts[args[0]]["/BaseFont"], float(args[1])
        elif operator in (b"Tj", b"TJ"):
            for part in args[0] if operator == b"TJ" else args:
                if isinstance(part, str):
                    for char in part:
                        yield char, face, size, spacing


def verify(expected, saved, *, copy_reference=None, original_region=None):
    reference = PdfReader(BytesIO(expected), strict=True).pages[0]
    result = PdfReader(BytesIO(saved), strict=True).pages[0]
    assert result.rotation == reference.rotation
    assert result.extract_text().split() == reference.extract_text().split()
    for a, b in zip(styles(reference), styles(result), strict=True):
        assert a[:2] == b[:2]
        # ReportLab serialises fractional sizes to fewer decimal places.
        assert b[2:] == pytest.approx(a[2:], abs=0.00001)
    words, origins = geometry(expected)
    actual_words, actual_origins = geometry(saved)
    # Independently placed fragments split words under rotation in PDFium.
    # Compare copy order to intact words, positions and pixels to fragments.
    if copy_reference is not None:
        words, _ = geometry(copy_reference)
    assert actual_words == words
    for a, b in zip(origins, actual_origins, strict=True):
        assert a[0] == b[0]
        assert b[1:] == pytest.approx(a[1:], abs=0.001)
    a, b = pixels(expected, 0), pixels(saved, 0)
    assert a.size == b.size
    if original_region:
        # Use the actual original outside the edited word. Repositioning the
        # suffix as a separate text object can change its raster rounding.
        origin, region = original_region
        untouched = pixels(origin, 0)
        untouched.paste(a.crop(region), region)
        a = untouched
    assert ImageChops.difference(a, b).getbbox() is None


def target(session):
    words = session.render(0, 4 / 3)[0]["words"]
    return [words[1][:4]]


@pytest.mark.parametrize("spacing,requested,value,angle", CASES)
@pytest.mark.parametrize("face", FACES)
def test_tracked_middle_word_matches_reference(tmp_path, face, spacing, requested, value, angle):
    source, copy = tmp_path / "permit.pdf", tmp_path / "revised.pdf"
    original, _ = notice(face, spacing, angle)
    expected, size = notice(face, spacing, angle, value, requested)
    source.write_bytes(original)
    signal = Event()
    with closing(Session(source)) as session:
        rects = target(session)
        info = session.text_info(0, rects, signal)
        assert (info["text"], info["font"], info["size"]) == (TOKEN, face, SIZE)
        assert info["spacing"] == pytest.approx(spacing)
        meta, raster = session.text_preview(0, rects, value, signal, spacing=requested)
        assert raster.width and raster.height and meta["font"] == face
        assert meta["size"] == pytest.approx(size, abs=0.0001)
        assert meta["spacing"] == pytest.approx(spacing if requested is None else requested)
        assert not session.state()["dirty"] and not session.journal.scan()
        options = {} if requested is None else {"spacing": requested}
        state = session.edit(
            "replace", 0, signal, lambda *_: None, rects=rects, value=value, **options
        )
        assert [w[4] for w in state["selection"]] == [value]
        assert not session.save(copy, signal)["dirty"]
    verify(expected, copy.read_bytes())
    assert source.read_bytes() == original


@pytest.mark.parametrize("spacing,requested", [(0.75, 0), (-0.5, 0.5)])
def test_change_spacing_only_and_recover(tmp_path, spacing, requested):
    source, copy = tmp_path / "input.pdf", tmp_path / "output.pdf"
    original, _ = notice("Helvetica", spacing, 0)
    expected, size = notice("Helvetica", spacing, 0, TOKEN, requested)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        rects = target(session)
        meta, _ = session.text_preview(0, rects, TOKEN, Event(), spacing=requested)
        assert meta["size"] == pytest.approx(size, abs=0.0001)
        session.edit(
            "replace", 0, Event(), lambda *_: None, rects=rects, value=TOKEN, spacing=requested
        )
        assert session.text_info(0, target(session), Event())["spacing"] == pytest.approx(requested)
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        assert session.recover(entry["id"], Event())["dirty"]
        for action, tracking in (("undo", spacing), ("redo", requested)):
            session.edit(action, 0, Event(), lambda *_: None)
            assert session.text_info(0, target(session), Event())["spacing"] == pytest.approx(
                tracking
            )
        assert not session.save(copy, Event())["dirty"]
    verify(expected, copy.read_bytes())
    assert source.read_bytes() == original


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("face", ["Courier", "Helvetica", "Times-Roman"])
@pytest.mark.parametrize(
    "value,spacing,pairs",
    [
        (TOKEN, 0, [[1, -0.5]]),
        (TOKEN, 0, [[3, 0.375]]),
        (TOKEN, 0, [[2, -0.5], [4, 0.5]]),
        ("August", 0.25, [[1, 0.25], [3, -0.5]]),
        ("September", -0.25, [[2, -0.25], [7, 0.25]]),
    ],
)
def test_kerning_against_absolute_origins(tmp_path, face, angle, value, spacing, pairs):
    source, saved = tmp_path / "source.pdf", tmp_path / "edited.pdf"
    original, _ = notice(face, 0, angle)
    expected, size = notice(face, 0, angle, value, spacing, pairs)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        options = dict(rects=target(session), value=value, spacing=spacing, kerning=pairs)
        preview, _ = session.text_preview(0, cancel=Event(), **options)
        assert preview["kerning"] == pairs and preview["size"] == pytest.approx(size)
        assert not session.state()["dirty"] and not session.journal.scan()
        state = session.edit("replace", 0, Event(), lambda *_: None, **options)
        assert [w[4] for w in state["selection"]] == [value]
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], Event())
        for action in ("undo", "redo"):
            session.edit(action, 0, Event(), lambda *_: None)
        session.save(saved, Event())
    assert source.read_bytes() == original
    intact = (
        original if value == TOKEN and size == SIZE else notice(face, 0, angle, value, spacing)[0]
    )
    with pdf.open(stream=original, filetype="pdf") as document:
        page = document[0]
        token = page.search_for(TOKEN)[0] * page.rotation_matrix
        region = tuple(((token + (-1.5, -1.5, 1.5, 1.5)) * pdf.Matrix(2, 2)).irect)
    verify(expected, saved.read_bytes(), copy_reference=intact, original_region=(original, region))


@pytest.mark.parametrize("face", ["Helvetica", "Courier", "Times-Roman"])
@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_reopen_kerning_and_restore_word(tmp_path, face, angle):
    source = tmp_path / "source.pdf"
    original, _ = notice(face, 0, angle)
    source.write_bytes(original)
    previous = []
    for index, pairs in enumerate(([[1, -0.5], [4, 0.5]], [[2, 0.25], [3, -0.25]], [])):
        with closing(Session(source)) as session:
            boxes = target(session)
            info = session.text_info(0, boxes, Event())
            assert info.get("kerning", []) == previous
            options = dict(rects=boxes, value=TOKEN)
            if pairs:
                options["kerning"] = pairs
            session.edit("replace", 0, Event(), lambda *_: None, **options)
            source = tmp_path / f"edit-{index}.pdf"
            session.save(source, Event())
        previous = pairs
    verify(original, source.read_bytes())


@pytest.mark.parametrize(
    "pairs",
    [
        [],
        [[1, False]],
        [[1, float("nan")]],
        [[1, 1.1]],
        [[1, 0]],
        [[True, 0.25]],
        [[0, -0.25]],
        [[7, -0.25]],
        [[1, 0.25], [1, -0.25]],
        [[3, -0.25], [1, 0.25]],
        [[2]],
        "invalid",
    ],
)
def test_bad_pairs_do_not_edit(tmp_path, pairs):
    source = tmp_path / "source.pdf"
    original, _ = notice("Helvetica", 0, 0)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        options = dict(rects=target(session), value=TOKEN, kerning=pairs)
        with pytest.raises(ValueError):
            session.text_preview(0, cancel=Event(), **options)
        with pytest.raises(ValueError):
            session.edit("replace", 0, Event(), lambda *_: None, **options)
        assert not session.state()["dirty"] and not session.journal.scan()
    assert source.read_bytes() == original


def test_read_existing_pair_array_and_preserve_outside_spacing(tmp_path):
    source = tmp_path / "array.pdf"
    c = Canvas(str(source), pagesize=(420, 168), invariant=True)
    c.setFont("Helvetica", 18)
    c.addLiteral("BT 1 0 0 1 38 90 Tm [(Permit )-50(Oct)25(ob)-25(er)50( filed)] TJ ET")
    c.showPage()
    c.save()
    original = source.read_bytes()
    with closing(Session(source)) as session:
        boxes = target(session)
        info = session.text_info(0, boxes, Event())
        assert info["kerning"] == [[3, -0.45], [5, 0.45]]
        session.edit("replace", 0, Event(), lambda *_: None, rects=boxes, value=TOKEN)
        saved = tmp_path / "clear.pdf"
        session.save(saved, Event())
    words, before = geometry(original)
    updated, after = geometry(saved.read_bytes())
    assert updated == words == ["Permit", TOKEN, "filed"]
    for i, (a, b) in enumerate(zip(before, after, strict=True)):
        assert a[0] == b[0]
        assert b[1] - a[1] == pytest.approx(0.45 if 9 <= i < 11 else 0, abs=0.001)
        assert b[2] == a[2]
    assert source.read_bytes() == original
