"""Render literal UTF-8 CSV records as searchable, independently ruled pages."""

import csv
from io import StringIO
from math import ceil
from pathlib import Path

import pymupdf as pdf

from .creation import MAX_PAGES
from .engine import guard
from .storage import publish
from .table_cells import extract
from .workspace_store import read_local

_LIMIT = 2 * 1024**2
_MARGIN = 32
_SIZE = 10
_STEP = 15


def _parse(raw, delimiter, cancel):
    guard(cancel)
    if delimiter not in (",", ";", "\t"):
        raise ValueError("Choose a comma, semicolon or tab.")
    if not 0 < len(raw) <= _LIMIT:
        raise ValueError("Choose a nonempty CSV file up to 2 MiB.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("Save the table as UTF-8 before importing.") from None
    # The csv module accepts a literal quote halfway through an unquoted field.
    # Reject ambiguous input rather than treating it as spreadsheet text.
    quoted = False
    start = True
    columns = 1
    for i, char in enumerate(text):
        if i % 16384 == 0:
            guard(cancel)
        if char == '"':
            if not quoted and not start and text[i - 1] != '"':
                raise ValueError("Check quotation marks in the CSV file.")
            quoted = not quoted
        if not quoted:
            if char == delimiter:
                columns += 1
                if columns > 128:
                    raise ValueError("Choose at most 128 columns.")
            elif char in "\r\n":
                columns = 1
        start = not quoted and char in (delimiter, "\r", "\n")
    rows = []
    try:
        for row in csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True):
            guard(cancel)
            if not 2 <= len(row) <= 128 or (rows and len(row) != len(rows[0])):
                raise ValueError(f"Check the delimiter and column count in record {len(rows) + 1}.")
            if len(rows) >= 10000 or (len(rows) + 1) * len(row) > 50000:
                raise ValueError("Import up to 10,000 records and 50,000 cells.")
            rows.append([v.replace("\r\n", "\n").replace("\r", "\n") for v in row])
    except csv.Error:
        raise ValueError("Check the CSV quotation marks and field lengths.") from None
    if len(rows) < 2 or not any(cell.strip() for cell in rows[0]):
        raise ValueError("Include a header and at least one data record.")
    return rows


def _height(row):
    return 11 + _STEP * max(value.count("\n") + 1 for value in row)


