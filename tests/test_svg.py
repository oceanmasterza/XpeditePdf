from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest

from core import creation, export, svg
from core.engine import Session

GRADIENT = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="80"><defs><linearGradient id="c"><stop offset="0" stop-color="red"/><stop offset="1" stop-color="blue"/></linearGradient><clipPath id="cut"><rect width="65" height="50"/></clipPath></defs><rect width="100" height="80" fill="url(#c)" clip-path="url(#cut)"/></svg>'
START = '<svg xmlns="http://www.w3.org/2000/svg" width="2in" height="72pt">'
TEXT = START + '<text x="10" y="45" font-family="Arial" font-size="18">Vector sample</text></svg>'


def create(tmp_path, text):
    source = tmp_path / "drawing.svg"
    source.write_text(text, encoding="utf8")
    out = tmp_path / "drawing.pdf"
    result = creation.create(out, Event(), lambda *_: None, svg=str(source))
    assert result["count"] == 1 and source.read_text(encoding="utf8") == text
    return out


def write(path, out, **options):
    with closing(Session(path)) as session:
        return export.execute(
            "export",
            session,
            Event(),
            lambda *_: None,
            fmt="svg",
            first=0,
            path=str(out),
            **options,
        )


def test_gradient(tmp_path):
    path = create(tmp_path, GRADIENT)
    with (
        closing(pdfium.PdfDocument(path)) as doc,
        closing(doc[0]) as page,
        closing(page.render(scale=4)) as bitmap,
    ):
        assert page.get_size() == (75, 60)
        image = bitmap.to_pil().convert("RGB")
        assert image.getpixel((20, 20))[0] > 220
        assert image.getpixel((180, 20))[2] > 130
        assert image.getpixel((205, 20)) == (255, 255, 255)
        assert image.getpixel((20, 160)) == (255, 255, 255)
    with pdf.open(path) as doc:
        assert not doc[0].get_images()
    write(path, tmp_path / "out.svg", last=1)


def test_font(tmp_path):
    path = create(tmp_path, TEXT)
    with (
        closing(pdfium.PdfDocument(path)) as doc,
        closing(doc[0]) as page,
        closing(page.get_textpage()) as text,
    ):
        assert page.get_size() == pytest.approx((144, 72))
        assert text.get_text_range() == "Vector sample"
    out = tmp_path / "text.svg"
    write(path, out, last=1)
    result = out.read_text(encoding="utf8")
    assert "data-text" not in result and "<path" in result and "<image" not in result


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_rotate(tmp_path, angle):
    path = tmp_path / "rotated.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        page.draw_rect((20, 30, 60, 80), fill=(1, 0, 0), color=None)
        page.insert_text((70, 80), "Some text")
        page.set_cropbox((10, 10, 230, 130))
        page.set_rotation(angle)
        doc.save(path)
    out = tmp_path / "out.svg"
    write(path, out, last=1)
    after = create(tmp_path, out.read_text(encoding="utf8"))
    with pdf.open(after) as doc, pdf.open(path) as src:
        assert doc[0].rect == src[0].rect and not doc[0].get_images()
        a, b = [p.get_pixmap() for p in (doc[0], src[0])]
        assert (
            sum(abs(x - y) for x, y in zip(a.samples, b.samples, strict=True)) / len(a.samples) < 2
        )


@pytest.mark.parametrize(
    "body",
    [
        "<script/>",
        '<rect onclick="a"/>',
        '<image href="file.svg"/>',
        '<image href="https://example.invalid/abc.png"/>',
        '<use href="#missing"/>',
        "<style/>",
        "<foreignObject/>",
        '<path style="background:red"/>',
        '<use id="a" href="#a"/>',
        '<path fill="url(file.svg#a)"/>',
        '<rect xml:base="folder"/>',
        "<?other x?>",
        '<image href="data:image/svg+xml;base64,AQ=="/>',
        "<bad",
        "<g>" * 60 + "</g>" * 60,
    ],
)
def test_refuse(tmp_path, body, monkeypatch):
    monkeypatch.setattr(svg, "_convert", lambda *_: pytest.fail("sent unsupported SVG to renderer"))
    with pytest.raises(ValueError):
        create(tmp_path, START + body + "</svg>")
    assert not (tmp_path / "drawing.pdf").exists()


def test_changed(tmp_path):
    path = tmp_path / "drawing.svg"
    path.write_text(GRADIENT)
    output = tmp_path / "drawing.pdf"
    cancel = Event()

    def stop(n, total):
        if n == total:
            cancel.set()

    with pytest.raises(InterruptedError):
        creation.create(output, cancel, stop, svg=str(path))
    assert not output.exists()
    output.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        creation.create(output, Event(), lambda *_: None, svg=str(path))
    assert output.read_bytes() == b"keep"


def test_embedded_png_and_inline_style(tmp_path):
    import base64
    import io

    from PIL import Image

    stream = io.BytesIO()
    Image.new("RGB", (10, 10), "red").save(stream, format="PNG")
    payload = base64.b64encode(stream.getvalue()).decode("ascii")
    source = (
        START
        + f'<image width="50" height="50" href="data:image/png;base64,{payload}"/><rect x="90" y="0" width="30" height="30" style="fill:blue;stroke:none"/></svg>'
    )
    path = create(tmp_path, source)
    with pdf.open(path) as doc:
        image = doc[0].get_pixmap()
        assert image.pixel(6, 6) == (255, 0, 0) and image.pixel(80, 12) == pytest.approx(
            (0, 0, 255), abs=1
        )
    write(path, tmp_path / "export.svg", last=1)


def test_export_refuses_missing_detail(tmp_path, monkeypatch):
    path = tmp_path / "tiny.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=400)
        page.draw_rect((105, 105, 120, 120), fill=(0, 0, 0))
        doc.save(path)
    out = tmp_path / "bad.svg"
    monkeypatch.setattr(
        pdf.Page,
        "get_svg_image",
        lambda *_a, **_kw: (
            '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400"></svg>'
        ),
    )
    with pytest.raises(ValueError, match="appearance"):
        write(path, out, last=1)
    assert not out.exists()


@pytest.mark.parametrize(
    "second",
    ['<text x="550" y="40">Balance 456</text>', '<text x="15" y="65">Value \U0010fff0</text>'],
)
def test_partial_text_loss_refused(tmp_path, second):
    source = START + '<text x="5" y="30">Revenue 123</text>' + second + "</svg>"
    with pytest.raises(ValueError, match="text|glyph"):
        create(tmp_path, source)
    assert not (tmp_path / "drawing.pdf").exists()
