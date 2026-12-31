"""Inspect, fit, preview and commit one verified replacement in reading order."""

from dataclasses import dataclass
from hashlib import sha256
from math import isfinite

import pymupdf as pdf

from . import text_stream as stream
from .page_objects import detach_text_resources, page_resources, page_text, paint_log, text_trace

m = pdf.mupdf


@dataclass
class Selection:
    box: pdf.Rect
    first: int
    last: int
    text: str
    chars: list
    operand: stream.Operand
    mapping: stream.Mapping
    size: float
    color: tuple

    @property
    def spacing(self):
        state = self.operand.state
        return state.spacing * (self.size / state.size)

    @property
    def kerning(self):
        return [[i, round(delta * self.size / 1000, 8)] for i, delta in self.operand.pairs]

    def info(self):
        return dict(
            text=self.text,
            font=self.chars[self.first][0]["font"],
            replacement_font=self.mapping.face,
            size=self.size,
            spacing=self.spacing,
            **({"kerning": self.kerning} if self.operand.pairs else {}),
            color=self.color,
            warning="The original font is not embedded. This word may look different in other viewers."
            if self.mapping.substitute
            else "",
            note="Only characters available in this embedded font can be used."
            if self.mapping.embedded
            else "",
        )


def _inspect_boxes(page, rects, *, paragraph_words=None, defer_links=False):
    boxes = [pdf.Rect(r) for r in rects]
    if not boxes or not all(
        r.is_valid
        and not r.is_empty
        and not r.is_infinite
        and abs(r.y0 - boxes[0].y0) < 1
        and abs(r.y1 - boxes[0].y1) < 1
        for r in boxes
    ):
        raise ValueError("Select words from one horizontal line in a single font size.")
    if next(page.annots(types=[pdf.PDF_ANNOT_REDACT]), None) is not None:
        raise ValueError("Editing could affect pending redactions on this page.")
    if page.parent.xref_get_key(page.xref, "UserUnit")[0] != "null":
        raise ValueError("Custom page units are unsupported.")
    box = pdf.Rect(boxes[0])
    for r in boxes[1:]:
        box |= r
    visible = box * page.rotation_matrix
    if not (page.rect + (-0.05, -0.05, 0.05, 0.05)).contains(visible):
        raise ValueError("The selection extends outside the page crop.")
    if not defer_links and any(link["from"].intersects(visible) for link in page.get_links()):
        raise ValueError("This selection overlaps a link.")
    # Allow tiny round-trip error from page rotation, but reject stale selections.
    if paragraph_words is None:
        candidates = [
            w for w in page_text(page, "words", sort=True) if box.intersects(pdf.Rect(w[:4]))
        ]
    else:
        # Adjacent typographic boxes can overlap even when ink does not.
        candidates = [
            w
            for w in paragraph_words
            if box.y0 <= (w[1] + w[3]) / 2 <= box.y1 and w[0] < box.x1 and w[2] > box.x0
        ]
    if len(candidates) != len(boxes):
        raise ValueError("The selection overlaps other text or crosses a gap.")
    for r, w in zip(
        sorted(boxes, key=lambda b: b.x0), sorted(candidates, key=lambda w: w[0]), strict=True
    ):
        if max(abs(a - b) for a, b in zip(r, w[:4], strict=True)) >= 0.05:
            raise ValueError("Cannot uniquely identify all selected words.")
    return box, " ".join(w[4] for w in sorted(candidates, key=lambda w: w[0]))


def _chars(page):
    return [(span, char) for span in text_trace(page) for char in span["chars"]]


def select(page, rects, cancel):
    stream.guard(cancel)
    return select_lines(page, [rects], cancel)[0]


