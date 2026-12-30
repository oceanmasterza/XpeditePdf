"""Offline bilingual HTML checks through the document command and real PDF renderer."""

from base64 import b64decode
from contextlib import closing, contextmanager
from html.parser import HTMLParser
from io import BytesIO
from random import Random
from threading import Event
from types import SimpleNamespace

import pymupdf as pdf
import pytest
from PIL import Image, ImageDraw

from core.engine import Session
from core.export import execute
from core.translation import report
from core.translation.client import Translation

BRIDGE = 'Bridge 17 & <img src="outside.png">'
RAIL = "Rail 42"
WARNING = "Check <em>units</em> & figures"
TARGET = {BRIDGE: "Puente 17 & <script>hola</script>", RAIL: "Vía 42", "": ""}


@pytest.fixture
def study(tmp_path):
    path = tmp_path / "Study.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((30, 50), "Omit first page")
        page = doc.new_page(width=320, height=220)
        page.insert_text((20, 40), BRIDGE, fontsize=13)
        page.draw_line((55, 115), (255, 115), color=(0, 0, 0), width=4)
        page.draw_rect((30, 90, 80, 140), fill=(0, 1, 0))
        page.draw_rect((230, 90, 280, 140), fill=(1, 0, 0))

        page = doc.new_page(width=350, height=240)
        page.insert_text((50, 60), RAIL)
        page.draw_rect((45, 90, 75, 130), fill=(0, 0, 1))
        page.draw_rect((0, 0, 20, 20), fill=(1, 0, 1))
        page.set_cropbox(pdf.Rect(24, 30, 324, 200))
        page.set_rotation(90)

        # A deterministic noisy background exercises multiple streamed base64 chunks.
        scan = Image.frombytes("RGB", (400, 200), Random(61).randbytes(400 * 200 * 3))
        ink = ImageDraw.Draw(scan)
        ink.rectangle((15, 10, 190, 60), fill="white")
        ink.text((30, 25), "Scan ticket 61", fill="black")
        ink.rectangle((40, 110, 360, 160), fill=(0, 125, 130))
        stream = BytesIO()
        scan.save(stream, "PNG")
        page = doc.new_page(width=200, height=100)
        page.insert_image(page.rect, stream=stream.getvalue())
        doc.new_page().insert_text((30, 50), "Omit last page")
        doc.save(path)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        yield session
    assert path.read_bytes() == original


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    events = []

    def translate(text, *, cancel):
        events.append(text.strip())
        return Translation(TARGET[text.strip()], (WARNING,))

    @contextmanager
    def worker(pair):
        assert pair == "en-es"
        events.append("started")
        try:
            yield SimpleNamespace(translate=translate)
        finally:
            events.append("closed")

    monkeypatch.setattr(report, "TranslationSession", worker)
    return events


class Review(HTMLParser):
    def __init__(self, path, *, illustrated=True):
        super().__init__()
        self.figures = 0
        self.in_figure = False
        self.sections = []
        self.section = None
        self.policy = []
        self.feed(path.read_text(encoding="utf8"))
        self.close()
        expected = {
            "default-src 'none'",
            "style-src 'unsafe-inline'",
            "base-uri 'none'",
            "form-action 'none'",
        }
        if illustrated:
            expected.add("img-src data:")
        assert len(self.policy) == 1 and set(self.policy[0]) == expected
        assert self.figures == (len(self.sections) if illustrated else 0)
        assert all(len(s.images) == int(illustrated) for s in self.sections)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        assert tag not in {"script", "em", "iframe", "object", "link", "embed"}
        assert "href" not in attrs and "srcset" not in attrs
        if tag == "meta" and attrs.get("http-equiv", "").lower() == "content-security-policy":
            self.policy.append([s.strip() for s in attrs["content"].split(";") if s.strip()])
        if tag == "section":
            self.section = SimpleNamespace(images=[], text=[], languages=[])
            self.sections.append(self.section)
        if tag == "p" and self.section:
            self.section.languages.append(attrs["lang"])
        if tag == "figure":
            assert self.section
            self.figures += 1
            self.in_figure = True
        if tag == "img":
            assert self.in_figure
            self.section.images.append(attrs)
        else:
            assert "src" not in attrs

    def handle_endtag(self, tag):
        if tag == "figure":
            self.in_figure = False
        if tag == "section":
            assert not self.in_figure
            self.section = None

    def handle_data(self, data):
        if self.section and data.strip():
            self.section.text.append(data.strip())


