"""Replace complete cell runs within one ruled row, preserving native text order."""

import re
from contextlib import closing
from dataclasses import replace
from hashlib import sha256

import pymupdf as pdf

from . import table_cells
from . import typography as text
from .engine import guard
from .page_links import MAX_ANNOTS, _placement, _rect
from .page_objects import page_text
from .placements import MAX_CONTENT, content_copy
from .vectors import _raster

m = pdf.mupdf


def validate(op):
    if (
        set(op) != {"kind", "page", "token", "table", "row", "changes"}
        or op["kind"] != "table_row"
        or any(type(op[k]) is not int or op[k] < 0 for k in ("page", "table", "row"))
        or type(op["token"]) is not str
        or not re.fullmatch("[a-f0-9]{64}", op["token"])
        or type(op["changes"]) is not list
        or not 1 <= len(op["changes"]) <= 128
    ):
        raise ValueError("Select a table row and change at least one cell.")
    last = -1
    for item in op["changes"]:
        if (
            type(item) is not list
            or len(item) != 2
            or type(item[0]) is not int
            or item[0] <= last
            or type(item[1]) is not str
            or not 1 <= len(item[1]) <= 512
            or any(
                not line or not line.isprintable() or line.strip() != line
                for line in item[1].split("\n")
            )
        ):
            raise ValueError("Keep each line populated, without leading or trailing spaces.")
        last = item[0]


def inspect(page, cancel):
    if not page.parent.permissions & pdf.PDF_PERM_COPY:
        raise ValueError("Table review requires text extraction permission.")
    tables = table_cells.extract(page, cancel, geometry=True)
    if not tables:
        raise ValueError("No complete ruled text table found on this page.")
    if (
        sum(len(row) for t in tables for row in t["rows"]) > 5000
        or any(len(row) > 128 for t in tables for row in t["rows"])
        or sum(len(v) for t in tables for row in t["rows"] for v in row) > 200000
    ):
        raise ValueError("This table is too large for interactive editing.")
    token = sha256(repr((page.number, page.rotation, tables)).encode()).hexdigest()
    return tables, token


def _runs(page, words, cell, value, cancel):
    # Word boxes on consecutive baselines can overlap. Use the native block
    # and line identifiers, then require the literal extraction to agree.
    lines = {}
    for word in words:
        if pdf.Rect(word[:4]) in cell:
            lines.setdefault(tuple(word[5:7]), []).append(word[:4])
    groups = sorted(lines.values(), key=lambda line: min(w[1] for w in line))
    if not groups or not value or len(groups) != len(value.split("\n")):
        raise ValueError("Choose a populated cell with clearly separated text lines.")
    runs = text.select_lines(page, groups, cancel)
    if "\n".join(run.text for run in runs) != value or any(
        run.first != run.operand.offset
        or run.last - run.first != len(run.operand.data)
        or run.kerning
        or run.mapping.substitute
        for run in runs
    ):
        raise ValueError("Each cell line needs one complete text run in its original font.")
    return runs


def _replace(run, cell, value, *, rewind=False):
    operand = run.operand
    data = run.mapping.encode(value)
    old = run.mapping.advance(operand.data)
    new = run.mapping.advance(data)
    if not old or not new:
        raise ValueError("Cannot verify the character widths.")
    unit = run.size / 1000
    delta = (new - old) * unit + (len(data) - len(operand.data)) * run.spacing
    left, right = run.box.x0 - cell.x0, cell.x1 - run.box.x1
    # Equal margins indicate centered text. Otherwise retain the closer edge.
    anchor = 0.5 if abs(left - right) <= 0.5 else float(right < left)
    shift = -anchor * delta
    if min(left + shift, right - shift - delta) < 1:
        raise ValueError("The new value would cross a cell edge. Shorten it.")
    # Restore the text cursor after the replacement, even for a following
    # relative text operator in the same PDF text object.
    if rewind:
        delta = new * unit + len(data) * run.spacing
    piece = b" ".join(
        (text._number(-shift / unit), text._hex(data), text._number((delta + shift) / unit))
    )
    return (b" " + piece + b" " if operand.array and not rewind else b"[" + piece + b"] TJ"), shift


def _line_offset(doc, op):
    """Collapse preceding numeric TJ adjustments since the last line origin."""
    raw = doc.xref_stream(op.stream)
    before = raw[max(0, op.start - 1024) : op.start]
    origins = list(re.finditer(rb"\b(?:Tm|Td)\b", before))
    if origins:
        tail = before[origins[-1].end() :].strip()
        if op.array:
            tail += b"] TJ"
        offset = 0.0
        while tail:
            move = re.match(rb"\[([+0-9.\-\s]*)\]\s*TJ", tail)
            rise = re.match(rb"[+0-9.\-]+\s+Ts", tail)
            if move:
                offset += sum(float(n) for n in move[1].split())
                tail = tail[move.end() :].lstrip()
            elif rise:
                tail = tail[rise.end() :].lstrip()
            else:
                break
        else:
            return b"[" + text._number(offset) + b"] TJ" if offset else b""
    raise ValueError("Adding lines requires an independently positioned cell.")


