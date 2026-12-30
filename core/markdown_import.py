"""Render a bounded Mistune syntax tree directly, with no HTML or resource loader."""

import re
from dataclasses import dataclass, replace
from html.entities import html5
from pathlib import Path
from unicodedata import bidirectional, category, normalize
from urllib.parse import urlsplit

import mistune
import pymupdf as pdf
from mistune.plugins.table import table

from .creation import MAX_PAGES
from .engine import guard
from .storage import publish
from .workspace_store import read_local

_LIMIT = 512 * 1024
_LEFT, _RIGHT, _BOTTOM = 44, 551, 798
_INK = (0.08, 0.14, 0.19)
_BLUE = (0.02, 0.31, 0.58)


@dataclass(frozen=True)
class Style:
    bold: bool = False
    italic: bool = False
    code: bool = False
    url: str = ""

    @property
    def face(self):
        if self.code:
            return "cour"
        if self.bold:
            return "hebi" if self.italic else "hebo"
        return "heit" if self.italic else "helv"


def _link(url):
    parts = urlsplit(url)
    if (
        len(url) > 2048
        or parts.scheme not in ("http", "https")
        or parts.port == 0
        or not parts.hostname
        or parts.username is not None
        or not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", parts.netloc)
        or not url.isascii()
        or "\\" in url
        or not url.isprintable()
        or " " in url
    ):
        raise ValueError("Use only full HTTP or HTTPS links without credentials.")
    return url


def _entity(match):
    name = match[0][1:]
    if not name.startswith("#"):
        return html5.get(name, match[0])
    value = name[1:-1]
    number = int(value[1:], 16) if value.startswith(("x", "X")) else int(value)
    if number > 0x10FFFF or not chr(number).isprintable():
        raise ValueError("Unsupported character reference in Markdown.")
    return chr(number)


def _inline(nodes, style=Style()):
    previous_url = False
    for text, part in _runs(nodes, style):
        if previous_url and text and not text[0].isspace() and text[0] not in ".,;:!?)]}":
            yield " ", style
        yield text, part
        if text:
            previous_url = bool(part.url)


def _runs(nodes, style):
    for node in nodes:
        kind = node["type"]
        if kind == "text":
            # Only terminated entities are markup. Preserve names like AT&T and &copycat.
            yield (
                re.sub(
                    r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z0-9]+);",
                    _entity,
                    node["raw"],
                ),
                style,
            )
        elif kind == "codespan":
            yield node["raw"], replace(style, code=True)
        elif kind in ("softbreak", "linebreak"):
            yield (" " if kind == "softbreak" else "\n"), style
        elif kind in ("strong", "emphasis"):
            child = replace(style, bold=True) if kind == "strong" else replace(style, italic=True)
            yield from _inline(node["children"], child)
        elif kind == "link":
            url = _link(node["attrs"]["url"])
            label = list(_inline(node["children"], style))
            if "".join(t for t, _ in label) != url and label:
                yield from label
                yield " ", style
            # Only the visible destination itself is interactive.
            yield url, replace(style, url=url)
        else:
            raise ValueError("Remove images, HTML and unsupported Markdown formatting.")


def _parse(raw, cancel):
    if not raw or len(raw) > _LIMIT:
        raise ValueError("Choose a nonempty Markdown file up to 512 KiB.")
    try:
        source = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError:
        raise ValueError("Save the Markdown file as UTF-8.") from None
    if any(len(line) > 8192 for line in source.split("\n")):
        raise ValueError("Split Markdown lines longer than 8,192 characters.")
    guard(cancel)
    parse = mistune.create_markdown(renderer="ast", plugins=[table])
    try:
        nodes = parse(source)
        # Mistune unescapes link destinations before returning the tree. Reject
        # ambiguous entity spellings if that could change an interactive URL.
        if "&" in source:
            pending = list(nodes)
            while pending:
                node = pending.pop()
                if node["type"] == "link":
                    for match in re.finditer(
                        r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]+|[^\t\n\f <&#;]{1,32});", source
                    ):
                        if mistune.util.unescape(match[0]) != _entity(match):
                            raise ValueError(
                                "Ambiguous character reference. Escape the ampersand before creating links."
                            )
                    break
                pending.extend(node.get("children", ()))
        return nodes
    except (RecursionError, IndexError, KeyError, TypeError):
        raise ValueError("Simplify the Markdown structure.") from None