def select_lines(page, groups, cancel, *, defer_links=False):
    """Resolve all lines together, sharing glyphs, native geometry and PDF parsing."""
    stream.guard(cancel)
    words = page_text(page, "words", sort=True) if len(groups) > 1 else None
    boxes = [
        _inspect_boxes(page, row, paragraph_words=words, defer_links=defer_links) for row in groups
    ]
    chars = _chars(page)
    painting = paint_log(page)
    ranges = []
    for box, text in boxes:
        stream.guard(cancel)
        first, last = _interval(box, text, chars, painting, words is not None)
        if ranges and ranges[-1][1] != first:
            raise ValueError("Select consecutive lines in the PDF's reading order.")
        ranges.append((first, last))
    operands = stream.locate_many(page, ranges, len(chars), cancel)
    # Resolve each font resource once. A subset character already painted on
    # one selected line may move to another line using that same resource.
    codes = {}
    for (operand, resource), (first, _) in zip(operands, ranges, strict=True):
        key = resource, chars[first][0]["font"]
        codes.setdefault(key, set()).update(operand.data)
    fonts = {
        (resource, face): stream.mapping(page, used, resource, face)
        for (resource, face), used in codes.items()
    }
    return [
        _resolve(
            page, box, text, chars, first, last, operand, fonts[resource, chars[first][0]["font"]]
        )
        for (box, text), (first, last), (operand, resource) in zip(
            boxes, ranges, operands, strict=True
        )
    ]


def _interval(box, text, chars, painting, paragraph):
    indices = []
    left, top, right, bottom = box
    for i, (span, char) in enumerate(chars):
        if chr(char[0]).isspace():
            continue
        # Text trace supplies page-space bounds. Avoid constructing a Rect for
        # every unrelated glyph on every row. Keep boundary contacts on the
        # exact geometry path below, including the single-line overlap guard.
        x0, y0, x1, y1 = char[3]
        if y1 < top or y0 > bottom or x1 < left or x0 > right:
            continue
        glyph = pdf.Rect(char[3])
        if not box.intersects(glyph):
            continue
        if not box.contains((glyph.tl + glyph.br) * 0.5):
            # Tiny floating-point contacts with the adjoining character are harmless.
            if not paragraph and (box & glyph).width > 0.05 and (box & glyph).height > 0.05:
                raise ValueError("Selection overlaps another character.")
            continue
        indices.append(i)
    if not indices:
        raise ValueError("Choose visible text.")
    first, last = indices[0], indices[-1] + 1
    if "".join(chr(c[0]) for _, c in chars[first:last]).split() != text.split():
        raise ValueError("The selected characters overlap or cannot be isolated.")
    base = chars[first][0]
    ink = box & pdf.Rect(painting[base["seqno"]][1])
    for kind, bounds in painting[base["seqno"] + 1 :]:
        if kind in {"fill-path", "fill-image", "fill-shade", "stroke-path"} and ink.intersects(
            bounds
        ):
            raise ValueError("The selection may be covered by other page content.")
    for run, char in chars[first:last]:
        if (
            run["dir"] != (1, 0)
            or run["wmode"]
            or run["type"] != 0
            or run["opacity"] != 1
            or run["layer"]
        ):
            raise ValueError(
                "Choose opaque horizontal text without layers, outlines or hidden characters."
            )
        if (
            any(run[k] != base[k] for k in ("font", "size", "color"))
            or abs(char[2][1] - chars[first][1][2][1]) > 0.01
        ):
            raise ValueError("Select text with a single font, colour and baseline.")
    return first, last


