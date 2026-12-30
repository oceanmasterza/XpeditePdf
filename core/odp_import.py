"""Read static Impress slides into the shared in-memory slide rendering model."""

import io
import math
import re
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Pt

from .engine import guard
from .odf import FO, MAN, OFF, STYLE, TXT, parse_xml
from .odp import DRAW, LINK, MIME, SVG
from .slide_export import MAX_SIZE, MAX_SLIDES

PRES = "{urn:oasis:names:tc:opendocument:xmlns:presentation:1.0}"
_BAD = "Choose a self-contained ODP presentation without scripts, links or encrypted content."
_COMPLEX = "Use static text frames, rectangles, straight lines and embedded PNG or JPEG pictures."


def _package(archive, cancel):
    parts = archive.infolist()
    if len(parts) > 5000 or sum(part.file_size for part in parts) > MAX_SIZE * 2:
        raise ValueError(_BAD)
    names = set()
    for part in parts:
        guard(cancel)
        name = part.filename.casefold()
        if (
            name in names
            or name.startswith(("/", "basic/", "scripts/", "object "))
            or "\\" in name
            or ":" in name
            or ".." in name.split("/")
            or part.flag_bits & 1
            or part.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
            or part.file_size > 32 * 1024**2
        ):
            raise ValueError(_BAD)
        names.add(name)
    if archive.read("mimetype") != MIME:
        raise ValueError(_BAD)
    manifest = parse_xml(archive.read("META-INF/manifest.xml"))
    if (
        manifest.tag != MAN + "manifest"
        or manifest.find(".//" + MAN + "encryption-data") is not None
    ):
        raise ValueError(_BAD)
    styles = parse_xml(archive.read("styles.xml"))
    content = parse_xml(archive.read("content.xml"))
    if styles.tag != OFF + "document-styles" or content.tag != OFF + "document-content":
        raise ValueError(_BAD)
    for root in (styles, content):
        for i, node in enumerate(root.iter()):
            if i % 1024 == 0:
                guard(cancel)
            if node.get(TXT + "display") == "none" or node.get(FO + "display") == "none":
                raise ValueError("Remove hidden text before importing.")
            if node.tag == DRAW + "layer" and node.get(DRAW + "display", "always") != "always":
                raise ValueError("Remove hidden or conditional layers before importing.")
            if node.tag in (OFF + "scripts", OFF + "event-listeners") and len(node):
                raise ValueError(_BAD)
            href = node.get(LINK + "href")
            if href and (
                node.tag != DRAW + "image" or not re.fullmatch(r"Pictures/[^/\\:]+", href)
            ):
                raise ValueError(_BAD)
    bodies = content.findall(OFF + "body/" + OFF + "presentation")
    if len(bodies) != 1:
        raise ValueError(_BAD)
    return styles, content, bodies[0]


def _pt(value):
    match = re.fullmatch(r"([-+]?(?:\d{1,5}(?:\.\d{1,16})?|\.\d{1,16}))(pt|in|cm|mm|pc|px)", value)
    if not match:
        raise ValueError(_COMPLEX)
    number = (
        float(match[1])
        * {"in": 72, "pt": 1, "mm": 72 / 25.4, "cm": 72 / 2.54, "pc": 12, "px": 0.75}[match[2]]
    )
    if abs(number) > 14400:
        raise ValueError(_COMPLEX)
    return number


