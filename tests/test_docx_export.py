"""Exercise guarded DOCX export, source identity, layout and explicit refusals."""

from contextlib import closing
from io import BytesIO
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image

from core import word_export
from core.engine import Session
from core.export import execute
from tests.test_docx_reference import W, photo


def picture():
    raw = BytesIO()
    with photo() as im:
        im.save(raw, "PNG")
    return raw.getvalue()


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    yield tmp_path / "Example.pdf", tmp_path / "Révision.DOCX"
    assert not list(tmp_path.glob(".pdf-work-*"))
    assert not list(tmp_path.rglob("*.dpapi"))


def convert(paths, *, first=0, last=None, cancel=None, progress=lambda *_: None):
    path, out = paths
    original = path.read_bytes()
    with closing(Session(path)) as session:
        state = session.state()
        try:
            return execute(
                "export",
                session,
                cancel or Event(),
                progress,
                fmt="docx",
                path=out,
                first=first,
                last=len(session.doc) if last is None else last,
            )
        finally:
            assert session.state() == state
            assert path.read_bytes() == original


def paragraphs(out):
    with ZipFile(out) as z:
        assert z.testzip() is None
        node = ET.fromstring(z.read("word/document.xml"))
        return [
            (
                "".join(n.text or "" for n in p.iter(W + "t")),
                p.find(f"{W}pPr/{W}pageBreakBefore") is not None,
            )
            for p in node.iter(W + "p")
        ]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_editable_with_illustration_and_real_blank_pages(paths, rotation):
    src, out = paths
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page()
        page.insert_text((24, 44), "Invoice & fee <45>", render_mode=1)
        page.insert_image((16, 68, 272, 164), stream=picture())
        page.set_rotation(rotation)
        doc.new_page()
        doc.save(src)
    events = []
    assert convert(paths, progress=lambda n, k: events.append((n, k))) == {"pages": 3}
    assert events and events == sorted(events) and events[-1][0] == events[-1][1]
    assert paragraphs(out) == [("", False), ("Invoice & fee <45>", True), ("", False), ("", True)]
    with (
        ZipFile(out) as z,
        photo() as expected,
        Image.open(BytesIO(z.read("word/media/1.png"))) as actual,
    ):
        assert actual.size == expected.size
        assert actual.convert("RGB").tobytes() == expected.tobytes()


@pytest.mark.parametrize(
    "kind",
    [
        "stroke",
        "cover",
        "group",
        "behind",
        "above",
        "transparent",
        "white",
        "faint",
        "ignored",
        "clip",
        "image",
        "paths",
        "empty",
    ],
)
def test_refuse_ambiguous_pages_without_publication(paths, kind):
    src, out = paths
    with pdf.open() as doc:
        page = doc.new_page()
        if kind in ("behind", "image"):
            page.insert_image((0, 0, 256, 96), stream=picture())
        if kind == "paths":
            page.draw_rect((50, 30, 180, 54))
        if kind not in ("empty", "image", "paths"):
            text = "Visible\nSurvey123\nThird\nFourth" if kind == "group" else "Survey123"
            page.insert_text(
                (24, 34),
                text,
                color=(1, 1, 1) if kind == "white" else (0, 0, 0),
                fill_opacity={"transparent": 0, "faint": 0.01}.get(kind, 1),
                render_mode={"ignored": 3, "clip": 7}.get(kind, 0),
            )
        if kind == "above":
            page.insert_image((0, 0, 256, 96), stream=picture())
        if kind == "cover":
            page.draw_rect((4, 8, 200, 48), fill=(1, 1, 1), color=None)
        if kind == "group":
            page.draw_rect((20, 40, 100, 54), fill=(1, 1, 1), color=None)
        if kind == "stroke":
            page.draw_line((12, 32), (200, 32), color=(1, 1, 1), width=22)
        doc.save(src)
    with pytest.raises(ValueError, match=r"Page 1\.|No editable text"):
        convert(paths)
    assert not out.exists()


@pytest.mark.parametrize("title", ["none", "title", "picture"])
def test_two_distinct_columns_and_content_above(paths, title):
    src, out = paths
    with pdf.open() as doc:
        page = doc.new_page()
        if title == "title":
            page.insert_text(
                (24, 80), "A heading spanning both columns", fontname="hebo", fontsize=23
            )
        if title == "picture":
            page.insert_image((24, 12, 430, 164), stream=picture())
        for col in [1, 0]:
            for row in range(3):
                page.insert_text((32 + col * 215, 210 + row * 22), f"Item {col}.{row}")
        doc.save(src)
    convert(paths)
    assert paragraphs(out)[-6:] == [
        (f"Item {col}.{row}", False) for col in range(2) for row in range(3)
    ]


@pytest.fixture
def ready(paths):
    with pdf.open() as doc:
        for i in range(3):
            page = doc.new_page()
            page.insert_text((40, 55), f"Sheet {i}")
            page.insert_image((30, 140, 286, 236), stream=picture())
        doc.save(paths[0])
    return paths


@pytest.mark.parametrize("first,last", [(0, 0), (0, 4), (-1, 2), (True, 3), (0, 1.0)])
def test_invalid_before_stage(ready, first, last):
    with pytest.raises(ValueError, match="range"):
        convert(ready, first=first, last=last)
    assert not ready[1].exists()