def _line_step(runs):
    """Measure the baseline interval of a uniformly styled block."""
    first = runs[0]
    for run in runs:
        if (
            run.operand.state.name != first.operand.state.name
            or run.size != first.size
            or run.color != first.color
            or run.spacing
        ):
            raise ValueError("Use lines with one font, color and normal spacing.")
    step = first.size * 1.3
    if len(runs) > 1:
        step = (runs[-1].box.y0 - first.box.y0) / (len(runs) - 1)
        if step < first.size * 1.1 or any(
            abs(run.box.y0 - first.box.y0 - i * step) > 0.05 for i, run in enumerate(runs)
        ):
            raise ValueError("Choose a cell with evenly spaced lines.")
    return step


def _relayout(doc, runs, cell, lines):
    """Reuse the first run's style while preserving each original cursor advance."""
    first = runs[0]
    step = _line_step(runs)
    pieces = []
    targets = []
    shifts = []
    state = first.operand.state
    prefix = b""
    if len(lines) > 1:
        # Td starts from the line matrix, not the current text cursor. Replay
        # any leading numeric TJ adjustments from that known origin.
        prefix = _line_offset(doc, first.operand)
    previous = 0
    for i, line in enumerate(lines):
        dy = (i + (len(runs) - len(lines)) / 2) * step
        box = first.box + (0, dy, 0, dy)
        if min(box.y0 - cell.y0, cell.y1 - box.y1) < 1:
            raise ValueError("The new lines would cross a cell edge. Use fewer lines.")
        piece, shift = _replace(first, cell, line, rewind=True)
        rise = -dy * state.size / first.size
        if len(lines) == 1:
            pieces.extend(
                [text._number(state.rise + rise), b"Ts", piece, text._number(state.rise), b"Ts"]
            )
        else:
            pieces.extend([b"0", text._number(rise - previous), b"Td", prefix, piece])
            previous = rise
        targets.append(replace(first, box=box))
        shifts.append(shift)
    if len(lines) > 1:
        pieces.extend([b"0", text._number(-previous), b"Td", prefix])
    edits = []
    for i, run in enumerate(runs):
        op = run.operand
        advance = text._number(-run.mapping.advance(op.data))
        body = b" ".join(pieces if i == 0 else [])
        if op.array:
            body = b"] TJ " + body + b" [ " + advance + b" "
        else:
            body += b" [" + advance + b"] TJ"
        edits.append((op, body))
    return edits, targets, shifts


def _insert_position(run, donor, cell, line):
    data = run.mapping.encode(line)
    width = run.mapping.advance(data) * run.size / 1000 + len(data) * run.spacing
    margin = run.box.x0 - donor.x0
    trailing = donor.x1 - run.box.x1
    if abs(margin - trailing) <= 0.5:
        margin = (cell.width - width) / 2
    elif trailing < margin:
        margin = cell.width - width - trailing
    if width <= 0 or min(margin, cell.width - margin - width) < 1:
        raise ValueError("The new value would cross a cell edge. Shorten it.")
    return data, cell.x0 + margin - run.box.x0