def _resolve(page, box, text, chars, first, last, operand, font):
    if set(page.parent.xref_get_keys(operand.stream)) - {"Length", "Filter", "DecodeParms"}:
        raise ValueError("This text stream has metadata or unsupported properties.")
    base = chars[first][0]
    # Verify that the bytes and actual displayed characters agree. This also
    # rules out custom mappings silently substituting another glyph.
    fragment = chars[operand.offset : operand.offset + len(operand.data)]
    if font.encode("".join(chr(c[0]) for _, c in fragment)) != operand.data:
        raise ValueError("The selected font mapping cannot be verified.")
    if font.substitute:
        for code, (_, c) in zip(operand.data, fragment, strict=True):
            if abs(pdf.Rect(c[3]).width - base["size"] * font.widths[code] / 1000) > 0.02:
                raise ValueError("Cannot verify the original font widths for substitution.")
    for edge, step in ((first, -1), (last - 1, 1)):
        n = edge + step
        if (
            operand.offset <= n < operand.offset + len(operand.data)
            and not chr(chars[n][1][0]).isspace()
        ):
            raise ValueError("Select a complete word away from the page crop.")
    selection = Selection(box, first, last, text, chars, operand, font, base["size"], base["color"])
    if operand.pairs:
        for i, amount in _pairs(text, selection.kerning, selection.size, selection.spacing):
            left = chars[first + i - 1][1]
            right = chars[first + i][1]
            width = (
                font.widths[operand.data[first + i - 1 - operand.offset]] * selection.size / 1000
            )
            if abs(right[2][0] - left[2][0] - width - selection.spacing - amount) > 0.035:
                raise ValueError("Cannot verify the original pair kerning.")
    return selection


@dataclass(frozen=True)
class Fit:
    data: bytes
    old: float
    new: float
    factor: float
    size: float
    spacing: float
    kerning: tuple = ()


def _pairs(value, kerning, size, spacing):
    if kerning is None:
        return ()
    if not isinstance(kerning, list) or not 0 < len(kerning) < len(value):
        raise ValueError("Choose adjacent letters for kerning.")
    result = []
    previous = 0
    for pair in kerning:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Invalid kerning pair.")
        index, amount = pair
        if (
            type(index) is not int
            or not previous < index < len(value)
            or " " in value[index - 1 : index + 1]
        ):
            raise ValueError("Choose consecutive characters within a word for kerning.")
        if (
            not stream.valid_spacing(amount, size)
            or not amount
            or not stream.valid_spacing(amount + spacing, size)
        ):
            raise ValueError(
                "Keep each pair adjustment and combined spacing within 6% of the font size."
            )
        result.append((index, amount))
        previous = index
    return tuple(result)


def fit(selection, value, consent, spacing, kerning=None):
    if selection.mapping.substitute and consent is not True:
        raise ValueError("Confirm the proposed substitute font before editing.")
    if (
        not isinstance(value, str)
        or not value.strip()
        or not value.isprintable()
        or value != value.strip()
    ):
        raise ValueError("Enter a single line of printable text without outer spaces.")
    if spacing is None:
        spacing = selection.spacing
    if not stream.valid_spacing(spacing, selection.size):
        raise ValueError("Use character spacing within 6% of the original font size.")
    pairs = _pairs(value, kerning, selection.size, spacing)
    if (
        (kerning or []) == selection.kerning
        and value == selection.text
        and abs(spacing - selection.spacing) < 1e-6
    ):
        raise ValueError("Change the text or character spacing.")
    data = selection.mapping.encode(value)
    old = selection.operand.data
    left = selection.first - selection.operand.offset
    right = selection.last - selection.operand.offset
    # MuPDF and PDFium disagree about the default widths of these five
    # WinAnsi glyphs. A TJ adjustment would shift the suffix in one viewer.
    if (
        not selection.mapping.embedded
        and not selection.mapping.face.startswith("Courier")
        and any(b in {0xAF, 0xB1, 0xB5, 0xB7, 0xF7} for b in old[left:right] + data)
    ):
        raise ValueError("Viewers disagree about the width of a character in this edit.")
    original = selection.mapping.advance(old[left:right]) + sum(
        delta for _, delta in selection.operand.pairs
    )
    requested = selection.mapping.advance(data)
    if not requested or not original:
        raise ValueError("The font does not give a usable character width.")
    # Work in thousandths of the original em. Tc applies after every
    # character, including the last one, independently of the font size.
    original += (right - left) * selection.spacing * 1000 / selection.size
    extra = (len(data) * spacing + sum(amount for _, amount in pairs)) * 1000 / selection.size
    factor = min(1.0, (original - extra) / requested)
    size = selection.size * factor
    if not isfinite(size) or size < 5 or factor < 0.6:
        raise ValueError("Replacement would be too small. Shorten it or select a wider range.")
    if not stream.valid_spacing(spacing, size):
        raise ValueError("Reduce character spacing to within 6% of the fitted font size.")
    if pairs:
        _pairs(value, kerning, size, spacing)
    gaps = dict(pairs)
    if any(
        selection.mapping.widths[byte] * size / 1000 + spacing + gaps.get(i, 0) <= 0
        for i, byte in enumerate(data, 1)
    ):
        raise ValueError("Character spacing would reverse the text direction.")
    if selection.mapping.embedded:
        baseline = selection.chars[selection.first][1][2][1]
        if any(abs(c[2][1] - baseline) <= 0.035 for _, c in selection.chars[selection.last :]):
            selection.mapping.check_displacement(old[left:right], data, selection.size, factor)
    return Fit(data, original, requested + extra, factor, size, spacing, pairs)