def _geometry(node):
    w, h = (_pt(node.get(SVG + k, "")) for k in ("width", "height"))
    if min(Pt(w), Pt(h)) <= 0:
        raise ValueError(_COMPLEX)
    transform = node.get(DRAW + "transform")
    if not transform:
        x, y = (_pt(node.get(SVG + k, "0pt")) for k in ("x", "y"))
        return (Pt(x), Pt(y), Pt(w), Pt(h)), 0
    if len(transform) > 256:
        raise ValueError(_COMPLEX)
    # ODF rotates around the local origin and then translates. The slide
    # renderer rotates around the centre of the unrotated bounding box.
    match = re.fullmatch(
        r"rotate\s*\(\s*([+\-0-9.eE]+)\s*\)\s*translate\s*\(\s*([^,\s]+)[,\s]+([^\s)]+)\s*\)",
        transform.strip(),
    )
    if not match:
        raise ValueError(_COMPLEX)
    angle = -float(match[1])
    if not math.isfinite(angle) or abs(angle) > math.tau + 0.001:
        raise ValueError(_COMPLEX)
    c, s = math.cos(angle), math.sin(angle)
    x = _pt(match[2]) + ((c - 1) * w - s * h) / 2
    y = _pt(match[3]) + (s * w + (c - 1) * h) / 2
    degrees = math.degrees(angle)
    if abs(degrees - round(degrees)) < 0.001:
        degrees = round(degrees)
    return (Pt(x), Pt(y), Pt(w), Pt(h)), degrees % 360


def _rectangle_content(node, props):
    """Recognize Impress's fixed rectangle template without evaluating formulas."""
    if (
        not len(node)
        or node[-1].tag != DRAW + "enhanced-geometry"
        or any(
            props.get(DRAW + k, "false") != "false"
            for k in ("auto-grow-height", "auto-grow-width", "fit-to-size", "shrink-to-fit")
        )
        or props.get(FO + "wrap-option", "wrap") != "wrap"
    ):
        raise ValueError(_COMPLEX)
    geometry = node[-1]
    if (
        geometry.attrib
        != {
            DRAW + "type": "ooxml-rect",
            DRAW + "mirror-horizontal": "false",
            DRAW + "mirror-vertical": "false",
            DRAW + "glue-points": "?f0 0 0 ?f1 ?f0 ?f2 ?f3 ?f1",
            DRAW + "text-areas": "0 0 ?f3 ?f2",
            DRAW + "enhanced-path": "M 0 0 L ?f3 0 ?f3 ?f2 0 ?f2 Z N",
            SVG + "viewBox": "0 0 0 0",
        }
        or len(geometry) != 4
    ):
        raise ValueError(_COMPLEX)
    for i, expr in enumerate(("logwidth/2", "logheight/2", "logheight", "logwidth")):
        eq = geometry[i]
        if (
            eq.tag != DRAW + "equation"
            or len(eq)
            or eq.attrib != {DRAW + "name": f"f{i}", DRAW + "formula": expr}
        ):
            raise ValueError(_COMPLEX)
    return node[:-1]


def _color(value):
    if not re.fullmatch("#[0-9a-fA-F]{6}", value):
        raise ValueError(_COMPLEX)
    return RGBColor.from_string(value[1:])


def _paint(fill, kind, color):
    if kind == "none":
        fill.background()
    elif kind == "solid":
        fill.solid()
        fill.fore_color.rgb = _color(color)
    else:
        raise ValueError(_COMPLEX)


