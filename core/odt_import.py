"""Reflow static Writer text and local pictures without evaluating links or fields."""

import io
import re
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

import pymupdf as pdf
from PIL import Image

from . import markdown_import as flow
from .engine import guard
from .odf import FO, MAN, OFF, STYLE, TAB, TXT, parse_xml
from .odt import DRAW, LIMIT, LINK, MIME, SVG
from .storage import publish
from .workspace_store import read_local

_BAD = "Choose a self-contained ODT document with simple paragraphs, lists, unmerged tables and embedded pictures."
_PAGE = flow._BOTTOM
_LEFT = flow._LEFT
_WIDTH = flow._RIGHT - flow._LEFT


def _number(raw, limit):
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 6 or not 1 <= int(raw) <= limit:
        raise ValueError(_BAD)
    return int(raw)


def _length(value):
    m = re.fullmatch(r"([0-9]{1,5}(?:\.[0-9]+)?)(pt|cm|mm|in|px)", value)
    if not m:
        raise ValueError(_BAD)
    pt = float(m[1]) * {"pt": 1, "cm": 72 / 2.54, "mm": 72 / 25.4, "in": 72, "px": 0.75}[m[2]]
    if not 0 < pt <= 14400:
        raise ValueError(_BAD)
    return pt


class Writer(flow.Layout):
    def __init__(self, doc, cancel, archive, roots):
        super().__init__(doc, cancel)
        self.archive = archive
        self.pixels = 0
        self.expected_images = []
        self.styles = {}
        self.list_styles = {}
        self.outline = []
        self.characters = 2_000_000
        for root in roots:
            for style in root.iter(STYLE + "style"):
                self.styles[style.get(STYLE + "family"), style.get(STYLE + "name")] = style
            for style in root.iter(TXT + "list-style"):
                self.list_styles[style.get(STYLE + "name")] = style

    def properties(self, node, kind):
        name = node.get(TXT + "style-name") or node.get(TAB + "style-name")
        seen = set()
        props = {}
        while name:
            style = self.styles.get((kind, name))
            if style is None:
                break
            if name in seen or len(seen) > 32:
                raise ValueError(_BAD)
            seen.add(name)
            for item in style:
                if item.tag in (
                    STYLE + "text-properties",
                    STYLE + "paragraph-properties",
                    STYLE + "table-properties",
                ):
                    props = item.attrib | props
            name = style.get(STYLE + "parent-style-name")
        if props.get(TXT + "display") == "none" or props.get(FO + "display") == "none":
            raise ValueError("Remove hidden text before importing.")
        return props

    def runs(self, node, style, depth=0):
        guard(self.cancel)
        if depth > 24:
            raise ValueError(_BAD)
        props = self.properties(node, "text" if depth else "paragraph")
        if FO + "font-weight" in props:
            style = replace(style, bold=props[FO + "font-weight"] in ("bold", "700", "800", "900"))
        if FO + "font-style" in props:
            style = replace(style, italic=props[FO + "font-style"] in ("italic", "oblique"))
        if node.text:
            yield node.text, style
        for child in node:
            if child.tag in (TXT + "span", TXT + "a"):
                yield from self.runs(child, style, depth + 1)
            elif child.tag == TXT + "s":
                yield " " * _number(child.get(TXT + "c", "1"), 32767), style
            elif child.tag in (TXT + "tab", TXT + "line-break"):
                yield ("\t" if child.tag == TXT + "tab" else "\n"), style
            elif child.tag not in (
                TXT + "soft-page-break",
                TXT + "bookmark",
                TXT + "bookmark-start",
                TXT + "bookmark-end",
            ):
                raise ValueError(_BAD)
            if child.tail:
                yield child.tail, style

    def spans(self, node, heading=False):
        parts = []
        for text, style in self.runs(node, flow.Style(bold=heading)):
            self.characters -= len(text)
            if self.characters < 0:
                raise ValueError("Choose up to two million text characters.")
            parts.append((text, style))
        return parts

    def image(self, frame):
        if len(frame) != 1 or frame[0].tag != DRAW + "image":
            raise ValueError(_BAD)
        name = frame[0].get(LINK + "href", "")
        if not re.fullmatch(r"Pictures/[^/\\:]+", name) or name not in self.archive.namelist():
            raise ValueError("Choose an embedded PNG or JPEG picture.")
        raw = self.archive.read(name)
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG"]) as image:
            self.pixels += image.width * image.height
            if (
                self.pixels > 80_000_000
                or image.width * image.height > 16_000_000
                or getattr(image, "n_frames", 1) != 1
            ):
                raise ValueError("Too much picture data.")
            image.verify()
        width = _length(frame.get(SVG + "width", ""))
        height = _length(frame.get(SVG + "height", ""))
        scale = min(1, _WIDTH / width, 700 / height)
        width *= scale
        height *= scale
        self._space(height + 10)
        box = pdf.Rect(_LEFT, self.y, _LEFT + width, self.y + height)
        self.page.insert_image(box, stream=raw, keep_proportion=False)
        self.expected_images.append(len(self.doc))
        self.y += height + 10

    def paragraph(self, node, indent, prefix):
        props = self.properties(node, "paragraph")
        if props.get(FO + "break-before") == "page":
            self.y = _PAGE
        if node.find(DRAW + "frame") is not None:
            if (
                len(node) != 1
                or (node.text or "").strip()
                or (node[0].tail or "").strip()
                or prefix
            ):
                raise ValueError("Place each picture in a separate paragraph.")
            self.image(node[0])
            return
        level = _number(node.get(TXT + "outline-level", "1"), 10) if node.tag == TXT + "h" else 0
        size = (24, 18, 16, 14, 13, 12)[min(level, 6) - 1] if level else 11
        value = props.get(FO + "font-size", "")
        if value.endswith("pt"):
            size = max(6, min(72, _length(value)))
        spans = self.spans(node, bool(level))
        if prefix:
            spans.insert(0, (prefix, flow.Style()))
        if not spans:
            self._space(size * 1.5)
            self.y += size * 1.5
        for i, line in enumerate(self._wrap(spans, size, _WIDTH - indent)):
            self._space(size * 1.5)
            if i == 0 and level:
                title = "".join(t for t, _ in spans).strip()
                if title:
                    previous = self.outline[-1][0] if self.outline else 0
                    self.outline.append([min(level, previous + 1), title[:256], len(self.doc)])
            align = props.get(FO + "text-align")
            extra = _WIDTH - indent - sum(part[3] for part in line)
            x = _LEFT + indent + extra * {"center": 0.5, "right": 1, "end": 1}.get(align, 0)
            self._line(line, x, self.y + size * 1.1, size)
            self.y += size * 1.5
        self.y = _PAGE if props.get(FO + "break-after") == "page" else self.y + 8

    def table(self, table):
        if self.properties(table, "table").get(FO + "break-before") == "page":
            self.y = _PAGE
        count = 0
        columns = None
        top = self.y
        for group in table:
            if group.tag == TAB + "table-column":
                continue
            records = (
                group if group.tag in (TAB + "table-header-rows", TAB + "table-rows") else [group]
            )
            for row in records:
                guard(self.cancel)
                if (
                    row.tag != TAB + "table-row"
                    or not 1 <= len(row) <= 12
                    or row.get(TAB + "number-rows-repeated", "1") != "1"
                ):
                    raise ValueError(_BAD)
                if columns is None:
                    columns = len(row)
                if columns != len(row):
                    raise ValueError(_BAD)
                cells = []
                for cell in row:
                    if cell.tag != TAB + "table-cell" or any(
                        cell.get(TAB + k) is not None
                        for k in (
                            "formula",
                            "number-columns-spanned",
                            "number-rows-spanned",
                            "number-columns-repeated",
                        )
                    ):
                        raise ValueError(_BAD)
                    parts = []
                    for i, p in enumerate(cell):
                        if p.tag not in (TXT + "p", TXT + "h"):
                            raise ValueError(_BAD)
                        if i:
                            parts.append(("\n", flow.Style()))
                        parts.extend(self.spans(p))
                    cells.append(list(self._wrap(parts, 10, _WIDTH / columns - 12)))
                height = max(map(len, cells)) * 15 + 10
                if count and self.y + height > _PAGE:
                    self._grid(_LEFT, top, columns)
                if self._space(height) or not count:
                    top = self.y
                self._draw_row([{"attrs": {"align": "left"}}] * columns, _LEFT, (cells, height))
                count += 1
        if not count:
            raise ValueError(_BAD)
        self._grid(_LEFT, top, columns)
        self.y += 10

    def process(self, parent, depth=0, prefix="", list_style=None):
        if depth > 10:
            raise ValueError(_BAD)
        for node in parent:
            guard(self.cancel)
            if node.tag in (TXT + "p", TXT + "h"):
                self.paragraph(node, depth * 14, prefix)
                prefix = ""
            elif node.tag == TAB + "table":
                self.table(node)
            elif node.tag == TXT + "list":
                name = node.get(TXT + "style-name", list_style)
                style = self.list_styles.get(name)
                numbered = style is not None and any(
                    e.tag == TXT + "list-level-style-number"
                    and e.get(TXT + "level") == str(depth + 1)
                    for e in style
                )
                for i, item in enumerate(node, 1):
                    if item.tag != TXT + "list-item":
                        raise ValueError(_BAD)
                    self.process(item, depth + 1, f"{i}. " if numbered else "\u2022 ", name)
            elif node.tag not in (
                TXT + "sequence-decls",
                TXT + "user-field-decls",
                TXT + "variable-decls",
                TXT + "soft-page-break",
                TXT + "forms",
            ):
                raise ValueError(_BAD)