def prepare(page, op, cancel):
    # Bind to the live selection. Parse content and resolve font metrics once
    # on the independent candidate, revalidating these on every later replay.
    stream.guard(cancel)
    from . import reflow

    groups = reflow.rows(op["rects"])
    if len(groups) > 1:
        if "kerning" in op:
            raise ValueError("Select one line for pair kerning.")
        return reflow.prepare(page, op, groups, cancel)
    if "alignment" in op or "leading" in op:
        raise ValueError("Select complete paragraph lines to change alignment or line height.")
    box, text = _inspect_boxes(page, op["rects"])
    op.update(
        format_version=2,
        box=list(box),
        source_text=sha256(text.encode("utf-8")).hexdigest(),
        appearance=None,
    )


def _hex(data):
    return b"<" + data.hex().encode("ascii") + b">"


def _number(value):
    return (f"{value:.8f}".rstrip("0").rstrip(".") or "0").encode("ascii")


def _kerned(prefix, fitted, suffix=b""):
    # TJ moves in thousandths of the active em, opposite to positive spacing.
    data = fitted.data
    last = 0
    parts = []
    for index, amount in fitted.kerning:
        parts.extend((_hex(prefix + data[last:index]), _number(-amount * 1000 / fitted.size)))
        prefix = b""
        last = index
    parts.append(_hex(prefix + data[last:] + suffix))
    return b" ".join(parts)


def _chunk(selected, fitted, blank, alternate):
    op = selected.operand
    old, new, factor = fitted.old, fitted.new, fitted.factor
    change_spacing = selected.spacing != fitted.spacing
    prefix = op.data[: selected.first - op.offset]
    suffix = op.data[selected.last - op.offset :]
    if blank:
        # Preserve the advance while making only the target disappear.
        piece = _hex(prefix) + b" " + _number(-old) + b" " + _hex(suffix)
    elif factor == 1 and not alternate and not change_spacing:
        if old == new or not suffix:
            piece = _kerned(prefix, fitted, suffix)
            if old != new:
                piece += b" " + _number(new - old)
        else:
            piece = _kerned(prefix, fitted) + b" " + _number(new - old) + b" " + _hex(suffix)
    else:
        # A Tf change only around the replacement preserves the character
        # proportions. Restore the original size before drawing the suffix.
        font = b"/" + op.state.name.encode("ascii") + b" "
        set_spacing = reset_spacing = b""
        if change_spacing:
            set_spacing = _number(fitted.spacing * op.state.size / selected.size) + b" Tc "
            reset_spacing = _number(op.state.spacing) + b" Tc "
        # A trailing empty string after a TJ adjustment can swallow the
        # movement in PDFium. Keep empty arrays empty.
        piece = (
            (_hex(prefix) if prefix else b"")
            + b"] TJ "
            + set_spacing
            + (alternate or font)
            + _number(op.state.size * factor)
            + b" Tf ["
            + _kerned(b"", fitted)
            + b"] TJ "
            + reset_spacing
            + font
            + _number(op.state.size)
            + b" Tf ["
            + (_number(new - old) + b" " if factor == 1 and old != new else b"")
            + (_hex(suffix) if suffix else b"")
        )
    return piece if op.array else b"[" + piece + b"] TJ"


