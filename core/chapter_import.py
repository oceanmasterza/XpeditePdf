"""Lay out validated static chapters and verify the new PDF before publication."""

import re
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pymupdf as pdf

from . import markdown_import as flow
from .creation import MAX_BYTES, MAX_PAGES
from .engine import guard
from .storage import publish
from .workspace_store import read_local

_WIDTH = flow._RIGHT - flow._LEFT


_STATIC = "Use basic text, lists, rectangular tables and separate pictures."


def children(node):
    if (node.text or "").strip() or any((c.tail or "").strip() for c in node):
        raise ValueError("Wrap chapter text in paragraphs.")
    return node


def _inline(node, style, depth=0):
    if depth > 24:
        raise ValueError(_STATIC)
    if node.text:
        yield node.text, style
    for child in node:
        if child.tag == "br" and not len(child) and not child.text:
            yield None, style
        elif child.tag in ("b", "strong", "em", "i", "code", "span"):
            nested = replace(
                style,
                bold=style.bold or child.tag in ("b", "strong"),
                italic=style.italic or child.tag in ("em", "i"),
                code=style.code or child.tag == "code",
            )
            yield from _inline(child, nested, depth + 1)
        else:
            raise ValueError(_STATIC)
        if child.tail:
            yield child.tail, style


def _spans(node, bold=False):
    # Collapse normal XHTML whitespace across run boundaries, not across br.
    parts = []
    space = False
    for text, style in _inline(node, flow.Style(bold=bold)):
        if text is None:
            parts.append(("\n", style))
            space = False
            continue
        text = re.sub(r"[ \t\n\r]+", " ", text.replace("\xa0", " "))
        value = text.strip(" ")
        if value:
            if (space or text.startswith(" ")) and parts and parts[-1][0] != "\n":
                value = " " + value
            parts.append((value, style))
            space = False
        if text.endswith(" "):
            space = True
    return parts


def _rows(table):
    rows = []
    for group in children(table):
        for row in children(group) if group.tag in ("thead", "tbody", "tfoot") else [group]:
            if row.tag != "tr" or not 1 <= len(row) <= 12 or rows and len(row) != len(rows[0]):
                raise ValueError("Choose a rectangular table with up to 12 columns.")
            cells = []
            for cell in children(row):
                if cell.tag not in ("td", "th"):
                    raise ValueError(_STATIC)
                bold = cell.tag == "th"
                if not any(
                    n.tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol") for n in cell
                ):
                    parts = _spans(cell, bold)
                else:
                    parts = []
                    for p in children(cell):
                        if parts:
                            parts.append(("\n", flow.Style()))
                        if p.tag in ("ul", "ol"):
                            for i, item in enumerate(_items(p)):
                                if i:
                                    parts.append(("\n", flow.Style()))
                                parts.extend(item)
                        elif p.tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6"):
                            parts.extend(_spans(p, bold or p.tag != "p"))
                        else:
                            raise ValueError(_STATIC)
                cells.append(parts)
            rows.append(cells)
    if not rows:
        raise ValueError(_STATIC)
    return rows


def _items(node):
    for i, li in enumerate(children(node), 1):
        if li.tag != "li":
            raise ValueError(_STATIC)
        item = children(li)[0] if len(li) == 1 and li[0].tag == "p" else li
        prefix = "• " if node.tag == "ul" else f"{i}. "
        yield [(prefix, flow.Style()), *_spans(item)]