def _read(archive, cancel):
    info = archive.infolist()
    if len(info) > 2048 or sum(p.file_size for p in info) > 2 * LIMIT:
        raise ValueError(_BAD)
    seen = set()
    for p in info:
        guard(cancel)
        key = p.filename.casefold()
        if (
            key in seen
            or key.startswith(("basic/", "scripts/", "object "))
            or p.flag_bits & 1
            or p.file_size > 32 * 1024**2
            or p.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
        ):
            raise ValueError(_BAD)
        seen.add(key)
    if archive.read("mimetype") != MIME:
        raise ValueError(_BAD)
    manifest = parse_xml(archive.read("META-INF/manifest.xml"))
    if (
        manifest.tag != MAN + "manifest"
        or manifest.find(".//" + MAN + "encryption-data") is not None
    ):
        raise ValueError(_BAD)
    roots = [
        parse_xml(archive.read(key))
        for key in ("styles.xml", "content.xml")
        if key in archive.namelist()
    ]
    if (
        not roots
        or roots[-1].tag != OFF + "document-content"
        or roots[-1].find(".//" + OFF + "scripts/*") is not None
    ):
        raise ValueError(_BAD)
    body = roots[-1].find(OFF + "body/" + OFF + "text")
    if body is None:
        raise ValueError(_BAD)
    return roots, body


