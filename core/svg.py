"""Bounded static SVG exchange. Only canonical, self-contained XML reaches the renderer."""

import base64
import io
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from unicodedata import normalize

import pymupdf as pdf
from PIL import Image, ImageChops, ImageStat

from .engine import guard
from .storage import publish_export
from .workspace_store import read_local

_LIMIT = 8 * 1024 * 1024
_SVG = "{http://www.w3.org/2000/svg}"
_LINK = "{http://www.w3.org/1999/xlink}href"
_TAGS = set(
    "svg defs g title desc path rect circle ellipse line polyline polygon linearGradient radialGradient stop clipPath text tspan use image".split()
)
_ATTRS = set(
    """id version width height viewBox preserveAspectRatio x y x1 y1 x2 y2 cx cy r rx ry fx fy dx dy
d points transform fill stroke stroke-width stroke-linejoin stroke-linecap stroke-miterlimit stroke-dasharray stroke-dashoffset
opacity fill-opacity fill-rule stroke-opacity clip-rule clip-path clipPathUnits gradientUnits gradientTransform
spreadMethod offset stop-color stop-opacity font-family font-size font-weight font-style text-anchor display visibility color""".split()
)
_INVALID = "Use a static SVG with supported shapes, inline presentation attributes and no external resources."
_FAILED = "The SVG conversion did not pass the appearance check."


def _image(value):
    prefix, _, payload = value.partition(",")
    fmt = {"data:image/png;base64": "PNG", "data:image/jpeg;base64": "JPEG"}.get(prefix)
    if not fmt:
        raise ValueError(_INVALID)
    raw = base64.b64decode("".join(payload.split()), validate=True)
    with Image.open(io.BytesIO(raw), formats=[fmt]) as image:
        if image.width * image.height > 12000000 or getattr(image, "n_frames", 1) != 1:
            raise ValueError(_INVALID)
        image.verify()
        return image.width * image.height


def _parse(raw, cancel):
    if len(raw) > _LIMIT:
        raise ValueError("Choose an SVG smaller than 8 MiB.")
    text = raw.decode("utf-8-sig")
    if "<!" in text or "\0" in text or "<?" in re.sub(r"^\s*<\?xml\s[^?]*\?>", "", text):
        raise ValueError(_INVALID)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(_INVALID) from exc
    if root.tag != _SVG + "svg":
        raise ValueError(_INVALID)
    nodes = [(root, 1)]
    total = pixels = 0
    fonts = False
    refs = []
    ids = {}
    while nodes:
        node, level = nodes.pop()
        total += 1
        guard(cancel)
        tag = node.tag.removeprefix(_SVG)
        if (
            level > 48
            or total > 50000
            or tag not in _TAGS
            or node.tag != _SVG + tag
            or (tag == "svg" and level > 1)
        ):
            raise ValueError(_INVALID)
        nodes.extend((child, level + 1) for child in node)
        fonts |= tag == "text"
        node.tag = tag
        if tag in ("image", "use"):
            href = node.attrib.pop(_LINK, None)
            if href is None:
                href = node.attrib.pop("href", "")
            if tag == "image":
                pixels += _image(href)
                if pixels > 24000000:
                    raise ValueError(_INVALID)
            else:
                if not re.fullmatch(r"#[\w.-]+", href):
                    raise ValueError(_INVALID)
                refs.append(
                    (href[1:], ("path", "rect", "ellipse", "circle", "line", "polygon", "polyline"))
                )
        if "style" in node.attrib:
            for declaration in node.attrib.pop("style").split(";"):
                if not declaration.strip():
                    continue
                prop, sep, value = declaration.partition(":")
                key = prop.strip()
                if not sep or key not in {
                    "fill",
                    "fill-opacity",
                    "stroke",
                    "stroke-width",
                    "stroke-opacity",
                    "font-size",
                    "font-family",
                    "font-style",
                    "font-weight",
                    "opacity",
                    "stop-color",
                    "stop-opacity",
                    "fill-rule",
                    "stroke-linecap",
                    "stroke-linejoin",
                    "text-anchor",
                    "clip-path",
                }:
                    raise ValueError(_INVALID)
                node.set(key, value.strip())
        for key, value in list(node.attrib.items()):
            if key == "data-text":
                del node.attrib[key]
                continue
            if key not in _ATTRS or "\\" in value or "/*" in value or "@" in value:
                raise ValueError(_INVALID)
            if key == "id":
                if value in ids or not re.fullmatch(r"[\w.-]+", value):
                    raise ValueError(_INVALID)
                ids[value] = tag
            if "(" in value and key not in ("transform", "gradientTransform"):
                if key in ("fill", "stroke", "stop-color", "color") and re.fullmatch(
                    r"rgba?\([0-9.,% ]+\)", value
                ):
                    continue
                link = re.fullmatch(r"url\(#([\w.-]+)\)", value)
                if not link or key not in ("fill", "stroke", "clip-path"):
                    raise ValueError(_INVALID)
                refs.append(
                    (
                        link[1],
                        ("clipPath",)
                        if key == "clip-path"
                        else ("linearGradient", "radialGradient"),
                    )
                )
        if tag in ("image", "use"):
            node.set("xlink:href", href)
    if any(ids.get(key) not in kinds for key, kinds in refs):
        raise ValueError(_INVALID)
    root.set("xmlns", _SVG[1:-1])
    root.set("xmlns:xlink", "http://www.w3.org/1999/xlink")
    return root, fonts