def _signature(page, box, max_scale=3):
    area = box * page.rotation_matrix & page.rect
    if area.is_empty:
        raise ValueError("The text is outside the visible page.")
    scale = min(max_scale, 2048 / max(area.width, area.height))
    pix = page.get_pixmap(clip=area, matrix=pdf.Matrix(scale, scale), alpha=False)
    return sha256(pix.samples_mv).digest()


def _check_leading(rows):
    """Compare neighbouring painted rows, including accents and descenders."""
    previous = []
    for row in rows.values():
        if previous and max(r.y1 for r in previous) > min(r.y0 for r in row):
            points = sorted(previous, key=lambda r: r.x0)
            first = 0
            for glyph in sorted(row, key=lambda r: r.x0):
                while first < len(points) and points[first].x1 <= glyph.x0:
                    first += 1
                i = first
                while i < len(points) and points[i].x0 < glyph.x1:
                    if glyph.intersects(points[i]):
                        raise ValueError(
                            "Letters on adjacent lines could overlap. Try another wording."
                        )
                    i += 1
        previous = row


def _embedded_bounds(page, resource, chars):
    """Measure the actual painted glyph IDs, including subset-specific encodings."""
    _, resources = page_resources(page)
    obj = m.pdf_dict_gets(m.pdf_dict_gets(resources, "Font"), resource)
    native = pdf._as_pdf_document(page.parent)
    fd = m.ll_pdf_load_font(native.m_internal, None, obj.m_internal)
    try:
        bounds = {}
        for _, char in chars:
            gid = char[1]
            if char[0] == 32 or gid in bounds:
                continue
            raw = m.ll_fz_bound_glyph(fd.font, gid, m.fz_identity)
            rect = pdf.Rect(raw.x0, raw.y0, raw.x1, raw.y1)
            if rect.is_empty or rect.is_infinite or not all(map(isfinite, rect)):
                raise ValueError("Cannot measure the embedded glyph.")
            bounds[gid] = rect
        return bounds
    finally:
        m.ll_pdf_drop_font(fd)


