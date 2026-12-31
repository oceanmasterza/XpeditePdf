"""Rewrap whole, aligned PDF text operands without moving adjacent content."""

import re
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256

import pymupdf as pdf

from . import text_stream as stream
from . import typography as text
from .page_objects import page_text, paint_log

m = pdf.mupdf
ALIGNMENTS = {"left": 0, "center": 0.5, "right": 1}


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
    width: float
    alignment: str
    links: tuple = ()
    anchors: tuple = ()

    @property
    def original(self):
        return " ".join(line.text for line in self.lines)

    @property
    def leading(self):
        return _origin(self.lines[1])[1] - _origin(self.lines[0])[1]

    def info(self):
        data = self.lines[0].info()
        data.update(
            text=self.original,
            reflow=True,
            lines=len(self.lines),
            alignment=self.alignment,
            leading=self.leading,
        )
        if self.anchors:
            instructions = [
                f"The link to page {link[2] + 1:,} follows '{anchor[0]}'."
                for link, anchor in zip(self.links, self.anchors, strict=True)
            ]
            reminder = (
                "Keep that text exactly once."
                if len(instructions) == 1
                else "Keep each linked passage exactly once."
            )
            data["note"] = " ".join([data["note"], *instructions, reminder]).strip()
        elif self.links:
            target = self.links[0][2] + 1
            data["note"] = (
                f"{data['note']} The link to page {target:,} keeps its original clickable area."
            ).strip()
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
        for link in self.links:
            digest.update(repr(link).encode())
        return digest.hexdigest()


def _paragraph_links(page, box, cancel):
    """Identify editable local hotspots touching the frame."""
    area = box * page.rotation_matrix
    listed = page.get_links()
    hits = [item["from"] for item in listed if item["from"].intersects(area)]
    count = sum(kind == pdf.PDF_ANNOT_LINK for _, kind, _ in page.annot_xrefs())
    if not hits and count == len(listed):
        return ()
    from .edit_link import inspect as inspect_links

    _, _, _, _, links, blocked, token = inspect_links(page.parent, page.number, cancel)
    if not hits and not any(area.intersects(r) for r in blocked + [item["rect"] for item in links]):
        return ()
    candidates = [item for item in links if area.intersects(item["rect"])]
    if (
        not hits
        or sorted(map(tuple, hits)) != sorted(tuple(item["rect"]) for item in candidates)
        or any(area.intersects(other) for other in blocked)
    ):
        raise ValueError("Cannot verify the internal paragraph links.")
    result = []
    for item in candidates:
        rect = pdf.Rect(item["rect"])
        if any(rect.intersects(other) for other in blocked) or any(
            rect.intersects(other["rect"]) for other in links if other is not item
        ):
            raise ValueError("Paragraph links must not overlap.")
        link = tuple(rect), token, item["target"]
        result.append(link if rect.contains(area) else (*link, item["slot"]))
    return tuple(result)


def _linked_span(phrase, value):
    # Also count punctuated and overlapping occurrences as ambiguous.
    pattern = re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)")
    match = pattern.search(value)
    if (
        not match
        or pattern.search(value, match.start() + 1)
        or (match.start() and value[match.start() - 1] != " ")
        or (match.end() < len(value) and value[match.end()] != " ")
    ):
        raise ValueError(f"Keep the linked text '{phrase}' exactly once.")
    start = value.count(" ", 0, match.start())
    return slice(start, start + phrase.count(" ") + 1)


def _link_anchors(page, paragraph, links, cancel):
    rotation = page.rotation_matrix
    frame = paragraph.box * rotation
    words = [(word, pdf.Rect(word[:4]) * rotation) for word in page_text(page, "words", sort=True)]
    anchors = []
    for link in links:
        stream.guard(cancel)
        anchors.append(_link_anchor(frame, words, paragraph.original, link, rotation))
    return tuple(anchors)


def _link_anchor(frame, words, original, link, rotation):
    rect = pdf.Rect(link[0])
    hits = []
    for word, bounds in words:
        if rect.intersects(bounds):
            if (
                not (rect + (-0.01, -0.01, 0.01, 0.01)).contains(bounds)
                or not frame.contains((bounds.tl + bounds.br) / 2)
                or (hits and abs(word[1] - hits[0][1]) > 0.035)
            ):
                raise ValueError("The link must cover complete words on one paragraph line.")
            hits.append(word)
    if not hits:
        raise ValueError("A partial paragraph link must cover text.")
    phrase = " ".join(w[4] for w in hits)
    _linked_span(phrase, original)
    bounds = pdf.Rect(hits[0][:4]) | pdf.Rect(hits[-1][:4])
    return phrase, tuple(bounds * rotation)