def read_png(section, number, size):
    (attrs,) = section.images
    assert f"page {number}" in attrs["alt"].lower()
    assert (attrs["width"], attrs["height"]) == tuple(map(str, size))
    prefix, encoded = attrs["src"].split(",", 1)
    assert prefix == "data:image/png;base64"
    with Image.open(BytesIO(b64decode(encoded, validate=True))) as image:
        assert image.format == "PNG" and image.n_frames == 1 and image.size == size
        assert image.mode == "RGB"
        return image.convert("RGB")


def export(session, path, cancel=None, progress=lambda *_: None, first=1, last=4, **options):
    return execute(
        "bilingual",
        session,
        cancel or Event(),
        progress,
        pair="en-es",
        first=first,
        last=last,
        path=path,
        **options,
    )


def test_range_matches_visible_pages_and_keeps_text_pairs(study, offline, tmp_path):
    rect = study.render(1, 1)[0]["words"][0][:4]
    study.edit(
        "markup",
        1,
        Event(),
        lambda *_: None,
        rects=[rect],
        mark="highlight",
        comment="Private annotation content",
    )
    state = study.state()
    out = tmp_path / "Range.html"
    signals = []
    assert export(study, out, progress=lambda *v: signals.append(v), illustrated=True)["pages"] == 3
    assert signals == [(1, 3), (2, 3), (3, 3)]
    assert study.state() == state
    assert offline == ["started", BRIDGE, RAIL, "", "closed"]
    sections = Review(out).sections
    assert len(sections) == 3
    for section, line in zip(sections[:2], (BRIDGE, RAIL), strict=True):
        assert section.languages == ["en", "es"]
        assert {WARNING, line, TARGET[line]} <= set(section.text)
        assert section.text.index(line) < section.text.index(TARGET[line])
    assert any("OCR" in line for line in sections[2].text)
    assert len(sections[2].images[0]["src"]) > 128 * 1024
    html = out.read_text(encoding="utf8")
    assert "Omit " not in html and "Private annotation content" not in html

    # Fixed landmarks independently check crop, clockwise rotation and scan order.
    expected = [
        ((640, 440), {(110, 230): (0, 255, 0), (510, 230): (255, 0, 0)}),
        ((340, 600), {(180, 72): (0, 0, 255)}),
        ((400, 200), {(200, 130): (0, 125, 130)}),
    ]
    for index, (section, (size, landmarks)) in enumerate(zip(sections, expected, strict=True), 1):
        assert f"Page {index + 1}" in section.text
        image = read_png(section, index + 1, size)
        assert all(image.getpixel(xy) == rgb for xy, rgb in landmarks.items())
        assert image.tobytes() == study.render(index, 2)[1]
        if index == 1:
            clean = study.doc[1].get_pixmap(matrix=pdf.Matrix(2, 2), annots=False)
            assert image.tobytes() != clean.samples


@pytest.mark.parametrize("options", [{}, {"illustrated": False}])
def test_text_only_does_not_render_or_allow_images(study, tmp_path, monkeypatch, options):
    def unexpected(*args, **kwargs):
        pytest.fail("Text-only export rendered a page")

    monkeypatch.setattr(pdf.Page, "get_pixmap", unexpected)
    out = tmp_path / "Text.html"
    export(study, out, **options)
    first, second, scan = Review(out, illustrated=False).sections
    assert BRIDGE in first.text and TARGET[RAIL] in second.text
    assert any("OCR" in line for line in scan.text)


@pytest.mark.parametrize("points,size", [((3400, 850), (2400, 600)), ((2000, 2000), (1733, 1733))])
def test_resolution_limits_apply_before_pixel_rounding(points, size, tmp_path):
    path = tmp_path / "Wide.pdf"
    with pdf.open() as doc:
        doc.new_page(width=points[0], height=points[1]).insert_text((50, 50), RAIL)
        doc.save(path)
    out = tmp_path / "Wide.html"
    with closing(Session(path)) as session:
        export(session, out, first=0, last=1, illustrated=True)
    (section,) = Review(out).sections
    read_png(section, 1, size)