class Layout:
    def __init__(self, doc, cancel):
        self.doc, self.cancel = doc, cancel
        self.fonts, self.widths = {}, {}
        self.contents = []
        self.page = None
        self.y = _BOTTOM
        self.remaining = 2_000_000

    def _finish(self):
        if self.page is not None:
            self.shape.commit()
            for rect, url in self.links:
                self.page.insert_link({"kind": pdf.LINK_URI, "from": rect, "uri": url})

    def _space(self, height):
        guard(self.cancel)
        if self.y + height <= _BOTTOM:
            return False
        if height > _BOTTOM - _LEFT or len(self.doc) >= MAX_PAGES:
            raise ValueError("Split long table rows or use fewer than 1,000 pages.")
        self._finish()
        self.page = self.doc.new_page(width=595, height=842)
        self.y = _LEFT
        self.shape = self.page.new_shape()
        self.faces = set()
        self.links = []
        self.contents.append(([], []))
        return True

    def _glyph(self, face, char):
        key = face, char
        if key not in self.widths:
            if (
                not char.isprintable()
                or bidirectional(char) in ("R", "AL", "AN")
                or category(char).startswith("M")
            ):
                raise ValueError("Unsupported control, combining mark or writing direction.")
            for name in (face, "china-s"):
                if name not in self.fonts:
                    self.fonts[name] = pdf.Font(name)
                font = self.fonts[name]
                if font.has_glyph(ord(char)) and (width := font.glyph_advance(ord(char))) > 0:
                    self.widths[key] = name, width
                    break
            else:
                raise ValueError("The available fonts cannot represent all characters.")
        return self.widths[key]

    def _wrap(self, spans, size, width):
        line, used = [], 0
        for text, style in spans:
            self.remaining -= len(text)
            if self.remaining < 0:
                raise ValueError("Choose a document with less text.")
            marks = 0
            for i, c in enumerate(text):
                if not i % 1024:
                    guard(self.cancel)
                marks = marks + 1 if category(c).startswith("M") else 0
                if marks > 32:
                    raise ValueError("Too many consecutive combining marks.")
            for word in re.findall(r"\n| +|[^ \n]+", normalize("NFC", text).expandtabs(4)):
                guard(self.cancel)
                if word == "\n":
                    yield line
                    line, used = [], 0
                    continue
                chars = [self._glyph(style.face, c) for c in word]
                if line and not word.isspace() and used + sum(w for _, w in chars) * size > width:
                    yield line
                    line, used = [], 0
                for c, (face, advance) in zip(word, chars, strict=True):
                    if used + advance * size > width:
                        yield line
                        line, used = [], 0
                    if line and line[-1][:2] == (face, style.url):
                        f, url, value, w = line[-1]
                        line[-1] = f, url, value + c, w + advance * size
                    else:
                        line.append((face, style.url, c, advance * size))
                    used += advance * size
        yield line

    def _line(self, line, x, baseline, size):
        for face, url, text, width in line:
            if face not in self.faces:
                self.page.insert_font(fontname="Md" + face, fontbuffer=self.fonts[face].buffer)
                self.faces.add(face)
            if (
                self.shape.insert_text(
                    (x, baseline),
                    text,
                    fontname="Md" + face,
                    fontsize=size,
                    color=_BLUE if url else _INK,
                )
                != 1
            ):
                raise ValueError("A line of text did not fit on the page.")
            self.contents[-1][0].append(text)
            if url:
                self.links.append((pdf.Rect(x, baseline - size, x + width, baseline + 2), url))
                self.contents[-1][1].append(url)
            x += width

    def _row(self, row, left, header):
        width = (_RIGHT - left) / len(row)
        cells = [
            list(self._wrap(_inline(cell["children"], Style(bold=header)), 10, width - 12))
            for cell in row
        ]
        return cells, max(map(len, cells)) * 15 + 10

    def _draw_row(self, row, left, layout):
        cells, height = layout
        width = (_RIGHT - left) / len(row)
        for i, (cell, lines) in enumerate(zip(row, cells, strict=True)):
            x = left + i * width
            for j, line in enumerate(lines):
                extra = width - 12 - sum(part[3] for part in line)
                offset = {"center": 0.5, "right": 1}.get(cell["attrs"]["align"], 0) * extra
                self._line(line, x + 6 + offset, self.y + 16 + 15 * j, 10)
        self.y += height
        self.shape.draw_line((left, self.y), (_RIGHT, self.y))

    def _grid(self, left, top, columns):
        # One continuous rule per boundary keeps long grids detectable on re-export.
        self.shape.draw_line((left, top), (_RIGHT, top))
        for i in range(columns + 1):
            x = left + (_RIGHT - left) * i / columns
            self.shape.draw_line((x, top), (x, self.y))
        self.shape.finish(color=(0.35, 0.46, 0.52), width=0.65)

    def _table(self, node, left):
        head, body = node["children"]
        header = head["children"]
        if not 1 <= len(header) <= 12:
            raise ValueError("Use up to 12 table columns.")
        title = self._row(header, left, True)
        if not body["children"]:
            self._space(title[1])
            top = self.y
            self._draw_row(header, left, title)
        for i, node in enumerate(body["children"]):
            row = node["children"]
            layout = self._row(row, left, False)
            if not i or self.y + layout[1] > _BOTTOM:
                if i:
                    self._grid(left, top, len(header))
                self._space(title[1] + layout[1])
                top = self.y
                self._draw_row(header, left, title)
            self._draw_row(row, left, layout)
        self._grid(left, top, len(header))
        self.y += 10

    def blocks(self, nodes, left=_LEFT, prefix=""):
        for node in nodes:
            guard(self.cancel)
            kind = node["type"]
            if kind == "blank_line":
                continue
            if prefix and kind not in ("paragraph", "block_text", "heading"):
                raise ValueError("Start each list item with text.")
            if kind == "list":
                attrs = node["attrs"]
                for i, item in enumerate(node["children"], attrs.get("start", 1)):
                    self.blocks(
                        item["children"], left + 14, f"{i}. " if attrs["ordered"] else "\u2022 "
                    )
                continue
            if kind == "block_quote":
                self._space(17)
                start = self.y
                index = len(self.doc)
                self.blocks(node["children"], left + 20)
                if index == len(self.doc) and self.y > start:
                    self.shape.draw_line((left + 5, start), (left + 5, self.y - 4))
                    self.shape.finish(color=_BLUE, width=2)
                continue
            if kind == "table":
                self._table(node, left)
                continue
            if kind == "thematic_break":
                self._space(14)
                self.shape.draw_line((left, self.y + 5), (_RIGHT, self.y + 5))
                self.shape.finish(color=_BLUE, width=1)
                self.y += 14
                continue
            if kind == "block_code":
                size = 10
                spans = [(node["raw"].removesuffix("\n"), Style(code=True))]
            elif kind in ("paragraph", "block_text", "heading"):
                heading = kind == "heading"
                size = (24, 18, 16, 14, 13, 12)[node["attrs"]["level"] - 1] if heading else 11
                spans = [(prefix, Style()), *_inline(node["children"], Style(bold=heading))]
                prefix = ""
            else:
                raise ValueError("Remove HTML and unsupported Markdown blocks.")
            height = size * 1.5
            for line in self._wrap(spans, size, _RIGHT - left):
                self._space(height)
                self._line(line, left, self.y + size * 1.1, size)
                self.y += height
            self.y += 4 if kind == "block_text" else 9

    def render(self, nodes):
        self.blocks(nodes)
        self._finish()
        if not any("".join(lines).strip() for lines, _ in self.contents):
            raise ValueError("Choose Markdown containing readable text.")
        return self.contents