def _characters(text):
    return Counter(c for c in normalize("NFKC", text) if not c.isspace())


def _check_text(page, expected, cancel):
    if _characters(page.get_text()) != expected:
        raise ValueError("SVG text could not be verified. Check fonts, visibility and page bounds.")
    for span in page.get_texttrace():
        guard(cancel)
        if any(glyph == 0 and not chr(code).isspace() for code, glyph, *_ in span["chars"]):
            raise ValueError("A character has no printable glyph. Check the SVG fonts.")


def _convert(root, fonts, cancel, *, db=None):
    import svg2pdf_py as converter

    guard(cancel)
    if db is None:
        db = converter.FontDatabase.system() if fonts else converter.FontDatabase()
    raw = converter.svg_to_pdf(ET.tostring(root, encoding="unicode"), db)
    guard(cancel)
    with pdf.open(stream=raw, filetype="pdf") as src:
        size = src[0].rect
        width, height = size.width * 0.75, size.height * 0.75
        if src.is_repaired or len(src) != 1 or not (1 <= width <= 14400 and 1 <= height <= 14400):
            raise ValueError("SVG page dimensions must be between 1 and 14,400 points.")
        with pdf.open() as result:
            result.new_page(width=width, height=height)
            result[0].show_pdf_page(result[0].rect, src, 0)
            return result.tobytes(garbage=1, deflate=True)


def _preview(page):
    zoom = min(3, 1024 / max(page.rect.width, page.rect.height))
    image = page.get_pixmap(matrix=pdf.Matrix(zoom, zoom), colorspace=pdf.csRGB, alpha=False)
    return Image.frombytes("RGB", (image.width, image.height), image.samples)


def create(final, source, cancel, progress):
    path = Path(source).absolute()
    if path.suffix.lower() != ".svg":
        raise ValueError("Choose a local .svg file.")
    with read_local(path) as stream:
        raw = stream.read(_LIMIT + 1)
        root, fonts = _parse(raw, cancel)
        progress(1, 3)
        expected = _characters("".join(t for n in root.iter("text") for t in n.itertext()))
        if sum(expected.values()) > 50000:
            raise ValueError("Choose a drawing with at most 50,000 non-space characters.")
        data = _convert(root, fonts, cancel)
        progress(2, 3)

        def check():
            guard(cancel)
            stream.seek(0)
            if stream.read(_LIMIT + 1) != raw:
                raise ValueError("The SVG changed during creation.")

        with publish_export(final, check) as out:
            out.write(data)
            out.seek(0)
            if out.read() != data:
                raise ValueError(_FAILED)
            with pdf.open(stream=data, filetype="pdf") as saved:
                if saved.is_repaired or len(saved) != 1:
                    raise ValueError(_FAILED)
                if fonts:
                    _check_text(saved[0], expected, cancel)
                _preview(saved[0])
            progress(3, 3)
    return dict(count=1, path=str(final))


def write(page, out, cancel, progress):
    guard(cancel)
    raw = page.get_svg_image(text_as_path=True).encode("utf8")
    root, fonts = _parse(raw, cancel)
    root.set("width", f"{page.rect.width}pt")
    root.set("height", f"{page.rect.height}pt")
    progress(1, 3)
    data = ET.tostring(root, encoding="utf-8")
    if len(data) > _LIMIT:
        raise ValueError(_INVALID)
    with pdf.open(stream=_convert(root, fonts, cancel), filetype="pdf") as rendered:
        a, b = _preview(page), _preview(rendered[0])
        if (
            abs(page.rect.width - rendered[0].rect.width) > 0.01
            or abs(page.rect.height - rendered[0].rect.height) > 0.01
        ):
            raise ValueError(_FAILED)
        diff = ImageChops.difference(a, b.resize(a.size))
        if max(ImageStat.Stat(diff).mean) > 3 or any(
            max(ImageStat.Stat(diff.crop((x, y, min(x + 32, a.width), min(y + 32, a.height)))).mean)
            > 40
            for y in range(0, a.height, 32)
            for x in range(0, a.width, 32)
            if min(a.height - y, a.width - x) >= 8
        ):
            raise ValueError(_FAILED)
    progress(2, 3)
    guard(cancel)
    out.write(data)
    out.seek(0)
    if out.read() != data:
        raise ValueError(_FAILED)
    progress(3, 3)