def _insert(page, words, grid, source, col, value, cancel, budget):
    # Use an independent text object so one paint operation never spans
    # a rule. Keep the original text object intact, including its cursor.
    right = next((i for i in range(col + 1, len(source)) if source[i]), None)
    left = next((i for i in range(col - 1, -1, -1) if source[i]), None)
    ref = right if right is not None else left
    if ref is None:
        raise ValueError("An empty cell needs a populated neighbor in the same row.")
    donor = pdf.Rect(grid[ref])
    cell = pdf.Rect(grid[col])
    runs = _runs(page, words, donor, source[ref], cancel)
    # Insert outside the complete neighboring block in both reading directions.
    run = runs[0] if right is not None else runs[-1]
    step = _line_step(runs) if len(runs) > 1 else run.size * 1.3
    for line_run in runs:
        line_run.chars = []
        if len(runs) > 1:
            _, delta = _insert_position(run, donor, donor, line_run.text)
            if abs(run.box.x0 + delta - line_run.box.x0) > 0.5:
                raise ValueError("Choose a neighboring cell with consistently aligned lines.")
    operand = run.operand
    raw = page.parent.xref_stream(operand.stream)
    start = None
    strings = 0
    ops = []
    for kind, operator, begin, end in text.stream._tokens(raw, cancel):
        if kind == m.PDF_TOK_STRING:
            strings += 1
        if kind != m.PDF_TOK_KEYWORD:
            continue
        if operator == b"BT":
            start = begin
            matrix_end = None
            strings = 0
            ops = []
        elif operator == b"ET":
            if start is not None and start < operand.start < operand.stop <= end:
                break
            start = None
        elif start is not None:
            ops.append(operator)
            if not strings and operator in (b"Tm", b"Td"):
                matrix_end = end
    else:
        raise ValueError("Cannot isolate a neighboring text object.")
    # A previously expanded block can contain several lines within one BT/ET.
    # Copy only the positioning before the first string, never earlier text.
    if strings > 1:
        if strings != len(runs) or not all(
            item.operand.slot == operand.slot and start < item.operand.start < end for item in runs
        ):
            raise ValueError("Cannot isolate the neighboring cell's text.")
        run = runs[0]
        operand = run.operand
    if (
        matrix_end is None
        or not ops
        or ops[0] != b"Tm"
        or any(op not in (b"Td", b"Tj", b"TJ", b"T*") for op in ops[1:])
    ):
        raise ValueError("Choose an empty cell next to a separately positioned value.")
    center = (runs[0].box.y0 + runs[-1].box.y0) / 2 - run.box.y0
    unit = run.size / 1000
    pos, index = (start, runs[0].first) if right is not None else (end, runs[-1].last)
    insertion = replace(operand, start=pos, stop=pos)
    pieces, targets, shifts = [], [], []
    lines = value.split("\n")
    # A neighbor's matrix can include lengthy comments or array adjustments.
    # Bound the repeated bytes across the entire row before copying them.
    if (operand.start - start) * len(lines) > budget:
        raise ValueError("The neighboring text instructions are too large to reuse.")
    for i, line in enumerate(lines):
        guard(cancel)
        dy = center + (i - (len(lines) - 1) / 2) * step
        box = run.box + (0, dy, 0, dy)
        if (len(lines) > 1 or len(runs) > 1) and min(box.y0 - cell.y0, cell.y1 - box.y1) < 1:
            raise ValueError("The new lines would cross a cell edge. Use fewer lines.")
        data, shift = _insert_position(run, donor, cell, line)
        # Apply the line offset before any existing horizontal TJ adjustments.
        move = b" 0 " + text._number(-dy * operand.state.size / run.size) + b" Td " if dy else b""
        pieces.append(
            b"\nq "
            + raw[start:matrix_end]
            + move
            + raw[matrix_end : operand.start]
            + (b" " if operand.array else b"[")
            + text._number(-shift / unit)
            + b" "
            + text._hex(data)
            + b"] TJ ET Q\n"
        )
        targets.append(replace(run, box=box, first=index, last=index, operand=insertion))
        shifts.append(shift)
    return targets, b"".join(pieces), shifts