def _verify(page, expected):
    lines, links = expected
    actual = page.get_text(flags=pdf.TEXTFLAGS_TEXT)
    if actual.replace("\n", "") != "".join(lines):
        raise ValueError("Could not verify the saved Markdown characters.")
    if [link.get("uri") for link in page.get_links()] != links:
        raise ValueError("Could not verify the saved Markdown links.")


def create_markdown(final, source, cancel, progress):
    if not isinstance(source, (str, Path)) or Path(source).suffix.lower() != ".md":
        raise ValueError("Choose a local Markdown (.md) file.")
    with read_local(Path(source).absolute()) as stream:
        raw = stream.read(_LIMIT + 1)
        nodes = _parse(raw, cancel)

        def confirm():
            guard(cancel)
            stream.seek(0)
            if stream.read(_LIMIT + 1) != raw:
                raise ValueError("The Markdown file changed during import.")
            guard(cancel)

        with publish(final, verify=confirm) as stage:
            with pdf.open() as doc:
                expected = Layout(doc, cancel).render(nodes)
                count = len(expected)
                progress(0, count + 1)
                guard(cancel)
                doc.save(stage, garbage=1, deflate=True)
            progress(1, count + 1)
            with pdf.open(stage) as doc:
                if not doc.is_pdf or doc.is_repaired or len(doc) != count:
                    raise ValueError("Could not verify the Markdown page count.")
                for i, page in enumerate(doc):
                    guard(cancel)
                    _verify(page, expected[i])
                    progress(i + 2, count + 1)
    return dict(path=str(final), count=count)