class _Deck:
    def __init__(self, archive, styles, content, cancel):
        self.archive = archive
        self.cancel = cancel
        self.styles = {}
        self.layouts = {}
        self.masters = {}
        self.fonts = {}
        self.characters = 2_000_000
        self.runs = 50000
        self.pixels = 80_000_000
        self.picture_bytes = MAX_SIZE
        self.remaining_objects = 21_000
        for root in (styles, content):
            for style in root.iter(STYLE + "style"):
                self.styles[style.get(STYLE + "family"), style.get(STYLE + "name")] = style
            for node in root.iter(STYLE + "font-face"):
                self.fonts[node.get(STYLE + "name")] = node.get(SVG + "font-family", "")
            for node in root.iter(STYLE + "page-layout"):
                props = node.find(STYLE + "page-layout-properties")
                if props is not None:
                    self.layouts[node.get(STYLE + "name")] = props
            for node in root.iter(STYLE + "master-page"):
                self.masters[node.get(STYLE + "name")] = node

    def properties(self, family, name):
        props = {}
        seen = set()
        while name:
            if name in seen or len(seen) >= 24:
                raise ValueError(_BAD)
            seen.add(name)
            style = self.styles[family, name]
            for item in style:
                if item.tag in (
                    STYLE + "text-properties",
                    STYLE + "paragraph-properties",
                    STYLE + "graphic-properties",
                    STYLE + "drawing-page-properties",
                ):
                    attrs = item.attrib
                    # Resolve the local face before inheriting parent properties.
                    # Impress often assigns a different face name to each run.
                    face = attrs.get(STYLE + "font-name")
                    if face and FO + "font-family" not in attrs:
                        attrs = attrs | {FO + "font-family": self.fonts.get(face, face)}
                    props = attrs | props
            name = style.get(STYLE + "parent-style-name")
        return props

    def page(self, page, deck):
        master = self.masters[page.get(DRAW + "master-page-name")]
        props = self.properties("drawing-page", master.get(DRAW + "style-name")) | self.properties(
            "drawing-page", page.get(DRAW + "style-name")
        )
        if page.get(PRES + "visibility") == "hidden" or props.get(PRES + "visibility") == "hidden":
            raise ValueError("The presentation includes a hidden slide.")
        layout = self.layouts[master.attrib[STYLE + "page-layout-name"]]
        size = tuple(Pt(_pt(layout.attrib[FO + k])) for k in ("page-width", "page-height"))
        if min(size) < Pt(72) or max(size) > Pt(4032):
            raise ValueError("Choose slides with sides between 1 and 56 inches.")
        if not deck.slides:
            deck.slide_width, deck.slide_height = size
        elif size != (deck.slide_width, deck.slide_height):
            raise ValueError("Choose a presentation with one slide size.")
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.turbo_add_enabled = True
        if props.get(DRAW + "fill", "none") != "none":
            _paint(
                slide.background.fill,
                props[DRAW + "fill"],
                props.get(DRAW + "fill-color", "#ffffff"),
            )
        if props.get(PRES + "background-objects-visible") != "false":
            for node in master:
                if not node.tag.startswith(DRAW) or node.get(PRES + "placeholder") == "true":
                    continue
                # Impress creates footer slots even for presentations without fields.
                field = node.get(PRES + "class")
                # Impress may keep sample text in the master title slots.
                # Only corresponding frames on the slide supply visible text.
                if (
                    field in ("title", "subtitle", "outline")
                    and node.tag == DRAW + "frame"
                    and len(node) == 1
                    and node[0].tag == DRAW + "text-box"
                ):
                    continue
                if field in ("date-time", "header", "footer", "page-number"):
                    if props.get(PRES + "display-" + field) == "false":
                        continue
                    if (
                        field != "page-number"
                        and not page.get(PRES + "use-" + field + "-name")
                        and not "".join(node.itertext()).strip()
                    ):
                        continue
                raise ValueError("Remove master slide objects before importing.")
        self.slide_objects = 2000
        self.draw(slide.shapes, [node for node in page if node.tag != PRES + "notes"])

    def draw(self, shapes, objects, depth=0):
        # Untransformed ODF groups retain slide coordinates. Sort siblings
        # locally so a child's stacking position cannot escape its group.
        self.slide_objects -= len(objects)
        self.remaining_objects -= len(objects)
        if depth > 16 or self.slide_objects < 0:
            raise ValueError("Too many objects on one slide.")
        if self.remaining_objects < 0:
            raise ValueError("Choose fewer slide objects.")
        if any(DRAW + "z-index" in node.attrib for node in objects):
            if any(
                not re.fullmatch("[0-9]{1,9}", node.get(DRAW + "z-index", "")) for node in objects
            ):
                raise ValueError("Use consistent slide object stacking order.")
            objects.sort(key=lambda node: int(node.attrib[DRAW + "z-index"]))
        for node in objects:
            guard(self.cancel)
            if node.tag != DRAW + "g":
                self.shape(shapes, node)
                continue
            allowed = {DRAW + k for k in ("name", "id", "layer", "style-name", "z-index")}
            props = self.properties("graphic", node.get(DRAW + "style-name"))
            decorative = (
                "{urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0}decorative"
            )
            if (
                node.attrib.keys() - allowed
                or props.keys() - {decorative}
                or (node.text or "").strip()
                or any((child.tail or "").strip() for child in node)
            ):
                raise ValueError("Use groups without transformations or visual effects.")
            self.draw(shapes, list(node), depth + 1)

    def text(self, node, props, depth=0):
        guard(self.cancel)
        if depth > 24:
            raise ValueError(_BAD)
        text = node.text or ""
        for child in node:
            if child.tag == TXT + "span":
                if text:
                    yield text, props
                    text = ""
                new = self.properties("text", child.get(TXT + "style-name"))
                yield from self.text(child, props | new, depth + 1)
            elif child.tag == TXT + "s":
                n = child.get(TXT + "c", "1")
                if not re.fullmatch("[0-9]{1,4}", n) or not 1 <= int(n) <= 4096:
                    raise ValueError(_BAD)
                text += " " * int(n)
            elif child.tag == TXT + "tab":
                text += "\t"
            else:
                raise ValueError(_COMPLEX)
            text += child.tail or ""
            if len(text) > 65536:
                raise ValueError(_BAD)
        if text:
            yield text, props

    def paragraphs(self, frame, node, props):
        frame.vertical_anchor = {
            "middle": MSO_ANCHOR.MIDDLE,
            "bottom": MSO_ANCHOR.BOTTOM,
            "top": MSO_ANCHOR.TOP,
        }[props.get(DRAW + "textarea-vertical-align", "top")]
        for edge in ("left", "right", "top", "bottom"):
            value = props.get(FO + "padding-" + edge, props.get(FO + "padding", "0pt"))
            setattr(frame, "margin_" + edge, Pt(_pt(value)))
        for i, child in enumerate(node):
            if child.tag not in (TXT + "p", TXT + "h") or i >= 1000:
                raise ValueError(_COMPLEX)
            p = frame.add_paragraph() if i else frame.paragraphs[0]
            style = props | self.properties("paragraph", child.get(TXT + "style-name"))
            align = style.get(FO + "text-align", "start")
            p.alignment = {
                "center": PP_ALIGN.CENTER,
                "left": PP_ALIGN.LEFT,
                "start": PP_ALIGN.LEFT,
                "right": PP_ALIGN.RIGHT,
                "end": PP_ALIGN.RIGHT,
            }[align]
            for text, font in self.text(child, style):
                self.characters -= len(text)
                self.runs -= 1
                if min(self.runs, self.characters) < 0:
                    raise ValueError("Choose a presentation with less text.")
                run = p.add_run()
                run.text = text
                family = font.get(FO + "font-family", "Arial")
                size = _pt(font.get(FO + "font-size", "18pt"))
                if not 1 <= size <= 400 or len(family) > 256:
                    raise ValueError(_COMPLEX)
                run.font.name = family.strip("'\"")
                run.font.size = Pt(size)
                run.font.bold = font.get(FO + "font-weight") in ("bold", "700", "800", "900")
                run.font.italic = font.get(FO + "font-style") in ("italic", "oblique")
                run.font.color.rgb = _color(font.get(FO + "color", "#000000"))
        if frame.vertical_anchor == MSO_ANCHOR.TOP:
            # Impress positions the first baseline about one em below the
            # inset. The shared PowerPoint renderer already adds 0.9 em.
            first = frame.paragraphs[0]
            size = max((run.font.size.pt for run in first.runs), default=18)
            frame.margin_top = Pt(frame.margin_top.pt + 0.1 * size)

    def picture(self, shapes, node, geometry, angle):
        name = node.attrib[LINK + "href"]
        if not name or any(child.tag != TXT + "p" or len(child) or child.text for child in node):
            raise ValueError(_BAD)
        self.picture_bytes -= self.archive.getinfo(name).file_size
        if self.picture_bytes < 0:
            raise ValueError("Too much picture data.")
        data = self.archive.read(name)
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
            pixels = image.width * image.height
            self.pixels -= pixels
            if self.pixels < 0 or pixels > 12_000_000 or getattr(image, "n_frames", 1) != 1:
                raise ValueError(_COMPLEX)
            image.verify()
        shapes.add_picture(io.BytesIO(data), *geometry).rotation = angle

    def shape(self, shapes, node):
        props = self.properties("presentation", node.get(PRES + "style-name"))
        props.update(self.properties("graphic", node.get(DRAW + "style-name")))
        props.update(self.properties("paragraph", node.get(DRAW + "text-style-name")))
        if (
            props.get(DRAW + "opacity", "100%") != "100%"
            or props.get(SVG + "stroke-opacity", "100%") != "100%"
            or props.get(FO + "clip", "auto") != "auto"
            or props.get(DRAW + "shadow") == "visible"
            or props.get(STYLE + "mirror", "none") != "none"
            or node.get(PRES + "visibility") == "hidden"
            or node.get(DRAW + "display", "always") != "always"
            or props.get(DRAW + "display", "always") != "always"
            or props.get(DRAW + "marker-start")
            or props.get(DRAW + "marker-end")
        ):
            raise ValueError(_COMPLEX)
        if node.tag == DRAW + "line":
            if DRAW + "transform" in node.attrib or any(
                child.tag != TXT + "p" or len(child) or child.text for child in node
            ):
                raise ValueError(_COMPLEX)
            pts = [Pt(_pt(node.attrib[SVG + k])) for k in ("x1", "y1", "x2", "y2")]
            shape = shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *pts)
        else:
            geometry, angle = _geometry(node)
            if node.tag in (DRAW + "rect", DRAW + "custom-shape"):
                content = node if node.tag == DRAW + "rect" else _rectangle_content(node, props)
                if _pt(node.get(DRAW + "corner-radius", "0pt")) != 0:
                    raise ValueError(_COMPLEX)
                shape = shapes.add_shape(MSO_SHAPE.RECTANGLE, *geometry)
            elif node.tag == DRAW + "frame" and len(node) == 1:
                content = node[0]
                if content.tag == DRAW + "image":
                    if (
                        props.get(DRAW + "fill", "none") != "none"
                        or props.get(DRAW + "stroke", "none") != "none"
                    ):
                        raise ValueError(_COMPLEX)
                    self.picture(shapes, content, geometry, angle)
                    return
                if content.tag != DRAW + "text-box":
                    raise ValueError(_COMPLEX)
                shape = shapes.add_textbox(*geometry)
            else:
                raise ValueError(_COMPLEX)
            shape.rotation = angle
            _paint(
                shape.fill,
                props.get(DRAW + "fill", "none"),
                props.get(DRAW + "fill-color", "#ffffff"),
            )
            if len(content):
                self.paragraphs(shape.text_frame, content, props)
        stroke = props.get(DRAW + "stroke", "solid" if node.tag == DRAW + "line" else "none")
        _paint(shape.line.fill, stroke, props.get(SVG + "stroke-color", "#000000"))
        if stroke == "solid":
            shape.line.width = Pt(max(0.1, _pt(props.get(SVG + "stroke-width", "1pt"))))


def read(raw, cancel):
    """Parse a bounded ODP package. No package part is extracted to disk."""
    guard(cancel)
    if len(raw) > MAX_SIZE:
        raise ValueError("Choose a presentation up to 96 MiB.")
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            styles, content, body = _package(archive, cancel)
            pages = body.findall(DRAW + "page")
            if not 1 <= len(pages) <= MAX_SLIDES or any(
                node.tag
                not in (
                    DRAW + "page",
                    PRES + "settings",
                    TXT + "sequence-decls",
                    TXT + "user-field-decls",
                    TXT + "variable-decls",
                )
                for node in body
            ):
                raise ValueError(_BAD)
            model = _Deck(archive, styles, content, cancel)
            deck = Presentation()
            for number, page in enumerate(pages, 1):
                guard(cancel)
                try:
                    model.page(page, deck)
                except ValueError as exc:
                    raise ValueError(f"Slide {number}. {exc}") from exc
            return deck
    except (
        BadZipFile,
        ET.ParseError,
        KeyError,
        UnicodeError,
        Image.UnidentifiedImageError,
        Image.DecompressionBombError,
    ) as exc:
        raise ValueError(_BAD) from exc