def _move_links(page, paragraph, words, cancel):
    from .edit_link import move_group

    value = " ".join(w[4] for w in words)
    changes = {}
    for link, (phrase, original) in zip(paragraph.links, paragraph.anchors, strict=True):
        stream.guard(cancel)
        span = _linked_span(phrase, value)
        matches = words[span]
        old, _, _, slot = link
        bounds = pdf.Rect(matches[0][:4]) | pdf.Rect(matches[-1][:4])
        area = bounds + (pdf.Rect(old) - pdf.Rect(original))
        if any(area.intersects(w[:4]) for w in words[: span.start] + words[span.stop :]):
            raise ValueError("The moved link would cover another word.")
        if area != pdf.Rect(old):
            changes[slot] = list(area)
    if not changes:
        return
    doc, index = page.parent, page.number
    move_group(doc, index, paragraph.links[0][1], changes, cancel)
    page = doc.reload_page(page)
    updated = _paragraph_links(page, paragraph.box, cancel)
    if len(updated) != len(paragraph.links):
        raise ValueError("Cannot verify the moved links.")
    anchors = _link_anchors(page, paragraph, updated, cancel)
    for old, new, anchor, moved in zip(
        paragraph.links, updated, paragraph.anchors, anchors, strict=True
    ):
        if old[2:] != new[2:] or moved[0] != anchor[0]:
            raise ValueError("Cannot verify the linked text or destination.")


def _check_space(page, paragraph):
    """An empty end of a short row is not necessarily free space."""
    first, last = paragraph.lines[0], paragraph.lines[-1]
    box = paragraph.box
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


def _advance(font, data):
    # Embedded Widths may be fractional. Preserve the author's precision for
    # line breaks and alignment, even when a renderer rounds each glyph.
    if font.declared is not None:
        return sum(font.declared[b] for b in data)
    return font.advance(data)


def inspect(page, groups, cancel):
    if len(groups) < 2:
        raise ValueError("Select at least two whole lines.")
    lines = text.select_lines(page, groups, cancel, defer_links=True)
    first = lines[0]
    _, y = _origin(first)
    leading = _origin(lines[1])[1] - y
    if not 1.05 * first.size <= leading <= 2.25 * first.size:
        raise ValueError("Select consecutive lines with regular line spacing.")
    widths = []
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
            or (line.mapping.embedded and operand.state.name != first.operand.state.name)
            or line.mapping != first.mapping
            or line.size != first.size
            or line.color != first.color
            or abs(baseline - (y + i * leading)) > 0.05
        ):
            raise ValueError("Use one supported PDF font, size, ink and spacing.")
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
        widths.append(_advance(line.mapping, operand.data))
        box |= line.box
    # Test one shared axis against the measured glyph origins. The widest
    # line defines the editable region even if the original frame was wider.
    axes = []
    for name, fraction in ALIGNMENTS.items():
        anchors = [
            _origin(line)[0] + width * first.size * fraction / 1000
            for line, width in zip(lines, widths, strict=True)
        ]
        if all(abs(v - anchors[0]) <= 0.035 for v in anchors):
            axes.append(name)
    if "left" in axes:
        # Equal-width rows have no distinguishable alignment. Retain the
        # historical left default and replay behaviour for those journals.
        alignment = "left"
    elif len(axes) == 1:
        alignment = axes[0]
    else:
        raise ValueError("Select lines with a common left edge, center or right edge.")
    paragraph = Paragraph(lines, box, max(widths), alignment, _paragraph_links(page, box, cancel))
    if paragraph.links and len(paragraph.links[0]) == 4:
        paragraph.anchors = _link_anchors(page, paragraph, paragraph.links, cancel)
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


def _check_widths(font, data):
    if (
        not font.embedded
        and not font.face.startswith("Courier")
        and set(data) & {0xAF, 0xB1, 0xB5, 0xB7, 0xF7}
    ):
        raise ValueError("Viewers disagree about the width of a character in this edit.")


def wrap(paragraph, value, cancel):
    """Greedy whole-word fitting, measured in thousandths of an em."""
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
    space = _advance(font, font.encode(" "))
    result = []
    words = []
    used = 0
    units = value.split(" ")
    # Compute spans before folding phrases, then replace from right to left.
    spans = []
    for phrase, _ in paragraph.anchors:
        span = _linked_span(phrase, value)
        spans.append((span.start, span.stop, phrase))
    boundary = len(units)
    for start, stop, phrase in sorted(spans, reverse=True):
        if stop > boundary:
            raise ValueError("Linked phrases must not overlap.")
        units[start:stop] = [phrase]
        boundary = start
    for word in units:
        stream.guard(cancel)
        data = font.encode(word)
        _check_widths(font, data)
        width = _advance(font, data)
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


