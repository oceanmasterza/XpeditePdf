"""Check TIFF publication from the public export action without desktop controls."""

from contextlib import closing
from io import BytesIO
from random import Random
from threading import Event
from weakref import ref

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader

from core import tiff_export
from core.creation import create
from core.engine import Session
from core.export import execute


@pytest.fixture
def sheets(tmp_path):
    path = tmp_path / "Marked sheets.pdf"
    with pdf.open() as document:
        for n in range(4):
            page = document.new_page(width=200 + 20 * n, height=130 + 5 * n)
            page.draw_rect((0, 0, 8, 8), color=None, fill=(0, 0, 0))
            page.draw_rect((20, 22, 68, 85), color=None, fill=(1, 0, 0))
            page.draw_rect((85, 65, 175, 110), color=None, fill=(0, 0, 1))
            page.draw_rect((72, 18, 102 + 3 * n, 46), color=None, fill=(0, 1, 0))
            if n:
                page.set_cropbox((10, 12, 196 + 12 * n, 125 + n))
            page.set_rotation(90 * n)
        document.save(path)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        yield session
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".pdf-work-*"))


def export(session, output, first=0, last=2, *, cancel=None, progress=lambda *_: None):
    return execute(
        "export",
        session,
        cancel or Event(),
        progress,
        fmt="tiff",
        path=output,
        first=first,
        last=last,
    )


@pytest.mark.parametrize("first,last,suffix", [(0, 4, ".tiff"), (1, 3, ".TIF"), (3, 4, ".tif")])
def test_range_crop_rotation_and_dpi(tmp_path, sheets, first, last, suffix):
    out = tmp_path / ("Changé" + suffix)
    seen = []
    count = last - first
    state = sheets.state()
    assert export(sheets, out, first, last, progress=lambda n, total: seen.append((n, total))) == {
        "pages": count
    }
    assert seen == [(i, count * 2) for i in range(count * 2 + 1)]
    assert state == sheets.state()
    with (
        pdfium.PdfDocument(sheets.path) as reference,
        Image.open(out) as tif,
        pdf.open(out) as independent,
    ):
        assert tif.format == "TIFF" and tif.n_frames == len(independent) == count
        for frame, page_no in enumerate(range(first, last)):
            tif.seek(frame)
            expected = reference[page_no].render(scale=2).to_pil().convert("RGB")
            assert tif.mode == "RGB" and tif.size == expected.size
            assert tif.tag_v2[258] == (8, 8, 8) and tif.tag_v2[262] == 2
            assert tif.tag_v2.get(274, 1) == 1
            assert tif.tag_v2[259] == 8 and tif.tag_v2[296] == 2
            assert tif.info["dpi"] == (144, 144)
            assert tif.tobytes() == expected.tobytes()
            actual = independent[frame].get_pixmap(dpi=144)
            assert (actual.width, actual.height) == expected.size
            assert actual.samples == expected.tobytes()


@pytest.mark.parametrize("first,last", [(0, 4), (1, 2)])
def test_roundtrip_through_public_creator(tmp_path, sheets, first, last):
    image = tmp_path / "sheets.tif"
    export(sheets, image, first, last)
    data = image.read_bytes()
    out = tmp_path / "reimported.pdf"
    result = create(out, Event(), lambda *_: None, images=[str(image)])
    assert result == {"path": str(out), "count": last - first}
    assert image.read_bytes() == data
    with (
        pdfium.PdfDocument(sheets.path) as original,
        pdfium.PdfDocument(out) as rebuilt,
        PdfReader(out, strict=True) as reader,
    ):
        assert len(rebuilt) == len(reader.pages) == last - first
        for i, page in enumerate(rebuilt):
            source = original[first + i]
            assert page.get_size() == pytest.approx(source.get_size())
            expected = source.render(scale=2).to_pil().convert("RGB")
            [embedded] = reader.pages[i]["/Resources"]["/XObject"].values()
            picture = embedded.get_object()
            assert picture["/ColorSpace"] == "/DeviceRGB"
            assert picture.get_data() == expected.tobytes()
            assert page.render(scale=2).to_pil().convert("RGB").tobytes() == expected.tobytes()


def test_incompressible_multistrip_frames(tmp_path):
    source, out = tmp_path / "noise.pdf", tmp_path / "noise.tiff"
    rng = Random(97)
    with pdf.open() as doc:
        for width, height in ((416, 304), (402, 302), (410, 310)):
            data = BytesIO()
            with Image.frombytes("RGB", (width, height), rng.randbytes(width * height * 3)) as img:
                img.save(data, format="PNG")
            page = doc.new_page(width=width / 2, height=height / 2)
            page.insert_image(page.rect, stream=data.getvalue())
        doc.save(source)
    with closing(Session(source)) as session:
        export(session, out, last=3)
        assert out.stat().st_size > 1 << 20
        with Image.open(out) as tif, pdf.open(out) as independent:
            for i in range(3):
                tif.seek(i)
                offsets = tif.tag_v2[273]
                assert len(offsets) > 1 and (i == 0 or min(offsets) > 65535)
                reference = session.doc[i].get_pixmap(dpi=144)
                assert reference.samples == tif.tobytes()
                assert independent[i].get_pixmap(dpi=144).samples == reference.samples


