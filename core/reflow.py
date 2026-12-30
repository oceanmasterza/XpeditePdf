"""Rewrap whole, aligned PDF text operands without moving adjacent content."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256

import pymupdf as pdf

from . import text_stream as stream
from . import typography as text
from .page_objects import page_text, paint_log

m = pdf.mupdf


def rows(rects):
    """Group physical word boxes after undoing the display rotation."""
    groups = []
    for rect in sorted(rects, key=lambda r: (r[1], r[0])):
        if not groups or rect[1] - groups[-1][0][1] >= 1:
            groups.append([])
        groups[-1].append(rect)
    return groups


def _origin(line):
    return line.chars[line.first][1][2]


@dataclass
class Paragraph:
    lines: list[text.Selection]
    box: pdf.Rect
    width: int

    @property
    def original(self):
        return " ".join(line.text for line in self.lines)

    def info(self):
        data = self.lines[0].info()
        data.update(text=self.original, reflow=True, lines=len(self.lines))
        return data

    def fingerprint(self):
        # Bind the journal to the exact input lines, including layout and styling.
        digest = sha256()
        for line in self.lines:
            digest.update(
                repr(
                    (
                        _origin(line),
                        line.text,
                        line.size,
                        line.mapping.face,
                        line.color,
                        line.operand.state.name,
                        line.operand.data,
                    )
                ).encode()
            )
        return digest.hexdigest()


def _check_space(page, paragraph):
    """An empty end of a short row is not necessarily free space."""
    first, last = paragraph.lines[0], paragraph.lines[-1]
    box = paragraph.box
    area = box * page.rotation_matrix
    if any(link["from"].intersects(area) for link in page.get_links()):
        raise ValueError("Paragraph reflow could cover a link.")
    if any(w.rect.intersects(box) for w in page.widgets()):
        raise ValueError("Paragraph reflow could cover a form.")
    for annot in page.annots():
        if annot.rect.intersects(box):
            raise ValueError("Paragraph reflow could cover an annotation.")
    selected = {run["seqno"] for run, _ in first.chars[first.first : last.last]}
    for seq, (kind, bounds) in enumerate(paint_log(page)):
        if seq in selected or not box.intersects(bounds):
            continue
        if kind in ("fill-text", "stroke-text", "ignore-text"):
            raise ValueError("Ink from other text could overlap the paragraph.")
        raise ValueError("Paragraph reflow could overlap artwork. Select unobstructed lines.")
    for i, (_, char) in enumerate(first.chars):
        if not first.first <= i < last.last and box.intersects(char[3]):
            raise ValueError("Other text crosses this paragraph.")


def inspect(page, groups, cancel):
    if len(groups) < 2:
        raise ValueError("Select at least two whole lines.")
    lines = text.select_lines(page, groups, cancel)
    first = lines[0]
    x, y = _origin(first)
    leading = _origin(lines[1])[1] - y
    if not 1.05 * first.size <= leading <= 2.25 * first.size:
        raise ValueError("Select consecutive lines with regular line spacing.")
    width = 0
    box = pdf.Rect(first.box)
    for i, line in enumerate(lines):
        stream.guard(cancel)
        start, baseline = _origin(line)
        operand = line.operand
        if (
            operand.offset != line.first
            or operand.offset + len(operand.data) != line.last
            or line.mapping.encode(line.text) != operand.data
        ):
            raise ValueError("Select complete lines, each in one uninterrupted text run.")
        if (
            line.spacing
            or line.mapping.substitute
            or line.mapping.embedded
            or line.mapping != first.mapping
            or line.size != first.size
            or line.color != first.color
            or abs(start - x) > 0.035
            or abs(baseline - (y + i * leading)) > 0.05
        ):
            raise ValueError(
                "Use left-aligned lines in one standard PDF font, size, ink and spacing."
            )
        # A word can consist of one or more characters. Check the measured
        # placement against actual glyph advances before using that same map.
        distance = 0
        for j, code in enumerate(operand.data):
            actual = line.chars[line.first + j][1][2][0]
            if abs(actual - (start + distance * line.size / 1000)) > 0.035:
                raise ValueError("Inconsistent glyph positions in this paragraph.")
            distance += line.mapping.widths[code]
        if abs(line.box.width - distance * line.size / 1000) > 0.05:
            raise ValueError("Cannot verify the line width.")
        width = max(width, distance)
        box |= line.box
    paragraph = Paragraph(lines, box, width)
    _check_space(page, paragraph)
    return paragraph


def prepare(page, op, groups, cancel):
    paragraph = inspect(page, groups, cancel)
    op.update(
        format_version=3,
        box=list(paragraph.box),
        source_text=paragraph.fingerprint(),
        appearance=None,
    )


def wrap(paragraph, value, cancel):
    """Greedy whole-word fitting, measured in integer thousandths of an em."""
    if (
        not isinstance(value, str)
        or not value
        or not value.isprintable()
        or value != " ".join(value.split())
    ):
        raise ValueError("Use a single paragraph with one space between words.")
    if value == paragraph.original:
        raise ValueError("Change the paragraph before previewing.")
    font = paragraph.lines[0].mapping
    space = font.advance(font.encode(" "))
    result = []
    words = []
    used = 0
    for word in value.split(" "):
        stream.guard(cancel)
        data = font.encode(word)
        if not font.face.startswith("Courier") and set(data) & {0xAF, 0xB1, 0xB5, 0xB7, 0xF7}:
            raise ValueError("Viewers disagree about the width of a character in this edit.")
        width = font.advance(data)
        if width > paragraph.width:
            raise ValueError("One word is wider than the paragraph. Shorten it to fit.")
        if words and used + space + width > paragraph.width:
            result.append(" ".join(words))
            if len(result) >= len(paragraph.lines):
                raise ValueError(
                    "The paragraph needs more lines. Shorten it to fit the selected area."
                )
            words = []
            used = 0
        used += (space if words else 0) + width
        words.append(word)
    result.append(" ".join(words))
    return result


def _replacement(doc, slots, blank, cancel):
    for slot, edits in slots.items():
        stream.guard(cancel)
        source = doc.xref_stream(edits[0][0].stream)
        last = 0
        pieces = []
        for operand, data in edits:
            if not last <= operand.start < operand.stop <= len(source):
                raise ValueError("Unexpected overlap in the paragraph's PDF instructions.")
            pieces.extend((source[last : operand.start], text._hex(b"" if blank else data)))
            if not operand.array:
                pieces.append(b" Tj")
            last = operand.stop
        pieces.append(source[last:])
        yield slot, b"".join(pieces)


def _rewrite(doc, page, paragraph, values, cancel):
    # Copy the page's Contents container and allocate a new stream for each
    # affected occurrence. Other pages may refer to both container and stream.
    slots = defaultdict(list)
    for line, value in zip(paragraph.lines, values, strict=True):
        slots[line.operand.slot].append((line.operand, line.mapping.encode(value)))
    native = pdf._as_pdf_document(doc)
    owner = m.pdf_lookup_page_obj(native, page.number)
    source = m.pdf_dict_gets(owner, "Contents")
    result = m.pdf_copy_array(source) if m.pdf_is_array(source) else None
    refs = {}
    for slot, raw in _replacement(doc, slots, True, cancel):
        ref = m.pdf_add_stream(native, pdf.JM_BufferFromBytes(raw), m.pdf_new_dict(native, 1), 0)
        refs[slot] = m.pdf_to_num(ref)
        if result is None:
            result = ref
        else:
            m.pdf_array_put(result, slot, ref)
    m.pdf_dict_puts(owner, "Contents", result)
    page = doc.reload_page(page)
    blank = _signatures(page, paragraph, cancel)
    for slot, raw in _replacement(doc, slots, False, cancel):
        doc.update_stream(refs[slot], raw, compress=True)
    return doc.reload_page(page), blank


def _signatures(page, paragraph, cancel):
    signatures = []
    for line in paragraph.lines:
        stream.guard(cancel)
        box = pdf.Rect(line.box)
        box.x1 = paragraph.box.x1
        # Use a central strip so glyphs on the preceding or following line
        # cannot make an empty row appear to have ink.
        y = _origin(line)[1]
        box.y0 = y - 0.7 * line.size
        box.y1 = y + 0.05 * line.size
        signatures.append((text._signature(page, box), text._signature(page, line.box | box)))
    return signatures


def _verify(page, paragraph, values, cancel):
    before = paragraph.lines[0].chars
    after = text._chars(page)
    start, end = paragraph.lines[0].first, paragraph.lines[-1].last
    if len(after) != len(before) - (end - start) + sum(map(len, values)):
        raise ValueError("The number of neighbouring characters changed.")
    other = after[:start] + after[start + sum(map(len, values)) :]
    for (a, ca), (b, cb) in zip(before[:start] + before[end:], other, strict=True):
        if (
            ca[:2] != cb[:2]
            or any(a[k] != b[k] for k in ("font", "size", "color", "opacity", "type"))
            or any(abs(x - y) > 0.035 for x, y in zip(ca[2], cb[2], strict=True))
        ):
            raise ValueError("The paragraph would move or change adjacent text.")
    pos = start
    for line, value in zip(paragraph.lines, values, strict=True):
        stream.guard(cancel)
        x, y = _origin(line)
        for c, code in zip(value, line.mapping.encode(value), strict=True):
            run, ch = after[pos]
            if (
                ch[0] != ord(c)
                or not ch[1]
                or run["font"] != line.mapping.face
                or run["color"] != line.color
                or abs(run["size"] - line.size) > 0.01
                or abs(ch[2][0] - x) > 0.035
                or abs(ch[2][1] - y) > 0.035
            ):
                raise ValueError("Cannot verify the paragraph's font, ink and glyph positions.")
            pos += 1
            x += line.mapping.widths[code] * line.size / 1000
    first = paragraph.lines[0]
    text.check_ink(page, paragraph.box, first.mapping.face, first.size, after[start:pos], other)
    words = [
        w
        for w in page_text(page, "words", sort=True)
        if paragraph.box.contains(((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))
    ]
    if [w[4] for w in words] != " ".join(values).split():
        raise ValueError("The new paragraph would not extract as the intended words.")
    return [[*list(pdf.Rect(w[:4]) * page.rotation_matrix), *w[4:]] for w in words]


def apply(doc, page, op, cancel):
    if op.get("spacing") is not None or op.get("allow_substitute", False) is not False:
        raise ValueError("Paragraph edits use the original font and spacing.")
    paragraph = inspect(page, rows(op["rects"]), cancel)
    if op["source_text"] != paragraph.fingerprint() or op["box"] != list(paragraph.box):
        raise ValueError("The original text or paragraph appearance changed.")
    lines = wrap(paragraph, op["value"], cancel)
    first = paragraph.lines[0]
    style = dict(
        font=first.mapping.face,
        size=first.size,
        spacing=0,
        lines=len(lines),
        breaks=list(map(len, lines)),
    )
    if op["appearance"] is not None and op["appearance"] != style:
        raise ValueError("Paragraph layout changed since the edit was prepared.")
    values = lines + [""] * (len(paragraph.lines) - len(lines))
    original = _signatures(page, paragraph, cancel)
    page, blank = _rewrite(doc, page, paragraph, values, cancel)
    final = _signatures(page, paragraph, cancel)
    for line, value, old, empty, new in zip(
        paragraph.lines, values, original, blank, final, strict=True
    ):
        if old[0] == empty[0] or (new[0] == empty[0]) != (not value):
            raise ValueError("Cannot verify visible ink in this paragraph.")
        if line.text != value and old == new:
            raise ValueError("Cannot verify the changed paragraph lines.")
    selection = _verify(page, paragraph, values, cancel)
    stream.guard(cancel)
    if op["appearance"] is None:
        op.update(appearance=style, selection=selection)