def apply(doc, page, op, cancel):
    validate(op)
    tables, token = inspect(page, cancel)
    t, r = op["table"], op["row"]
    if (
        token != op["token"]
        or t >= len(tables)
        or r >= len(tables[t]["rows"])
        or op["changes"][-1][0] >= len(tables[t]["rows"][r])
    ):
        raise ValueError("The table changed. Review the row again.")
    row = tables[t]["rows"][r]
    source = row.copy()
    words = page_text(page, "words")
    slots = {}
    checks = []
    changed_cells = []
    original = text._chars(page)
    expected = [chr(c[0]) for _, c in original]
    origins = [c[2] for _, c in original]
    native = pdf._as_pdf_document(doc)
    owner = m.pdf_lookup_page_obj(native, page.number)
    entries = m.pdf_dict_gets(owner, "Annots")
    if (entries.m_internal and not m.pdf_is_array(entries)) or m.pdf_array_len(
        entries
    ) > MAX_ANNOTS:
        raise ValueError("Cannot verify this page's annotations.")
    annotations = []
    if m.pdf_array_len(entries):
        _, matrix, _ = _placement(owner)
        for i in range(m.pdf_array_len(entries)):
            mark = m.pdf_array_get(entries, i)
            annotations.append(_rect(m.pdf_dict_gets(mark, "Rect")) * matrix)
    remaining = MAX_CONTENT
    for col, value in op["changes"]:
        guard(cancel)
        cell = pdf.Rect(tables[t]["grid"][r][col])
        if any(area.intersects(cell * page.rotation_matrix) for area in annotations):
            raise ValueError("The selected cell overlaps a link or annotation.")
        if not source[col]:
            targets, piece, shifts = _insert(
                page, words, tables[t]["grid"][r], source, col, value, cancel, remaining
            )
            remaining -= len(piece)
            if remaining < 0:
                raise ValueError("The inserted row text is too large.")
            run = targets[0]
            slots.setdefault(run.operand.slot, []).append((run.operand, piece))
            checks.append((run, value.replace("\n", ""), col))
            changed_cells.append((targets, cell, value, shifts))
            row[col] = value
            continue
        runs = _runs(page, words, cell, row[col], cancel)
        lines = value.split("\n")
        if len(runs) != len(lines):
            for run in runs:
                run.chars = []
            edits, targets, shifts = _relayout(doc, runs, cell, lines)
            for operand, piece in edits:
                slots.setdefault(operand.slot, []).append((operand, piece))
            checks.append((replace(runs[0], last=runs[-1].last), "".join(lines), col))
            changed_cells.append((targets, cell, value, shifts))
            row[col] = value
            continue
        if row[col] == value:
            raise ValueError("Choose a different cell value.")
        shifts = []
        for run, line in zip(runs, lines, strict=True):
            # Do not retain a page-sized glyph list for every column.
            run.chars = []
            if run.text == line:
                shifts.append(0)
                continue
            piece, shift = _replace(run, cell, line)
            slots.setdefault(run.operand.slot, []).append((run.operand, piece))
            checks.append((run, line, col))
            shifts.append(shift)
        changed_cells.append((runs, cell, value, shifts))
        row[col] = value
    for run, value, _ in sorted(checks, key=lambda x: (x[0].first, x[0].last, x[2]), reverse=True):
        expected[run.first : run.last] = list(value)
        origins[run.first : run.last] = [None] * len(value)
    for edits in slots.values():
        guard(cancel)
        first = edits[0][0]
        raw = doc.xref_stream(first.stream)
        parts = []
        last = 0
        for operand, piece in sorted(edits, key=lambda x: (x[0].start, x[0].stop)):
            if operand.start < last:
                raise ValueError("Cannot isolate the selected cells.")
            parts.extend([raw[last : operand.start], piece])
            last = operand.stop
        parts.append(raw[last:])
        updated = content_copy(native, owner, first, b"".join(parts))
        m.pdf_dict_puts(owner, "Contents", updated)
    fresh = doc.reload_page(page)
    actual = text._chars(fresh)
    if (
        inspect(fresh, cancel)[0] != tables
        or [chr(c[0]) for _, c in actual] != expected
        or any(
            pt is not None and max(abs(x - y) for x, y in zip(pt, c[2], strict=True)) > 0.035
            for pt, (_, c) in zip(origins, actual, strict=True)
        )
    ):
        raise ValueError("Cell values or reading order changed unexpectedly.")
    words = page_text(fresh, "words")
    for runs, cell, value, shifts in changed_cells:
        updated_runs = _runs(fresh, words, cell, value, cancel)
        for old, current, shift in zip(runs, updated_runs, shifts, strict=True):
            if (
                current.mapping.face != old.mapping.face
                or current.size != old.size
                or current.color != old.color
                or abs(current.box.x0 - old.box.x0 - shift) > 0.035
                or abs(current.box.y0 - old.box.y0) > 0.035
            ):
                raise ValueError("Could not preserve the original alignment and typography.")
    guard(cancel)


def review(session, index, cancel, change=None):
    if session.reason:
        raise ValueError(session.reason)
    session._check_source_pages(cancel)
    if change is None:
        tables, token = inspect(session.doc[index], cancel)
        return dict(token=token, tables=[t["rows"] for t in tables]), None
    op = dict(kind="table_row", page=index, **change)
    validate(op)
    with closing(session._candidate([*session.past, op], cancel)) as candidate:
        raster = _raster(candidate[index])
    guard(cancel)
    return dict(width=raster.width, height=raster.height), raster


def verify(doc, staged, past, cancel):
    """Follow edited pages across order changes and compare all saved character origins."""
    from .history import reindex
    from .stream_check import stream_document

    pages = {}
    for op in past:
        if op["kind"] == "table_row":
            pages[op["page"]] = True
        else:
            pages = reindex(pages, op)
    if not pages:
        return
    with stream_document(staged, next(iter(pages))) as probe:
        for index in pages:
            guard(cancel)
            original = text._chars(doc[index])
            saved = text._chars(probe[index])
            if len(original) != len(saved) or any(
                a[0] != b[0] or max(abs(x - y) for x, y in zip(a[2], b[2], strict=True)) > 0.035
                for (_, a), (_, b) in zip(original, saved, strict=True)
            ):
                raise ValueError("Table text or character positions changed while saving.")