def _offset(paragraph, line, data, alignment):
    # TJ distances are thousandths of an em, independent of page rotation.
    if not data:
        return 0
    # TJ positioning is relative to the current operand, which may already
    # include a previous edit. Only move by the difference in offsets.
    old = paragraph.width - _advance(line.mapping, line.operand.data)
    new = paragraph.width - _advance(line.mapping, data)
    return new * ALIGNMENTS[alignment] - old * ALIGNMENTS[paragraph.alignment]


# For a complete standalone line, set the horizontal origin directly. Repeated
# relative TJ shifts can round differently across viewers at pixel boundaries.
_LINE = re.compile(
    rb"(?:\A|[\r\n])[ \t]*BT[ \t]+1[ \t]+0[ \t]+0[ \t]+1[ \t]+"
    rb"([+-]?[0-9.]{1,32})[ \t]+[+-]?[0-9.]{1,32}[ \t]+Tm[ \t]*\Z"
)
_END = re.compile(rb"[ \t\r\n]+(?:T\*[ \t\r\n]+)?ET(?=[ \t\r\n]|$)")


def _replacement(doc, slots, blank, cancel):
    for slot, edits in slots.items():
        stream.guard(cancel)
        source = doc.xref_stream(edits[0][0].stream)
        last = 0
        pieces = []
        for operand, data, offset, rise in edits:
            if not last <= operand.start < operand.stop <= len(source):
                raise ValueError("Unexpected overlap in the paragraph's PDF instructions.")
            prefix = source[last : operand.start]
            if offset and not blank and not operand.array and _END.match(source, operand.stop):
                matrix = _LINE.search(prefix)
                if matrix:
                    x = float(matrix[1]) + offset * operand.state.size / 1000
                    prefix = prefix[: matrix.start(1)] + text._number(x) + prefix[matrix.end(1) :]
                    offset = 0
            pieces.append(prefix)
            chunk = text._hex(b"" if blank else data)
            if offset and not blank:
                # Restore the text cursor after positioning this row. Other
                # array elements and subsequent operators keep their origins.
                chunk = b" ".join((text._number(-offset), chunk, text._number(offset)))
                if operand.array:
                    # In [0(text)0] the delimiters used to separate numbers.
                    chunk = b" " + chunk + b" "
                else:
                    chunk = b"[" + chunk + b"] TJ"
            elif not operand.array:
                chunk += b" Tj"
            if rise and not blank:
                # Local text rise leaves the line matrix and subsequent T*
                # operations intact. Restore the incoming value even inside TJ.
                previous = operand.state.rise
                up = b" " + text._number(previous + rise) + b" Ts "
                restore = b" " + text._number(previous) + b" Ts "
                if operand.array:
                    chunk = b"] TJ " + up + b"[" + chunk + b"] TJ" + restore + b"["
                else:
                    chunk = up + chunk + restore
            pieces.append(chunk)
            last = operand.stop
        pieces.append(source[last:])
        yield slot, b"".join(pieces)


def _rewrite(doc, page, paragraph, values, alignment, moves, cancel):
    # Copy the page's Contents container and allocate a new stream for each
    # affected occurrence. Other pages may refer to both container and stream.
    slots = defaultdict(list)
    for line, value, move in zip(paragraph.lines, values, moves, strict=True):
        data = line.mapping.encode(value)
        if line.mapping.embedded and any(
            abs(c[2][1] - _origin(line)[1]) <= 0.035 for _, c in line.chars[line.last :]
        ):
            line.mapping.check_displacement(line.operand.data, data, line.size, 1)
        offset = _offset(paragraph, line, data, alignment)
        rise = -move * line.operand.state.size / line.size
        slots[line.operand.slot].append((line.operand, data, offset, rise))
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
    moved_blank = _signatures(page, paragraph, cancel, moves) if any(moves) else blank
    for slot, raw in _replacement(doc, slots, False, cancel):
        doc.update_stream(refs[slot], raw, compress=True)
    return doc.reload_page(page), blank, moved_blank


def _signatures(page, paragraph, cancel, moves=None):
    signatures = []
    for index, line in enumerate(paragraph.lines):
        stream.guard(cancel)
        box = pdf.Rect(line.box)
        box.x0 = paragraph.box.x0
        box.x1 = paragraph.box.x1
        # Use a central strip so glyphs on the preceding or following line
        # cannot make an empty row appear to have ink.
        y = _origin(line)[1] + (moves[index] if moves else 0)
        box.y0 = y - 0.7 * line.size
        box.y1 = y + 0.05 * line.size
        signatures.append((text._signature(page, box), text._signature(page, line.box | box)))
    return signatures