def check_ink(page, box, face, size, chars, others, *, link_area=None, embedded=None):
    """Check actual glyph extents beyond nominal advances, e.g. italic f."""
    from .page_objects import line_art, stroke_boxes

    font = None if embedded else pdf.Font(fontname=face)
    bounds = _embedded_bounds(page, embedded, chars) if embedded else {}
    protruding = []
    nominal = box + (-0.01, -0.01, 0.01, 0.01)
    rows = {}
    for span, char in chars:
        if char[0] == 32:
            continue
        code = char[1] if embedded else char[0]
        if code not in bounds:
            bounds[code] = font.glyph_bbox(code)
        glyph = bounds[code]
        x, y = char[2]
        ink = pdf.Rect(
            x + glyph.x0 * size, y - glyph.y1 * size, x + glyph.x1 * size, y - glyph.y0 * size
        )
        rows.setdefault(y, []).append(ink)
        if link_area is not None and not link_area.contains(ink * page.rotation_matrix):
            raise ValueError("A glyph would extend outside the paragraph link.")
        if not nominal.contains(ink):
            protruding.append((ink, span["seqno"]))
    _check_leading(rows)
    if not protruding:
        return
    commands = paint_log(page)
    strokes = None
    for ink, seq in protruding:
        area = ink * page.rotation_matrix
        if not page.rect.contains(area):
            raise ValueError("A glyph extends past the visible page crop.")
        if (
            any(
                link["from"] != link_area and link["from"].intersects(area)
                for link in page.get_links()
            )
            or any(annot.rect.intersects(ink) for annot in page.annots())
            or any(widget.rect.intersects(ink) for widget in page.widgets())
        ):
            raise ValueError("A glyph could overlap an annotation, field or link.")
        if any(not chr(c[0]).isspace() and ink.intersects(c[3]) for _, c in others):
            raise ValueError("A glyph could overlap nearby text.")
        for i, (kind, rect) in enumerate(commands):
            if kind in ("fill-text", "stroke-text", "ignore-text") or not ink.intersects(rect):
                continue
            if kind == "stroke-path":
                if strokes is None:
                    strokes = stroke_boxes(line_art(page), commands, include_thin=True)
                rect = strokes.get(i, rect)
                if rect is None or not ink.intersects(rect):
                    continue
            # Preserve backgrounds behind the original and the entire new glyph.
            if (
                i < seq
                and kind in ("fill-path", "fill-image")
                and pdf.Rect(rect).contains(ink | box)
            ):
                continue
            if not box.contains(ink & pdf.Rect(rect)):
                raise ValueError("A glyph could overlap nearby artwork.")