def test_live_annotation_and_uncommitted_rotation(tmp_path, source, session):
    data = source.read_bytes()
    word = session.render(0, 1)[0]["words"][0]
    session.edit("highlight", 0, Event(), lambda *_: None, rects=[word[:4]])
    session.edit("rotate", 0, Event(), lambda *_: None, angle=90)
    state = session.state()
    assert state["dirty"]
    [checkpoint] = tmp_path.rglob("*.dpapi")
    journal = checkpoint.read_bytes()
    out = tmp_path / "highlight.tiff"
    export(session, out, 0, 1)
    expected = session.doc[0].get_pixmap(dpi=144)
    assert expected.samples != session.doc[0].get_pixmap(dpi=144, annots=False).samples
    with Image.open(out) as frame:
        assert frame.size == (1584, 1224)
        assert frame.tobytes() == expected.samples
    assert state == session.state() and checkpoint.read_bytes() == journal
    assert source.read_bytes() == data


def test_fractional_blank_page(tmp_path):
    source, out = tmp_path / "blank.pdf", tmp_path / "blank.tiff"
    with pdf.open() as doc:
        doc.new_page(width=131.1, height=219.4)
        doc.save(source)
    with closing(Session(source)) as session:
        export(session, out, last=1)
    with Image.open(out) as frame:
        assert frame.size == (263, 439)
        assert frame.getextrema() == ((255, 255),) * 3


@pytest.mark.parametrize("step", [-1, 0, 1, 2, 3, 4])
def test_cancel_before_during_and_after_validation(tmp_path, sheets, step):
    out = tmp_path / "cancelled.tif"
    signal = Event()
    if step == -1:
        signal.set()

    def progress(done, total):
        if step == done:
            signal.set()

    before = sheets.state()
    with pytest.raises(InterruptedError):
        export(sheets, out, cancel=signal, progress=progress)
    assert not out.exists() and before == sheets.state()


def test_frames_are_released_before_the_next_frame(tmp_path, sheets, monkeypatch):
    save = Image.Image.save
    previous = []

    def observe(image, *args, **kwargs):
        assert all(item() is None for item in previous)
        previous.append(ref(image))
        return save(image, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", observe)
    export(sheets, tmp_path / "stream.tiff", last=4)
    assert len(previous) == 4 and all(item() is None for item in previous)


@pytest.mark.parametrize("field", ["MAX_FRAMES", "MAX_TOTAL_PIXELS"])
def test_frame_and_total_budgets_precede_rendering(tmp_path, sheets, monkeypatch, field):
    monkeypatch.setattr(tiff_export, field, 1 if field == "MAX_FRAMES" else 105_000)
    monkeypatch.setattr(pdf.Page, "get_pixmap", lambda *_a, **_kw: pytest.fail("Rendered a page"))
    out = tmp_path / "too many.tiff"
    with pytest.raises(ValueError):
        export(sheets, out)
    assert not out.exists()


@pytest.mark.parametrize("width,height", [(6001, 32), (2500, 2500)])
def test_oversize_later_page_rejected_before_rendering(tmp_path, monkeypatch, width, height):
    source, out = tmp_path / "oversize.pdf", tmp_path / "large.tif"
    with pdf.open() as doc:
        doc.new_page()
        doc.new_page(width=width, height=height)
        doc.save(source)
    monkeypatch.setattr(pdf.Page, "get_pixmap", lambda *_a, **_kw: pytest.fail("Rendered a page"))
    with closing(Session(source)) as session, pytest.raises(ValueError, match="Page 2"):
        export(session, out)
    assert not out.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("fault", ["disk", "pixels", "dpi", "limit"])
def test_failed_write_and_silent_encoder_corruption(tmp_path, sheets, monkeypatch, fault):
    out = tmp_path / "broken.tiff"
    save = Image.Image.save
    calls = 0

    def faulty(image, writer, **options):
        nonlocal calls
        calls += 1
        if calls == 2:
            if fault == "disk":
                writer.write(b"partial")
                raise OSError("No space")
            if fault == "pixels":
                image.putpixel((1, 1), (42, 82, 130))
            if fault == "dpi":
                options["dpi"] = (72, 72)
        save(image, writer, **options)

    monkeypatch.setattr(Image.Image, "save", faulty)
    if fault == "limit":
        monkeypatch.setattr(tiff_export, "MAX_BYTES", 32)
    with pytest.raises(OSError if fault == "disk" else ValueError):
        export(sheets, out)
    assert not out.exists()


@pytest.mark.parametrize("first,last", [(-1, 1), (1, 1), (0, 5), (0, 1.5), (True, 2)])
def test_invalid_ranges(tmp_path, sheets, first, last):
    out = tmp_path / "bad.tif"
    with pytest.raises(ValueError):
        export(sheets, out, first, last)
    assert not out.exists()


def test_final_publication_race_does_not_replace_another_file(tmp_path, sheets):
    out = tmp_path / "racing.tif"

    def compete(done, total):
        if done == total:
            out.write_bytes(b"An independent writer")

    with pytest.raises(FileExistsError):
        export(sheets, out, progress=compete)
    assert out.read_bytes() == b"An independent writer"


@pytest.mark.parametrize("native", [False, True], ids=["fallback", "protected"])
def test_stage_mutation_during_verification(tmp_path, sheets, monkeypatch, native):
    from core import storage

    if native and not storage._protected_staging(tmp_path):
        pytest.skip("Requires fixed NTFS")
    if not native:
        monkeypatch.setattr(storage, "_protected_staging", lambda _: False)
    out = tmp_path / "changed.tiff"

    def interfere(done, total):
        if done == total:
            [staged] = tmp_path.glob(".pdf-work-*/*.tiff")
            with staged.open("ab") as writer:
                writer.write(b"changed")

    expected = (
        pytest.raises(PermissionError)
        if native
        else pytest.raises(ValueError, match="changed during verification")
    )
    with expected:
        export(sheets, out, progress=interfere)
    assert not out.exists()