@pytest.mark.parametrize("fault", ["cancel", "raster"])
def test_failure_on_second_image_leaves_no_report_or_staging(
    study, tmp_path, offline, monkeypatch, fault
):
    out = tmp_path / "Review.html"
    before = set(tmp_path.iterdir())
    cancel = Event()
    render = pdf.Page.get_pixmap
    rendered = []

    def intercept(page, *args, **kwargs):
        rendered.append(page.number)
        if page.number == 2:
            if fault == "raster":
                raise RuntimeError("raster failed")
            cancel.set()
        return render(page, *args, **kwargs)

    monkeypatch.setattr(pdf.Page, "get_pixmap", intercept)
    with pytest.raises(InterruptedError if fault == "cancel" else RuntimeError):
        export(study, out, cancel, illustrated=True)
    assert rendered == [1, 2]
    assert offline[-1] == "closed"
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize("value", [1, 0, "false", None])
def test_illustrations_require_explicit_boolean(study, tmp_path, offline, value):
    out = tmp_path / "Review.html"
    with pytest.raises(ValueError):
        export(study, out, illustrated=value)
    assert not offline and not out.exists()


def test_reject_one_bad_pixel_in_otherwise_valid_png(study, tmp_path, monkeypatch, offline):
    out = tmp_path / "Review.html"
    before = set(tmp_path.iterdir())

    def altered(pixmap, *args, **kwargs):
        size = pixmap.width, pixmap.height
        image = Image.frombytes("RGB", size, pixmap.samples)
        image.putpixel((size[0] - 1, size[1] - 1), (255, 255, 254))
        stream = BytesIO()
        image.save(stream, "PNG")
        return stream.getvalue()

    monkeypatch.setattr(pdf.Pixmap, "tobytes", altered)
    with pytest.raises(ValueError, match="pixel"):
        export(study, out, illustrated=True)
    assert offline == ["started", BRIDGE, "closed"]
    assert set(tmp_path.iterdir()) == before


def test_source_rechecked_after_translator_closes(study, tmp_path, monkeypatch, offline):
    out = tmp_path / "Review.html"
    before = set(tmp_path.iterdir())
    unchanged = study.unchanged

    def stale():
        if offline and offline[-1] == "closed":
            raise RuntimeError("changed after translation")
        unchanged()

    monkeypatch.setattr(study, "unchanged", stale)
    with pytest.raises(RuntimeError, match="changed after translation"):
        export(study, out, illustrated=True)
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize(
    "invalid",
    ["attribute", "bool", "float", "oversize", "mismatch", "signature", "truncated", "chunk"],
)
def test_invalid_preview_callback_cannot_publish_html(tmp_path, invalid):
    width, height = (2401 if invalid == "oversize" else 1), 2
    stream = BytesIO()
    Image.new("RGB", (width, height)).save(stream, "PNG")
    png = stream.getvalue()
    if invalid == "attribute":
        width = '1" title="extra'
    elif invalid == "bool":
        width = True
    elif invalid == "float":
        height = 2.0
    elif invalid == "mismatch":
        width, height = height, width
    elif invalid == "signature":
        png = b"X" + png[1:]
    elif invalid == "truncated":
        png = png[:16]
    elif invalid == "chunk":
        png = png[:12] + b"TEXT" + png[16:]
    out = tmp_path / "Invalid.html"
    pages = [report.TranslatedPage(1, RAIL, TARGET[RAIL], ())]
    with pytest.raises(ValueError):
        report.export_html(out, pages, preview=lambda _: (width, height, png))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("tail", ["missing-crc", "short-crc", "bad-crc", "extra-data"])
def test_preview_requires_exact_iend_trailer(tmp_path, tail):
    # Pillow's PNG.verify() can succeed after the final IEND checksum is removed.
    stream = BytesIO()
    Image.new("RGB", (1, 2)).save(stream, "PNG")
    png = stream.getvalue()
    assert png.endswith(b"\0\0\0\0IEND\xaeB`\x82")
    invalid = {
        "missing-crc": png[:-4],
        "short-crc": png[:-1],
        "bad-crc": png[:-1] + b"\0",
        "extra-data": png + b"trailing bytes",
    }
    out = tmp_path / "Invalid.html"
    pages = [report.TranslatedPage(1, RAIL, TARGET[RAIL], ())]
    with pytest.raises(ValueError):
        report.export_html(out, pages, preview=lambda _: (1, 2, invalid[tail]))
    assert not list(tmp_path.iterdir())