def _verify(selected, page, value, fitted):
    after = _chars(page)
    original = selected.chars
    end = selected.first + len(value)
    if len(after) != len(original) + len(value) - (selected.last - selected.first):
        raise ValueError("The number of neighbouring characters changed.")
    replacement = after[selected.first : end]
    if "".join(chr(c[0]) for _, c in replacement) != value or any(
        c[1] == 0 or run["font"] != selected.mapping.face for run, c in replacement
    ):
        raise ValueError("The replacement did not extract at the selected position.")
    gaps = dict(fitted.kerning)
    for i, (run, char) in enumerate(replacement):
        if abs(run["size"] - fitted.size) > 0.01 or run["color"] != selected.color:
            raise ValueError("The edited font size or ink did not match the preview settings.")
        if i:
            previous = replacement[i - 1][1]
            advance = (
                selected.mapping.widths[fitted.data[i - 1]] * fitted.size / 1000 + fitted.spacing
            )
            advance += gaps.get(i, 0)
            if abs((char[2][0] - previous[2][0]) - advance) > 0.035:
                raise ValueError("Cannot verify the requested character spacing.")
    others = after[: selected.first] + after[end:]
    if not selected.mapping.embedded:
        check_ink(page, selected.box, selected.mapping.face, fitted.size, replacement, others)
    for (_, a), (_, b) in zip(
        original[: selected.first] + original[selected.last :], others, strict=True
    ):
        if a[:2] != b[:2] or any(abs(x - y) > 0.035 for x, y in zip(a[2], b[2], strict=True)):
            raise ValueError("The edit would move or change surrounding characters.")
    if any(
        abs(x - y) > 0.035
        for x, y in zip(original[selected.first][1][2], replacement[0][1][2], strict=True)
    ):
        raise ValueError("The replacement would move the baseline.")
    # Extraction can disagree with text trace, for example when a glyph
    # merges into its neighbour. Only select words that can be found again.
    words = [
        w
        for w in page_text(page, "words", sort=True)
        if selected.box.contains(((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))
    ]
    if [w[4] for w in words] != value.split():
        raise ValueError("The new text would not extract as the intended words.")
    return [[*list(pdf.Rect(w[:4]) * page.rotation_matrix), *w[4:]] for w in words]


def _local_font(page, face):
    # The face is one of the standard twelve. Keep the old named font
    # available for unselected text, even on pages sharing the dictionary.
    if face not in stream.SIMPLE:
        raise ValueError("Unsupported replacement font.")
    detach_text_resources(page)
    _, resources = page_resources(page)
    fonts = m.pdf_dict_gets(resources, "Font")
    doc = page.parent
    ref = doc.get_new_xref()
    name = f"AstraFont{ref}"
    if not m.pdf_is_null(m.pdf_dict_gets(fonts, name)):
        raise ValueError("Replacement font name already in use.")
    doc.update_object(
        ref, f"<< /Type /Font /Subtype /Type1 /BaseFont /{face} /Encoding /WinAnsiEncoding >>"
    )
    m.pdf_dict_puts(fonts, name, m.pdf_new_indirect(pdf._as_pdf_document(doc), ref, 0))
    return b"/" + name.encode("ascii") + b" "


def apply(doc, page, op, cancel):
    # Re-resolve on candidate replay. Never trust a stale stream byte offset.
    selected = select(page, op["rects"], cancel)
    if op["format_version"] == 1 and (selected.spacing or op.get("spacing") is not None):
        raise ValueError("Legacy text appearance changed since the edit was prepared.")
    if "kerning" in op and (op["format_version"] != 2 or op["kerning"] is None):
        raise ValueError("Invalid kerning edit.")
    fitted = fit(
        selected, op["value"], op.get("allow_substitute"), op.get("spacing"), op.get("kerning")
    )
    if sha256(selected.text.encode("utf-8")).hexdigest() != op["source_text"]:
        raise ValueError("Text changed since the edit was prepared.")
    style = dict(
        font=selected.mapping.face,
        original=selected.chars[selected.first][0]["font"],
        size=fitted.size,
        baseline=selected.chars[selected.first][1][2][1],
        color=list(selected.color),
    )
    if op["format_version"] == 2:
        style.update(spacing=fitted.spacing, original_spacing=selected.spacing)
    if fitted.kerning:
        style["kerning"] = [list(pair) for pair in fitted.kerning]
    if op["appearance"] is not None and op["appearance"] != style:
        raise ValueError("Text appearance changed since the edit was prepared.")

    # A quarter-point shift can round away at 3x in a hinted font. Use
    # the preview's 6x ceiling while retaining the same pixel budget.
    def signature(page):
        if fitted.kerning or selected.operand.pairs:
            return _signature(page, selected.box, 6)
        return _signature(page, selected.box)

    before = signature(page)
    operand = selected.operand
    source = doc.xref_stream(operand.stream)
    alternate = _local_font(page, selected.mapping.face) if selected.mapping.substitute else None
    owner = m.pdf_lookup_page_obj(pdf._as_pdf_document(doc), page.number)
    contents = m.pdf_dict_gets(owner, "Contents")
    # Replace a single reference, even when multiple pages refer to one shared
    # stream or share their array of content streams.
    native = pdf._as_pdf_document(doc)

    def revised(blank):
        return (
            source[: operand.start]
            + _chunk(selected, fitted, blank, alternate)
            + source[operand.stop :]
        )

    item = m.pdf_add_stream(
        native, pdf.JM_BufferFromBytes(revised(True)), m.pdf_new_dict(native, 1), 0
    )
    if m.pdf_is_array(contents):
        copied = m.pdf_copy_array(contents)
        m.pdf_array_put(copied, operand.slot, item)
    else:
        copied = item
    m.pdf_dict_puts(owner, "Contents", copied)
    page = doc.reload_page(page)
    stream.guard(cancel)
    empty = signature(page)
    if empty == before:
        raise ValueError("The selected text is hidden or has no visible ink.")
    doc.update_stream(m.pdf_to_num(item), revised(False), compress=True)
    page = doc.reload_page(page)
    selection = _verify(selected, page, op["value"], fitted)
    if signature(page) in (before, empty):
        raise ValueError("The new text has no visible effect at preview resolution.")
    stream.guard(cancel)
    if op["appearance"] is None:
        op["appearance"] = style
        op["selection"] = selection