def _layout(rows, font, cancel):
    widths = [30] * len(rows[0])
    for index, row in enumerate(rows, 1):
        guard(cancel)
        for col, value in enumerate(row):
            if not value:
                continue
            if value.count("\n") >= 50:
                raise ValueError(f"Too many lines in record {index}, column {col + 1}.")
            for line in value.split("\n"):
                guard(cancel)
                if (
                    not line
                    or not line.isprintable()
                    or not all(font.has_glyph(ord(c)) for c in line)
                ):
                    raise ValueError(
                        f"Unsupported text or empty line in record {index}, column {col + 1}."
                    )
                widths[col] = max(widths[col], ceil(font.text_length(line, fontsize=_SIZE)) + 20)
    width = sum(widths) + 2 * _MARGIN
    if width > 4200:
        raise ValueError("This table is too wide. Split the columns or shorten long lines.")
    paper = (595, 842) if width <= 595 else (max(842, width), 595)
    available = paper[0] - 2 * _MARGIN - sum(widths)
    xs = [_MARGIN]
    for i, item in enumerate(widths):
        xs.append(xs[-1] + item + available // len(widths) + int(i < available % len(widths)))
    # Leave enough room for the header, margin and bottom border. Keep each
    # grid within the line detector's intersection budget for round trips.
    limit = min(900 // len(xs) - 1, 159 - len(xs))
    height = paper[1] - 2 * _MARGIN
    header = rows[0]
    used = _height(header)
    pages = [[header]]
    for row in rows[1:]:
        step = _height(row)
        if step + _height(header) > height:
            raise ValueError("A record and its header cannot fit together on one page.")
        if used + step > height or len(pages[-1]) >= limit:
            if len(pages) >= MAX_PAGES:
                raise ValueError("Create at most 1,000 pages at a time.")
            pages.append([header])
            used = _height(header)
        pages[-1].append(row)
        used += step
    # The source limits count a tall header once. Rendering pays its cost
    # again on each page, so bound the expanded text before opening a stage.
    lines = characters = 0
    for records in pages:
        guard(cancel)
        for record in records:
            for value in record:
                if value:
                    lines += 1 + value.count("\n")
                    characters += len(value)
        if lines > 100_000 or characters > 2_000_000:
            raise ValueError("Too much text including repeated headers. Split the table.")
    return paper, xs, pages


def _draw(page, xs, rows, font, cancel, *, covered=None):
    ys = [_MARGIN]
    for row in rows:
        ys.append(ys[-1] + _height(row))
    page.draw_rect((xs[0], ys[0], xs[-1], ys[1]), color=None, fill=(0.88, 0.95, 0.94))
    grid = page.new_shape()
    if covered:
        for r in range(len(rows)):
            for c in range(len(xs) - 1):
                top, left = covered.get((r, c), (r, c))
                if top == r:
                    grid.draw_line((xs[c], ys[r]), (xs[c + 1], ys[r]))
                if left == c:
                    grid.draw_line((xs[c], ys[r]), (xs[c], ys[r + 1]))
        grid.draw_line((xs[0], ys[-1]), (xs[-1], ys[-1]))
        grid.draw_line((xs[-1], ys[0]), (xs[-1], ys[-1]))
    else:
        for x in xs:
            grid.draw_line((x, ys[0]), (x, ys[-1]))
        for y in ys:
            grid.draw_line((xs[0], y), (xs[-1], y))
    grid.finish(color=(0.35, 0.52, 0.53), width=0.6, closePath=False)
    grid.commit()
    page.insert_font(fontname="Astra", fontbuffer=font.buffer)
    shape = page.new_shape()
    for n, row in enumerate(rows):
        guard(cancel)
        color = (0.02, 0.32, 0.30) if n == 0 else (0.08, 0.17, 0.24)
        for col, value in enumerate(row):
            if value:
                for line, text in enumerate(value.split("\n")):
                    guard(cancel)
                    origin = (xs[col] + 9, ys[n] + 16 + line * _STEP)
                    if (
                        shape.insert_text(
                            origin, text, fontname="Astra", fontsize=_SIZE, color=color
                        )
                        != 1
                    ):
                        raise ValueError("Could not place the complete table text.")
    shape.commit()


def create_table(final, source, delimiter, cancel, progress):
    if not isinstance(source, (str, Path)) or Path(source).suffix.lower() not in (".csv", ".tsv"):
        raise ValueError("Choose a local CSV or TSV file.")
    if delimiter is None:
        delimiter = "\t" if Path(source).suffix.lower() == ".tsv" else ","
    with read_local(Path(source).absolute()) as stream:
        raw = stream.read(_LIMIT + 1)
        rows = _parse(raw, delimiter, cancel)
        font = pdf.Font("helv")
        paper, xs, pages = _layout(rows, font, cancel)
        count = len(pages)
        progress(0, 2 * count)

        def confirm():
            guard(cancel)
            stream.seek(0)
            if stream.read(_LIMIT + 1) != raw:
                raise ValueError("The CSV file changed during import.")
            guard(cancel)

        with publish(final, verify=confirm) as staged:
            with pdf.open() as doc:
                for number, records in enumerate(pages, 1):
                    guard(cancel)
                    page = doc.new_page(width=paper[0], height=paper[1])
                    _draw(page, xs, records, font, cancel)
                    progress(number, 2 * count)
                guard(cancel)
                doc.save(staged, garbage=1, deflate=True)
            with pdf.open(staged) as doc:
                if not doc.is_pdf or doc.is_repaired or len(doc) != count:
                    raise ValueError("Could not verify the table page count.")
                for i, (page, records) in enumerate(zip(doc, pages, strict=True), 1):
                    guard(cancel)
                    tables = extract(page, cancel)
                    if len(tables) != 1 or tables[0]["rows"] != records:
                        raise ValueError(f"Could not verify the cells on page {i}.")
                    progress(count + i, 2 * count)
    return dict(path=str(final), count=count)