def _verify(page, paragraph, values, alignment, moves, cancel):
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
    for line, value, move in zip(paragraph.lines, values, moves, strict=True):
        stream.guard(cancel)
        x, y = _origin(line)
        y += move
        data = line.mapping.encode(value)
        x += _offset(paragraph, line, data, alignment) * line.size / 1000
        for c, code in zip(value, data, strict=True):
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
    if _paragraph_links(page, paragraph.box, cancel) != paragraph.links:
        raise ValueError("The paragraph link changed during reflow.")
    text.check_ink(
        page,
        paragraph.box,
        first.mapping.face,
        first.size,
        after[start:pos],
        other,
        embedded=first.operand.state.name if first.mapping.embedded else None,
        link_area=pdf.Rect(paragraph.links[0][0])
        if paragraph.links and not paragraph.anchors
        else None,
    )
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
    alignment = op.get("alignment", paragraph.alignment)
    if alignment not in ("left", "center", "right"):
        raise ValueError("Choose left, center or right alignment.")
    leading = op.get("leading")
    if "leading" in op and (
        type(leading) not in (int, float)
        or not 1.05 * paragraph.lines[0].size <= leading <= 2.25 * paragraph.lines[0].size
    ):
        raise ValueError("Use a line height between 105% and 225% of the font size.")
    changed_height = leading is not None and leading != paragraph.leading
    if changed_height and abs(leading - paragraph.leading) < 0.001:
        raise ValueError("Change the line height by at least 0.001 pt.")
    styled = changed_height or alignment != paragraph.alignment
    if styled and op["value"] == paragraph.original:
        # A style-only edit must retain the author's original breaks.
        for line in paragraph.lines:
            _check_widths(line.mapping, line.operand.data)
        lines = [line.text for line in paragraph.lines]
        if not changed_height and not any(
            _offset(paragraph, line, line.operand.data, alignment) for line in paragraph.lines
        ):
            raise ValueError("The selected lines already fill the paragraph width.")
    else:
        lines = wrap(paragraph, op["value"], cancel)
    first = paragraph.lines[0]
    style = dict(
        font=first.mapping.face,
        size=first.size,
        spacing=0,
        lines=len(lines),
        breaks=list(map(len, lines)),
    )
    moves = [0.0] * len(paragraph.lines)
    if leading is not None:
        if len(lines) < 2:
            raise ValueError("Line height requires at least two output lines.")
        baseline = _origin(first)[1]
        for i, line in enumerate(paragraph.lines[: len(lines)]):
            moves[i] = baseline + i * leading - _origin(line)[1]
        bottom = paragraph.lines[len(lines) - 1].box.y1 + moves[len(lines) - 1]
        extension = max(0, bottom - paragraph.box.y1)
        paragraph.box.y1 += extension
        if not page.rect.contains(paragraph.box * page.rotation_matrix):
            raise ValueError("The new line height would extend beyond the page.")
        if extension and _paragraph_links(page, paragraph.box, cancel) != paragraph.links:
            raise ValueError("Paragraph reflow could change a link.")
        _check_space(page, paragraph)
        style.update(leading=leading, extension=extension)
    if paragraph.anchors:
        style["word_link"] = True
    if alignment != "left" or paragraph.alignment != "left":
        style["alignment"] = alignment
    if op["appearance"] is not None and op["appearance"] != style:
        raise ValueError("Paragraph layout changed since the edit was prepared.")
    values = lines + [""] * (len(paragraph.lines) - len(lines))
    original = _signatures(page, paragraph, cancel)
    page, blank, moved_blank = _rewrite(doc, page, paragraph, values, alignment, moves, cancel)
    final = _signatures(page, paragraph, cancel, moves)
    # A taller paragraph can put a kept row into the space of a removed
    # row. Check the exact surviving glyphs below, including their baselines.
    for line, value, old, empty, target, new, move in zip(
        paragraph.lines, values, original, blank, moved_blank, final, moves, strict=True
    ):
        if (
            old[0] == empty[0]
            or (value and new[0] == target[0])
            or (not value and not changed_height and new[0] != empty[0])
        ):
            raise ValueError("Cannot verify visible ink in this paragraph.")
        shifted = _offset(paragraph, line, line.mapping.encode(value), alignment)
        if value and (line.text != value or shifted) and old == new and not move:
            raise ValueError("Cannot verify the changed paragraph lines.")
    selection = _verify(page, paragraph, values, alignment, moves, cancel)
    if paragraph.anchors:
        _move_links(page, paragraph, selection, cancel)
    stream.guard(cancel)
    if op["appearance"] is None:
        op.update(appearance=style, selection=selection)