@pytest.mark.parametrize(
    "step",
    ["reading", "pictures", "verify", "final", "source", "raced", "existing", "write", "digest"],
)
def test_aborted_exports(ready, step, monkeypatch):
    src, out = ready
    cancel = Event()
    marker = b"Owner data"
    if step == "existing":
        out.write_bytes(marker)

    def progress(done, total):
        if (
            step == "reading"
            and done == 1
            or step == "pictures"
            and done > total // 2
            or step == "final"
            and done == total
        ):
            cancel.set()
        if step == "raced" and done == 1:
            out.write_bytes(marker)
        if step == "source" and done == 1:
            monkeypatch.setattr("core.engine.identity", lambda _: None)

    previous = word_export._verify

    def verify(stream, count, digest, event):
        if step == "verify":
            event.set()
        if step == "digest":
            digest = b"incorrect"
        return previous(stream, count, digest, event)

    monkeypatch.setattr(word_export, "_verify", verify)
    if step == "write":

        def fail(*args):
            raise OSError("No free space")

        monkeypatch.setattr(word_export, "_preview", fail)
    error = {
        "existing": FileExistsError,
        "raced": FileExistsError,
        "source": RuntimeError,
        "write": OSError,
        "digest": ValueError,
    }.get(step, InterruptedError)
    with pytest.raises(error):
        convert(ready, cancel=cancel, progress=progress)
    if step in ("existing", "raced"):
        assert out.read_bytes() == marker
    else:
        assert not out.exists()


def test_permission_denied(paths):
    with pdf.open() as doc:
        doc.new_page().insert_text((50, 70), "Restricted")
        doc.save(
            paths[0], encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="Test fixture", permissions=0
        )
    with pytest.raises(ValueError, match="Copying is restricted"):
        convert(paths)
    assert not paths[1].exists()


@pytest.mark.parametrize(
    "mode", ["red", "grey", "white-rule", "narrow", "hatch", "disjoint", "same-origin"]
)
def test_unpainted_letters_must_not_become_editable(paths, mode):
    src, out = paths
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=320)
        ink = {"red": (0.7, 0, 0), "grey": (0.5, 0.5, 0.5), "white-rule": (1, 1, 1)}.get(
            mode, (0, 0, 0)
        )
        if mode in ("red", "grey"):
            page.draw_rect(page.rect, color=None, fill=ink)
        if mode == "white-rule":
            page.draw_line((60, 115), (290, 115), color=(0, 0, 0), width=2)
        page.insert_text(
            (94, 125), "ONLYVISIBLELETTERS", color=ink, fontsize=2 if mode == "narrow" else 11
        )
        if mode == "hatch":
            for y in range(113, 128):
                page.draw_line((85, y), (250, y), width=1.85, color=(1, 1, 1))
        if mode == "narrow":
            page.draw_line((85, 124.25), (250, 124.25), width=1.95, color=(1, 1, 1))
        if mode == "disjoint":
            (ref,) = page.get_contents()
            doc.update_stream(
                ref, b"q 10 10 20 20 re 250 250 10 10 re W n\n" + doc.xref_stream(ref) + b"\nQ"
            )
        if mode == "same-origin":
            page.insert_text((94, 125), "SECONDDESCRIPTION")
        doc.save(src)
    if mode not in ("same-origin", "narrow"):
        with (
            closing(pdfium.PdfDocument(src)) as source,
            closing(source[0]) as page,
            closing(page.render(scale=2)) as frame,
        ):
            pixels = frame.to_pil().convert("RGB").crop((188, 234, 422, 250))
            assert all(high - low <= 1 for low, high in pixels.getextrema())
    with pytest.raises(ValueError, match="visible|hidden|cover"):
        convert(paths)
    assert not out.exists()


@pytest.mark.parametrize(
    "kind",
    ["matching-background", "hidden-word", "prior-rule", "invisible-neighbour", "italic-overhang"],
)
def test_partial_underlay_cannot_turn_invisible_characters_into_editable_text(paths, kind):
    """Compare to an independent rendering without the hidden characters."""
    src, out = paths

    def draw(full):
        with pdf.open() as doc:
            page = doc.new_page(width=390, height=180)
            page.insert_text((20, 31), "Approved report")
            x, y, size = 44, 78, 24
            point = (x, y)
            if kind == "italic-overhang":
                amount = "Invoice 7"
                page.insert_text((15, 60), amount, fontname="heit", fontsize=21)
                if full:
                    width = pdf.get_text_length(amount, fontname="heit", fontsize=21)
                    page.insert_text((15 + width, 60), "1", fontsize=21, color=(1, 1, 1))
            elif kind in ("matching-background", "hidden-word"):
                boundary = x + pdf.get_text_length("1234", fontsize=size)
                page.draw_rect((boundary, 47, 250, 87), color=None, fill=(0, 0, 0))
                value = "1234 5678" if kind == "hidden-word" else "12345678"
                page.insert_text(point, value if full else "1234", fontsize=size)
            elif kind == "prior-rule":
                boundary = x + pdf.get_text_length("SEC", fontsize=size)
                page.draw_line((boundary, 35), (boundary, 110), width=0.5)
                if full:
                    page.insert_text(point, "SECRET", fontsize=size, color=(1, 1, 1))
            else:
                if full:
                    page.insert_text(point, "SECRET", fontsize=size, color=(1, 1, 1))
                page.insert_text(
                    (x + pdf.get_text_length("SECRET", fontsize=size), y), ".", fontsize=size
                )
            return doc.tobytes()

    def render(data, scale):
        with (
            closing(pdfium.PdfDocument(data)) as doc,
            closing(doc[0]) as page,
            closing(page.render(scale=scale)) as image,
        ):
            return image.to_pil().tobytes()

    raw, visible = draw(True), draw(False)
    for scale in (2, 4) if kind == "prior-rule" else (1, 2, 4):
        assert render(raw, scale) == render(visible, scale)
    src.write_bytes(raw)
    with pytest.raises(ValueError, match="visible|hidden|cover|contrast"):
        convert(paths)
    assert not out.exists()
