"""Stream visible page text to Markdown with GitHub-style ruled tables."""

import re
from functools import cache, partial
from hashlib import sha256
from itertools import groupby
from time import monotonic

import pymupdf as pdf

from .engine import guard
from .word_layout import Picture, Table, layout

_STYLE = pdf.TEXT_FONT_BOLD | pdf.TEXT_FONT_ITALIC
_ORDERED = re.compile(r"^([1-9][0-9]{0,8})([.)]) +(?=\S)")
_BOUNDARY = re.compile(r"[.,;!?]*(?:\s|$)")
_ESCAPE = str.maketrans({c: "\\" + c for c in "\\`*_~|[]<>#!&@"})
_URL = re.compile(
    r"https?://[a-z0-9][a-z0-9.-]*(?::\d{1,5})?(?:[/?#][\w~.,;:/?#!$%&=+@-]*)?",
    re.ASCII | re.IGNORECASE,
)
_UNSAFE = re.compile(r"[\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def _text(span):
    value = span["text"]
    if _UNSAFE.search(value):
        raise ValueError("Control characters prevent reliable Markdown export.")
    return value


def _inline_writer(page):
    @cache
    def links():
        # The link rectangle may corroborate a printed span's boundaries.
        # Never substitute a destination for the text visible on the page.
        index = {}
        for link in page.get_links():
            if link["kind"] == pdf.LINK_URI:
                rect = link["from"] * page.derotation_matrix
                index.setdefault(link.get("uri"), []).append(rect)
        return index

    return partial(_inline, links=links)


def _addresses(spans, links):
    # Work in native spans before merging styles. A trailing space may have
    # been inserted by prose reflow in the middle of a wrapped address.
    text = "".join(_text(s) for s in spans)
    found = {}
    start = 0
    for span in spans:
        raw = span["text"]
        end = len(raw.rstrip())
        for match in re.finditer(r"\S+", raw):
            url = match[0]
            offset = start + match.start()
            if (offset and not text[offset - 1].isspace()) or not _URL.fullmatch(url):
                continue
            if match.end() < end and url[-1] not in ".,;!?":
                found[offset] = url
            elif url == raw.strip() and _BOUNDARY.match(text, offset + len(url)):
                x0, _, x1, _ = span["bbox"]
                y = span["origin"][1]
                if any(
                    abs(box.x0 - x0) < 0.5 and abs(box.x1 - x1) < 0.5 and box.y0 < y < box.y1
                    for box in links().get(url, ())
                ):
                    found[offset] = url
        start += len(raw)
    return found


def _literal(text, start, addresses):
    pieces = []
    for match in re.finditer(r"\S+", text):
        word = match[0]
        url = addresses.get(start + match.start())
        if url:
            pieces.append(f"<{url}>" + word[len(url) :].translate(_ESCAPE))
        else:
            pieces.append(word.translate(_ESCAPE).replace("://", r"\://"))
    return " ".join(pieces)


def _inline(spans, heading=False, *, links):
    mask = pdf.TEXT_FONT_ITALIC if heading else _STYLE
    out = []
    addresses = _addresses(spans, links)
    start = 0
    for flags, group in groupby(spans, key=lambda span: span["flags"] & mask):
        raw = "".join(span["text"] for span in group)
        if raw[:1].isspace():
            out.append(" ")
        if raw.strip():
            marker = ("**" if flags & pdf.TEXT_FONT_BOLD else "") + (
                "*" if flags & pdf.TEXT_FONT_ITALIC else ""
            )
            out.append(marker + _literal(raw, start, addresses) + marker)
            if raw[-1].isspace():
                out.append(" ")
        start += len(raw)
    return "".join(out).strip()


def _lines(item):
    # The prose layout joins nearby baselines. Separate them again in code
    # and table cells, leaving small offsets such as superscripts in line.
    line = []
    for span in item.spans:
        if line and span["origin"][1] - line[0]["origin"][1] > line[0]["size"] * 0.65:
            yield line
            line = []
        line.append(span)
    if line:
        yield line


def _code(item):
    lines = ["".join(_text(span) for span in line).rstrip() for line in _lines(item)]
    body = "\n".join(lines)
    longest = max((len(m[0]) for m in re.finditer(r"`+", body)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{body}\n{fence}"


def _paragraphs(item, inline):
    if (
        not item.bullet
        and not item.heading
        and all(span["flags"] & pdf.TEXT_FONT_MONOSPACED for span in item.spans)
    ):
        yield _code(item)
    elif item.bullet:
        yield "- " + _plain(inline(item.spans))
    elif item.heading:
        yield "#" * item.heading + " " + inline(item.spans, True)
    else:
        # A single prose block may contain multiple numbered baselines.
        spans = []
        for line in _lines(item):
            if spans and _ORDERED.match("".join(s["text"] for s in line).lstrip()):
                yield inline(spans)
                spans = []
            spans.extend(line)
        if spans:
            yield inline(spans)


def _plain(text):
    # Do not turn a separator or a signed value into a thematic break,
    # setext heading, YAML preamble or a new list.
    if text.startswith(("-", "+", "=")):
        return "\\" + text
    return re.sub(r"^([0-9]{1,9})([.)])(?=\s|$)", r"\1\\\2", text)


def _cell(cell, inline):
    for paragraph in cell:
        for index, spans in enumerate(_lines(paragraph)):
            prefix = "- " if not index and paragraph.bullet else ""
            yield prefix + inline(spans)


def _table(table, cancel, inline):
    for n, row in enumerate(table.rows):
        guard(cancel)
        cells = [" ".join(_cell(cell, inline)) for cell in row]
        yield "| " + " | ".join(cells) + " |"
        if not n:
            yield "| " + " | ".join("---" for _ in row) + " |"


def _blocks(items, cancel, inline):
    for item in items:
        guard(cancel)
        if isinstance(item, Picture):
            yield "*Image omitted.*"
        elif isinstance(item, Table):
            yield "\n".join(_table(item, cancel, inline))
        elif item.bullet:
            yield from _paragraphs(item, inline)
        else:
            for text in _paragraphs(item, inline):
                yield text if _ORDERED.match(text) else _plain(text)


def _numbered(lines):
    # Markdown readers renumber lists. Only infer a list when every printed
    # marker in the run agrees with the numbering a reader would generate.
    markers = [_ORDERED.match(s) for s in lines]
    start, suffix = markers[0].groups()
    if len(lines) == 1 or any(
        m.groups() != (str(i), suffix) for i, m in enumerate(markers, int(start))
    ):
        return "\n\n".join(map(_plain, lines))
    return "\n".join(
        line[: m.end()] + _plain(line[m.end() :]) for line, m in zip(lines, markers, strict=True)
    )


def _page(items, cancel, inline):
    previous_bullet = False
    written = False
    for ordered, group in groupby(
        _blocks(items, cancel, inline), lambda s: bool(_ORDERED.match(s))
    ):
        if ordered:
            group = [_numbered(list(group))]
        for text in group:
            bullet = text.startswith("- ")
            if written:
                yield "\n" if bullet and previous_bullet else "\n\n"
            yield text
            previous_bullet = bullet
            written = True


def write_markdown(doc, temp, first, last, cancel, progress):
    """Borrow a seekable binary stream for a zero-based, end-exclusive page range."""
    guard(cancel)
    expected = sha256()

    def emit(chunk):
        data = chunk.encode("utf-8")
        if temp.write(data) != len(data):
            raise OSError("Could not write the complete Markdown document.")
        expected.update(data)

    has_text = written = False
    deadline = 0
    for index in range(first, last):
        guard(cancel)
        try:
            page = doc[index]
            items, found = layout(page, cancel)
            has_text |= found
            if items:
                if written:
                    emit("\n\n---\n\n")
                for chunk in _page(items, cancel, _inline_writer(page)):
                    emit(chunk)
                written = True
            if any(isinstance(item, Picture) for item in items):
                pdf.TOOLS.store_shrink(100)
        except ValueError as error:
            reason = str(error).replace("Word", "Markdown")
            raise ValueError(f"Page {index + 1}. {reason}") from error
        if index + 1 == last or monotonic() >= deadline:
            progress(index + 1 - first, last - first)
            deadline = monotonic() + 0.08
    guard(cancel)
    if not has_text:
        raise ValueError("No visible text found. Choose pages with visible text.")
    emit("\n")
    temp.flush()
    temp.seek(0)
    actual = sha256()
    while chunk := temp.read(256 * 1024):
        guard(cancel)
        actual.update(chunk)
    if actual.digest() != expected.digest():
        raise ValueError("Markdown verification failed.")
    guard(cancel)
