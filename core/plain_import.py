"""Lay out UTF-8 text on searchable pages, retaining explicit page boundaries."""

import json
import re
from hashlib import sha256
from pathlib import Path
from unicodedata import bidirectional, category, normalize
from uuid import uuid4

import pymupdf as pdf

from .creation import MAX_PAGES
from .engine import guard
from .storage import publish
from .workspace_store import read_local

_LIMIT = 4 * 1024**2
_WIDTH, _HEIGHT = 595, 842
_MARGIN, _FIRST, _STEP = 44, 56, 16
_SIZE = 11
_CAPACITY = (_HEIGHT - _FIRST - _MARGIN - 4) // _STEP + 1
_AVAILABLE = _WIDTH - 2 * _MARGIN


def _wrap(line, advances, cancel):
    """Fit measured glyph advances, keeping indentation and splitting long tokens."""
    if not line:
        yield ""
        return
    start = 0
    while start < len(line):
        guard(cancel)
        end = last = start
        width = 0
        while end < len(line):
            char = line[end]
            width += advances[char]
            if width > _AVAILABLE:
                break
            end += 1
            if char == " ":
                last = end
        if end == start:
            raise ValueError("A character cannot fit within the page.")
        if end < len(line) and last > start and line[start:last].strip():
            end = last
        yield line[start:end]
        start = end


def _layout(raw, cancel):
    if len(raw) > _LIMIT:
        raise ValueError("Choose a UTF-8 text file up to 4 MiB.")
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        raise ValueError("Save the text in UTF-8 before importing.") from None
    if text.count("\f") >= MAX_PAGES or text.count("\n") > MAX_PAGES * _CAPACITY:
        raise ValueError("Create at most 1,000 pages at a time.")
    fonts = {"Mono": pdf.Font("cour")}
    advances = {"Mono": {}, "Fallback": {}}
    pages = []
    section_starts = set()
    for section in text.split("\f"):
        if len(pages) >= MAX_PAGES:
            raise ValueError("Create at most 1,000 pages at a time.")
        section_starts.add(len(pages))
        pages.append([])
        # A final newline terminates its line. Do not invent a new sheet
        # when the last available baseline ends in a newline.
        originals = section.removesuffix("\n").split("\n")
        for index, original in enumerate(originals):
            guard(cancel)
            if len(original) > 100_000:
                raise ValueError("Split lines longer than 100,000 characters.")
            marks = 0
            for i, c in enumerate(original):
                if not i % 1024:
                    guard(cancel)
                marks = marks + 1 if category(c).startswith("M") else 0
                if marks > 32:
                    raise ValueError("Too many consecutive combining marks.")
            line = normalize("NFC", original).expandtabs(4)
            name = "Mono"
            for i, c in enumerate(line):
                if i % 1024 == 0:
                    guard(cancel)
                if (
                    not c.isprintable()
                    or bidirectional(c) in {"R", "AL", "AN"}
                    or category(c).startswith("M")
                ):
                    raise ValueError("Unsupported control, combining mark or text direction.")
                if c not in advances["Mono"]:
                    font = fonts["Mono"]
                    advances["Mono"][c] = (
                        _SIZE * font.glyph_advance(ord(c)) if font.has_glyph(ord(c)) else 0
                    )
                if not advances["Mono"][c]:
                    name = "Fallback"
            if name == "Fallback":
                if name not in fonts:
                    fonts[name] = pdf.Font("china-s")
                font = fonts[name]
                for i, c in enumerate(line):
                    if not i % 1024:
                        guard(cancel)
                    if c not in advances[name]:
                        if not font.has_glyph(ord(c)):
                            raise ValueError("The available fonts cannot represent all characters.")
                        advances[name][c] = _SIZE * font.glyph_advance(ord(c))
                        if advances[name][c] <= 0:
                            raise ValueError("Unsupported character spacing.")
            for part in _wrap(line, advances[name], cancel):
                if len(pages[-1]) == _CAPACITY:
                    if len(pages) >= MAX_PAGES:
                        raise ValueError("Create at most 1,000 pages at a time.")
                    pages.append([])
                pages[-1].append((name, part, "W"))
            # W joins a wrapped baseline to the next, H ends a source line,
            # and T denotes an unterminated final line (including empty pages).
            mode = "H" if index + 1 < len(originals) or section.endswith("\n") else "T"
            pages[-1][-1] = (name, part, mode)
    return pages, fonts, section_starts


def _draw(page, lines, fonts, cancel):
    for name in sorted({name for name, text, _ in lines if text}):
        page.insert_font(fontname=name, fontbuffer=fonts[name].buffer)
    shape = page.new_shape()
    for i, (name, text, _) in enumerate(lines):
        guard(cancel)
        if (
            text
            and shape.insert_text(
                (_MARGIN, _FIRST + i * _STEP),
                text,
                fontname=name,
                fontsize=_SIZE,
                color=(0.08, 0.14, 0.19),
            )
            != 1
        ):
            raise ValueError("Could not fit the complete line on the page.")
    shape.commit()