def blocks(parent, cancel, resolve_image, depth=0):
    if depth > 16:
        raise ValueError(_STATIC)
    for node in children(parent):
        guard(cancel)
        if node.tag in ("section", "div", "article", "main", "figure", "blockquote"):
            yield from blocks(node, cancel, resolve_image, depth + 1)
        elif node.tag == "img" or (node.tag == "p" and len(node) == 1 and node[0].tag == "img"):
            img = node if node.tag == "img" else children(node)[0]
            if len(img) or img.text:
                raise ValueError(_STATIC)
            yield "image", resolve_image(img.attrib["src"])
        elif node.tag == "table":
            yield "table", _rows(node)
        elif node.tag in ("ol", "ul"):
            for spans in _items(node):
                yield "text", (11, spans)
        elif node.tag in ("p", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(node.tag[1]) if node.tag.startswith("h") else 0
            spans = _spans(node, bool(level))
            if spans:
                yield "text", ((11, 24, 18, 16, 14, 13, 12)[level], spans)
        else:
            raise ValueError(_STATIC)


class _Book(flow.Layout):
    def __init__(self, doc, cancel):
        super().__init__(doc, cancel)
        self.outline = []
        self.images = Counter()

    def picture(self, picture):
        (w, h), data = picture
        scale = min(0.75, _WIDTH / w, 700 / h)
        width, height = w * scale, h * scale
        self._space(height + 10)
        # Flush preceding text before placing a figure into the page stream.
        self.shape.commit()
        self.shape = self.page.new_shape()
        x = flow._LEFT + (_WIDTH - width) / 2
        self.page.insert_image(pdf.Rect(x, self.y, x + width, self.y + height), stream=data)
        self.images[len(self.doc)] += 1
        self.y += height + 10

    def grid(self, rows):
        columns = len(rows[0])
        top = self.y
        for i, row in enumerate(rows):
            cells = [list(self._wrap(parts, 10, _WIDTH / columns - 12)) for parts in row]
            height = 15 * max(map(len, cells)) + 10
            if i and self.y + height > flow._BOTTOM:
                self._grid(flow._LEFT, top, columns)
            if self._space(height) or not i:
                top = self.y
            self._draw_row([{"attrs": {"align": "left"}}] * columns, flow._LEFT, (cells, height))
        self._grid(flow._LEFT, top, columns)
        self.y += 10

    def chapter(self, title, content, images):
        self.y = flow._BOTTOM
        self.outline.append([1, title, len(self.doc) + 1])
        for kind, value in content:
            guard(self.cancel)
            if kind == "image":
                self.picture(images[value])
            elif kind == "table":
                self.grid(value)
            else:
                size, spans = value
                for line in self._wrap(spans, size, _WIDTH):
                    self._space(size * 1.5)
                    self._line(line, flow._LEFT, self.y + size * 1.1, size)
                    self.y += size * 1.5
                self.y += 8


def create_pdf(final, source, cancel, progress, parse, suffixes, kind):
    path = Path(source).absolute()
    if path.suffix.lower() not in suffixes:
        raise ValueError(f"Choose a local {kind} file.")
    guard(cancel)
    with read_local(path) as stream:
        raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError(f"Choose a {kind} file up to 64 MiB.")
        chapters, images = parse(raw, cancel)
        if not chapters or len(chapters) > MAX_PAGES:
            raise ValueError("Choose a document with 1 to 1,000 chapters.")

        def verify():
            guard(cancel)
            stream.seek(0)
            if stream.read(MAX_BYTES + 1) != raw:
                raise ValueError(f"The {kind} file changed during conversion.")
            guard(cancel)

        with publish(final, verify=verify) as staged:
            with pdf.open() as doc:
                book = _Book(doc, cancel)
                for i, (title, content) in enumerate(chapters, 1):
                    book.chapter(title, content, images)
                    progress(i, 2 * len(chapters))
                    guard(cancel)
                book._finish()
                count = len(doc)
                doc.set_toc(book.outline)
                doc.save(staged, garbage=1, deflate=True)
            with pdf.open(staged) as saved:
                if saved.is_repaired or len(saved) != count or saved.get_toc() != book.outline:
                    raise ValueError(f"Could not verify {kind} chapters.")
                for i, page in enumerate(saved):
                    guard(cancel)
                    try:
                        flow._verify(page, book.contents[i])
                    except ValueError as exc:
                        raise ValueError(f"Could not verify {kind} text on page {i + 1}.") from exc
                    if len(page.get_image_info()) != book.images[i + 1]:
                        raise ValueError(f"Could not verify {kind} pictures.")
                    progress(len(chapters) + (i + 1) * len(chapters) // count, 2 * len(chapters))
    return dict(count=count, path=str(final))