def create(final, source, cancel, progress):
    path = Path(source).absolute()
    if path.suffix.lower() != ".odt":
        raise ValueError(_BAD)
    with read_local(path) as stream:
        raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("Choose an ODT file up to 64 MiB.")

        def check():
            guard(cancel)
            stream.seek(0)
            if stream.read(LIMIT + 1) != raw:
                raise ValueError("The ODT document changed during import.")
            guard(cancel)

        with publish(final, verify=check) as staged:
            try:
                with ZipFile(io.BytesIO(raw)) as archive, pdf.open() as doc:
                    roots, body = _read(archive, cancel)
                    writer = Writer(doc, cancel, archive, roots)
                    writer.process(body)
                    writer._finish()
                    count = len(doc)
                    if not count or not (
                        any("".join(lines).strip() for lines, _ in writer.contents)
                        or writer.expected_images
                    ):
                        raise ValueError(_BAD)
                    if writer.outline:
                        doc.set_toc(writer.outline)
                    progress(0, count + 1)
                    guard(cancel)
                    doc.save(staged, garbage=1, deflate=True)
            except (BadZipFile, ET.ParseError, KeyError, UnicodeError) as exc:
                raise ValueError(_BAD) from exc
            progress(1, count + 1)
            with pdf.open(staged) as saved:
                if saved.is_repaired or len(saved) != count or saved.get_toc() != writer.outline:
                    raise ValueError("Could not verify Writer pages.")
                for i, page in enumerate(saved):
                    guard(cancel)
                    try:
                        flow._verify(page, writer.contents[i])
                    except ValueError as exc:
                        raise ValueError(f"Could not verify ODT page {i + 1}.") from exc
                    if len(page.get_image_info()) != writer.expected_images.count(i + 1):
                        raise ValueError("Could not verify ODT pictures.")
                    progress(i + 2, count + 1)
    return dict(count=count, path=str(final))
