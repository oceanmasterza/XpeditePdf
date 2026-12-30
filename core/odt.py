"""Editable OpenDocument text exchange using the shared PDF layout analysis."""

import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import pymupdf as pdf

from .engine import guard
from .odf import FO, MAN, OFF, STYLE, TAB, TXT, literal, xml
from .word_export import _preview
from .word_layout import Picture, Table, layout

MIME = b"application/vnd.oasis.opendocument.text"
DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
SVG = "{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}"
LINK = "{http://www.w3.org/1999/xlink}"
LIMIT = 64 * 1024**2


class Document:
    def __init__(self):
        self.root = ET.Element(OFF + "document-content", {OFF + "version": "1.3"})
        self.styles = ET.SubElement(self.root, OFF + "automatic-styles")
        self.body = ET.SubElement(ET.SubElement(self.root, OFF + "body"), OFF + "text")
        self.pictures = []
        self.fonts = {}
        self.tables = 0
        self.remaining = 2_000_000
        self.style("NewPage", "paragraph", {FO + "break-before": "page"})
        self.style(
            "Grid", "table-cell", {FO + "border": "0.5pt solid #748895", FO + "padding": "3pt"}
        )
        bullets = ET.SubElement(self.styles, TXT + "list-style", {STYLE + "name": "Bullets"})
        ET.SubElement(
            bullets,
            TXT + "list-level-style-bullet",
            {TXT + "level": "1", TXT + "bullet-char": "\u2022"},
        )

    def style(self, name, kind, props):
        s = ET.SubElement(
            self.styles, STYLE + "style", {STYLE + "name": name, STYLE + "family": kind}
        )
        ET.SubElement(s, STYLE + kind + "-properties", props)

    def paragraph(self, parent, item, start=False):
        if item.bullet:
            listing = ET.SubElement(parent, TXT + "list", {TXT + "style-name": "Bullets"})
            parent = ET.SubElement(listing, TXT + "list-item")
        para = ET.SubElement(parent, TXT + ("h" if item.heading else "p"))
        if item.heading:
            para.set(TXT + "outline-level", str(item.heading))
        if start:
            para.set(TXT + "style-name", "NewPage")
        for span in item.spans:
            flags = span["flags"]
            props = {
                FO + "font-size": f"{max(1, round(span['size'], 1))}pt",
                FO + "color": f"#{span['color']:06x}",
            }
            if flags & pdf.TEXT_FONT_BOLD:
                props[FO + "font-weight"] = "bold"
            if flags & pdf.TEXT_FONT_ITALIC:
                props[FO + "font-style"] = "italic"
            if flags & pdf.TEXT_FONT_MONOSPACED:
                props[FO + "font-family"] = "Courier New"
            if span.get("marked"):
                props[FO + "background-color"] = "#ffff00"
            key = tuple(props.items())
            if key not in self.fonts:
                self.fonts[key] = name = f"T{len(self.fonts)}"
                self.style(name, "text", props)
            self.remaining -= len(span["text"])
            if self.remaining < 0:
                raise ValueError("Choose a shorter range for ODT.")
            node = ET.SubElement(para, TXT + "span", {TXT + "style-name": self.fonts[key]})
            literal(node, span["text"])

    def table(self, item):
        self.tables += 1
        table = ET.SubElement(self.body, TAB + "table", {TAB + "name": f"Table{self.tables}"})
        ET.SubElement(
            table, TAB + "table-column", {TAB + "number-columns-repeated": str(len(item.rows[0]))}
        )
        for row in item.rows:
            record = ET.SubElement(table, TAB + "table-row")
            for cell in row:
                target = ET.SubElement(
                    record,
                    TAB + "table-cell",
                    {TAB + "style-name": "Grid", OFF + "value-type": "string"},
                )
                if not cell:
                    ET.SubElement(target, TXT + "p")
                for para in cell:
                    self.paragraph(target, para)

    def picture(self, item, start):
        para = ET.SubElement(self.body, TXT + "p")
        if start:
            para.set(TXT + "style-name", "NewPage")
        w, h = item.box.width, item.box.height
        factor = min(1, 450 / w, 615 / h)
        name = f"Pictures/Image{len(self.pictures) + 1}.png"
        frame = ET.SubElement(
            para,
            DRAW + "frame",
            {
                TXT + "anchor-type": "as-char",
                SVG + "width": f"{w * factor:.3f}pt",
                SVG + "height": f"{h * factor:.3f}pt",
            },
        )
        ET.SubElement(
            frame,
            DRAW + "image",
            {
                LINK + "href": name,
                LINK + "type": "simple",
                LINK + "show": "embed",
                LINK + "actuate": "onLoad",
            },
        )
        self.pictures.append((name, item))

    def page(self, items, start, cancel):
        if not items or start and isinstance(items[0], Table):
            p = ET.SubElement(self.body, TXT + "p")
            if start:
                p.set(TXT + "style-name", "NewPage")
            start = False
        for item in items:
            guard(cancel)
            if isinstance(item, Picture):
                self.picture(item, start)
            elif isinstance(item, Table):
                self.table(item)
            else:
                self.paragraph(self.body, item, start)
            start = False


def write(doc, stream, first, last, cancel, progress):
    model = Document()
    any_text = False
    for i in range(first, last):
        guard(cancel)
        items, has_text = layout(doc[i], cancel)
        any_text |= has_text
        model.page(items, i != first, cancel)
        progress(i - first + 1, last - first + 1)
    if not any_text:
        raise ValueError("Choose pages with editable text.")
    manifest = ET.Element(MAN + "manifest", {MAN + "version": "1.3"})
    types = {"/": MIME.decode(), "content.xml": "text/xml"}
    types.update({name: "image/png" for name, _ in model.pictures})
    for name, kind in types.items():
        ET.SubElement(
            manifest, MAN + "file-entry", {MAN + "full-path": name, MAN + "media-type": kind}
        )
    content = xml(model.root)
    if len(content) > 16 * 1024**2:
        raise ValueError("Choose a shorter ODT range.")
    meta = xml(manifest)
    total = len(content)
    with ZipFile(stream, "w") as z:
        z.writestr(ZipInfo("mimetype"), MIME, compress_type=ZIP_STORED)
        z.writestr(ZipInfo("META-INF/manifest.xml"), meta, compress_type=ZIP_DEFLATED)
        z.writestr(ZipInfo("content.xml"), content, compress_type=ZIP_DEFLATED)
        for name, picture in model.pictures:
            guard(cancel)
            data = _preview(doc, picture)
            total += len(data)
            if total > LIMIT:
                raise ValueError("Choose fewer picture pages for ODT.")
            z.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    guard(cancel)
    stream.seek(0)
    with ZipFile(stream) as z:
        if (
            z.read("mimetype") != MIME
            or z.read("META-INF/manifest.xml") != meta
            or z.read("content.xml") != content
            or len(z.infolist()) != 3 + len(model.pictures)
        ):
            raise ValueError("Could not verify the ODT document.")
        ET.fromstring(content)
        for name, _ in model.pictures:
            guard(cancel)
            if not z.read(name).startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Could not verify a picture.")
    progress(last - first + 1, last - first + 1)
    guard(cancel)