def _fingerprint(prefix, index, count, rows):
    # Detect stale hints after edits. No second copy of the text in the PDF.
    data = json.dumps([prefix, index, count, rows], ensure_ascii=True, separators=(",", ":"))
    return sha256(data.encode("ascii")).hexdigest()


def _hint(lines, index, count, group, starts):
    modes = "".join(mode for _, _, mode in lines)
    prefix = f"{group}.{int(index in starts)}.{modes}"
    rows = [text for _, text, _ in lines]
    return prefix + "." + _fingerprint(prefix, index, count, rows)


def _read_rows(page, textpage, modes, cancel):
    rows = [""] * len(modes)
    previous = -1
    for block in textpage.extractDICT()["blocks"]:
        for line in block.get("lines", ()):
            guard(cancel)
            spans = line["spans"]
            if not spans or line["dir"] != (1, 0):
                return None
            y = spans[0]["origin"][1]
            index = round((y - _FIRST) / _STEP)
            rect = pdf.Rect(line["bbox"])
            if (
                not previous < index < len(rows)
                or abs(y - (_FIRST + index * _STEP)) > 0.02
                or abs(rect.x0 - _MARGIN) > 0.1
                or rect.x1 > _WIDTH - _MARGIN + 0.5
                or rect not in page.rect
                or any(abs(span["size"] - _SIZE) > 0.01 for span in spans)
            ):
                return None
            rows[index] = "".join(span["text"] for span in spans)
            previous = index
    if any(mode == "W" and not value for mode, value in zip(modes, rows, strict=True)):
        return None
    return rows


def plain_text(page, textpage, cancel):
    """Restore breaks only from matching clipped glyphs at original positions."""
    kind, hint = page.parent.xref_get_key(page.xref, "AstraTextV1")
    if kind != "string" or len(hint) > 160:
        return None
    match = re.fullmatch(r"([a-f0-9]{32})\.([01])\.([HW]*[HWT])\.([a-f0-9]{64})", hint)
    if not match or page.rotation or page.rect != pdf.Rect(0, 0, _WIDTH, _HEIGHT):
        return None
    group, explicit, modes, expected = match.groups()
    if len(modes) > _CAPACITY:
        return None
    rows = _read_rows(page, textpage, modes, cancel)
    if (
        rows is None
        or _fingerprint(hint.rsplit(".", 1)[0], page.number, len(page.parent), rows) != expected
    ):
        return None
    text = "".join(
        value + ("\n" if mode == "H" else "") for value, mode in zip(rows, modes, strict=True)
    )
    return text, group, explicit == "1"


def _verify(page, lines, group, starts, cancel):
    textpage = page.get_textpage(flags=pdf.TEXTFLAGS_TEXT)
    expected = "".join(value + ("\n" if mode == "H" else "") for _, value, mode in lines)
    if plain_text(page, textpage, cancel) != (expected, group, page.number in starts):
        raise ValueError("Could not verify the saved characters and line positions.")


def create_text(final, source, cancel, progress):
    if not isinstance(source, (str, Path)) or Path(source).suffix.lower() != ".txt":
        raise ValueError("Choose a local UTF-8 text file.")
    with read_local(Path(source).absolute()) as stream:
        raw = stream.read(_LIMIT + 1)
        pages, fonts, starts = _layout(raw, cancel)
        group = uuid4().hex
        count = len(pages)
        progress(0, 2 * count)

        def confirm():
            guard(cancel)
            stream.seek(0)
            if stream.read(_LIMIT + 1) != raw:
                raise ValueError("The text file changed during import.")
            guard(cancel)

        with publish(final, verify=confirm) as stage:
            with pdf.open() as doc:
                for i, lines in enumerate(pages, 1):
                    guard(cancel)
                    page = doc.new_page(width=_WIDTH, height=_HEIGHT)
                    _draw(page, lines, fonts, cancel)
                    hint = _hint(lines, i - 1, count, group, starts)
                    doc.xref_set_key(page.xref, "AstraTextV1", f"({hint})")
                    progress(i, 2 * count)
                guard(cancel)
                doc.save(stage, garbage=1, deflate=True)
            with pdf.open(stage) as doc:
                if not doc.is_pdf or doc.is_repaired or len(doc) != count:
                    raise ValueError("Could not verify the text page count.")
                for i, (page, lines) in enumerate(zip(doc, pages, strict=True), 1):
                    guard(cancel)
                    _verify(page, lines, group, starts, cancel)
                    progress(count + i, 2 * count)
    return dict(path=str(final), count=count)
