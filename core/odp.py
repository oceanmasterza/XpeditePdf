"""Write a self-contained OpenDocument presentation from the static slide model."""

from math import cos, radians, sin
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from pptx.enum.dml import MSO_FILL_TYPE
from pptx.enum.shapes import MSO_SHAPE_TYPE

from .engine import guard
from .odf import FO, MAN, OFF, STYLE, TXT, literal, xml
from .slide_export import MAX_SIZE

DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
SVG = "{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}"
LINK = "{http://www.w3.org/1999/xlink}"
MIME = b"application/vnd.oasis.opendocument.presentation"


def _pt(n):
    return f"{n:.5f}pt"


def _styles(w, h):
    root = ET.Element(OFF + "document-styles", {OFF + "version": "1.3"})
    # Impress ignores the master page size without this section.
    ET.SubElement(root, OFF + "styles")
    auto = ET.SubElement(root, OFF + "automatic-styles")
    layout = ET.SubElement(auto, STYLE + "page-layout", {STYLE + "name": "Layout"})
    ET.SubElement(
        layout,
        STYLE + "page-layout-properties",
        {
            FO + "page-width": _pt(w),
            FO + "page-height": _pt(h),
            FO + "margin": "0pt",
            STYLE + "print-orientation": "landscape" if w >= h else "portrait",
        },
    )
    masters = ET.SubElement(root, OFF + "master-styles")
    ET.SubElement(
        masters,
        STYLE + "master-page",
        {STYLE + "name": "Default", STYLE + "page-layout-name": "Layout"},
    )
    return xml(root)


def _position(s):
    x, y, w, h = (v.pt for v in (s.left, s.top, s.width, s.height))
    attrs = {SVG + "width": _pt(w), SVG + "height": _pt(h)}
    if s.rotation:
        # ODF rotates about the origin before translating the local top left.
        a = radians(s.rotation)
        x += (w - w * cos(a) + h * sin(a)) / 2
        y += (h - w * sin(a) - h * cos(a)) / 2
        attrs[DRAW + "transform"] = f"rotate ({-a}) translate ({_pt(x)} {_pt(y)})"
    else:
        attrs.update({SVG + "x": _pt(x), SVG + "y": _pt(y)})
    return attrs


def _shape(page, s, style, parts):
    kind = s.shape_type
    props = {DRAW + "stroke": "none", DRAW + "fill": "none"}
    if kind == MSO_SHAPE_TYPE.LINE:
        tag = "line"
        attrs = {
            SVG + "x1": _pt(s.begin_x.pt),
            SVG + "y1": _pt(s.begin_y.pt),
            SVG + "x2": _pt(s.end_x.pt),
            SVG + "y2": _pt(s.end_y.pt),
        }
    else:
        tag = "rect" if kind == MSO_SHAPE_TYPE.AUTO_SHAPE else "frame"
        attrs = _position(s)
        if tag == "rect" and s.fill.type == MSO_FILL_TYPE.SOLID:
            props.update(
                {DRAW + "fill": "solid", DRAW + "fill-color": "#" + str(s.fill.fore_color.rgb)}
            )
    if tag != "frame" and s.line.fill.type == MSO_FILL_TYPE.SOLID:
        props.update(
            {
                DRAW + "stroke": "solid",
                SVG + "stroke-color": "#" + str(s.line.color.rgb),
                SVG + "stroke-width": _pt(s.line.width.pt),
            }
        )
    if kind == MSO_SHAPE_TYPE.TEXT_BOX:
        props.update(
            {
                DRAW + "textarea-vertical-align": "middle",
                FO + "padding-left": "0pt",
                FO + "padding-right": "0pt",
                FO + "padding-top": "0pt",
                FO + "padding-bottom": "0pt",
                DRAW + "auto-grow-height": "false",
                DRAW + "auto-grow-width": "false",
                FO + "wrap-option": "no-wrap",
            }
        )
    attrs[DRAW + "style-name"] = style("graphic", props)
    node = ET.SubElement(page, DRAW + tag, attrs)
    if kind == MSO_SHAPE_TYPE.PICTURE:
        name = f"Pictures/image{len(parts)}.png"
        parts[name] = s.image.blob
        ET.SubElement(
            node,
            DRAW + "image",
            {
                LINK + "href": name,
                LINK + "type": "simple",
                LINK + "show": "embed",
                LINK + "actuate": "onLoad",
            },
        )
    elif kind == MSO_SHAPE_TYPE.TEXT_BOX:
        (run,) = s.text_frame.paragraphs[0].runs
        f = run.font
        name = style(
            "text",
            {
                FO + "font-family": f.name,
                FO + "font-size": _pt(f.size.pt),
                FO + "font-weight": "bold" if f.bold else "normal",
                FO + "font-style": "italic" if f.italic else "normal",
                FO + "color": "#" + str(f.color.rgb),
            },
        )
        box = ET.SubElement(node, DRAW + "text-box")
        para = ET.SubElement(
            box,
            TXT + "p",
            {
                TXT + "style-name": style(
                    "paragraph", {FO + "text-align": "start", FO + "margin": "0pt"}
                )
            },
        )
        literal(ET.SubElement(para, TXT + "span", {TXT + "style-name": name}), run.text)


def save(deck, out, cancel):
    parts = {"styles.xml": _styles(deck.slide_width.pt, deck.slide_height.pt)}
    root = ET.Element(OFF + "document-content", {OFF + "version": "1.3"})
    auto = ET.SubElement(root, OFF + "automatic-styles")
    body = ET.SubElement(ET.SubElement(root, OFF + "body"), OFF + "presentation")
    names = {}

    def style(family, props):
        key = family, tuple(props.items())
        if key not in names:
            name = names[key] = f"S{len(names)}"
            node = ET.SubElement(
                auto, STYLE + "style", {STYLE + "family": family, STYLE + "name": name}
            )
            ET.SubElement(node, STYLE + family + "-properties", props)
        return names[key]

    for i, slide in enumerate(deck.slides, 1):
        guard(cancel)
        page = ET.SubElement(
            body, DRAW + "page", {DRAW + "name": f"Slide {i}", DRAW + "master-page-name": "Default"}
        )
        for shape in slide.shapes:
            guard(cancel)
            _shape(page, shape, style, parts)
    parts["content.xml"] = xml(root)
    manifest = ET.Element(MAN + "manifest", {MAN + "version": "1.3"})
    for name in ["/", *parts]:
        media = (
            MIME.decode() if name == "/" else "image/png" if name.endswith(".png") else "text/xml"
        )
        ET.SubElement(
            manifest, MAN + "file-entry", {MAN + "full-path": name, MAN + "media-type": media}
        )
    parts["META-INF/manifest.xml"] = xml(manifest)
    with ZipFile(out, "w") as z:
        z.writestr("mimetype", MIME)
        for name, data in parts.items():
            guard(cancel)
            z.writestr(name, data, ZIP_DEFLATED)
    if out.tell() > MAX_SIZE:
        raise ValueError("Presentation exceeds 96 MiB. Choose fewer pages.")
    out.seek(0)
    with ZipFile(out) as z:
        for name, data in {"mimetype": MIME, **parts}.items():
            guard(cancel)
            if z.read(name) != data:
                raise ValueError("Could not verify the saved presentation.")
