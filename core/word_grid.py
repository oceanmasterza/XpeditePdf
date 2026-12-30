"""Conservative ruled-table geometry for the serial export worker."""

from contextlib import contextmanager, redirect_stdout
from contextvars import Context

import pymupdf as pdf


def grids(page):
    """Return tables of rows of unrotated Rect cells, or () for ordinary text."""
    try:
        with detection_page(page) as source:
            return detect(source)
    except (
        pdf.mupdf.FzErrorBase,
        ValueError,
        RuntimeError,
        ArithmeticError,
        LookupError,
        TypeError,
        AttributeError,
    ):
        return ()


@contextmanager
def detection_page(page):
    """Keep the live page intact even when the detector changes PDF objects."""
    doc, i = page.parent, page.number
    if page.rect.get_area() > 4_000_000:
        raise ValueError("This page is too large for table detection.")
    if doc.xref_get_key(doc.pdf_catalog(), "OCProperties")[0] != "null":
        raise ValueError("Tables in layered PDFs are unsupported.")
    if not page.rotation:
        # 1.28.2 assigns table_settings to the Python page wrapper.
        yield doc[i]
        return
    # find_tables on a rotated page inserts a stream and resets MediaBox,
    # even when the caller only wants geometry. Never let it touch this page.
    if page.get_images() or page.get_xobjects():
        raise ValueError("Cannot check this rotated page with images or embedded objects.")
    lengths = [doc.xref_get_key(ref, "Length") for ref in page.get_contents()]
    if any(k != "int" for k, _ in lengths) or sum(int(n) for _, n in lengths) > 2 << 20:
        raise ValueError("This rotated page is too complex for table detection.")
    with pdf.open() as temp:
        temp.insert_pdf(
            doc, from_page=i, to_page=i, rotate=0, links=False, annots=False, widgets=False
        )
        copy = temp[0]
        size = page.rect.width, page.rect.height
        if page.rotation in (90, 270):
            size = size[::-1]
        if copy.rotation or copy.cropbox != page.cropbox or copy.rect.br != pdf.Point(*size):
            raise ValueError("Cannot verify the table position on this rotated page.")
        yield copy


def detect(page, *, strict=False):
    if page.rotation:
        return ()
    horizontal, vertical, paths = [], [], []
    drawings = page.get_drawings(extended=True)
    if len(drawings) > 160 or sum(len(p.get("items", ())) for p in drawings) > 240:
        return ()
    for path in drawings:
        if path["type"] in ("clip", "group"):
            # MuPDF represents an ordinary CropBox as a page-sized clip.
            items = path.get("items", ())
            if (
                path["type"] == "clip"
                and len(items) == 1
                and items[0][0] == "re"
                and items[0][1].contains(page.rect)
            ):
                continue
            return ()
        if path["type"] not in ("s", "fs") or not path["stroke_opacity"]:
            continue
        for item in path["items"]:
            if item[0] not in ("re", "l"):
                continue
            kind, a, b = item
            if kind == "re":
                horizontal.extend((y, a.x0, a.x1) for y in (a.y0, a.y1))
                vertical.extend((x, a.y0, a.y1) for x in (a.x0, a.x1))
            elif kind == "l" and a.y == b.y:
                horizontal.append((a.y, min(a.x, b.x), max(a.x, b.x)))
            elif kind == "l" and a.x == b.x:
                vertical.append((a.x, min(a.y, b.y), max(a.y, b.y)))
        if len(horizontal) + len(vertical) > 160:
            return ()
        paths.append(path)
    h, v = (len({axis for axis, _, _ in rules}) for rules in (horizontal, vertical))
    if min(h, v) < 3 or h * v > 900:
        return ()

    # Context-local CHARS and EDGES would otherwise retain a whole page.
    # 1.28.2 also prints an optional layout-package suggestion to stdout.
    with redirect_stdout(None):
        finder = Context().run(
            page.find_tables,
            strategy="lines_strict",
            use_layout=False,
            paths=paths,
            snap_tolerance=0.5,
            join_tolerance=0.5,
            intersection_tolerance=0.5,
        )
    if strict and finder is None:
        raise ValueError("Table detection failed on this page.")
    tables, boxes = [], []
    for table in finder.tables if finder else ():
        rows = [row.cells for row in table.rows]
        if len(rows) < 2 or len(rows[0]) < 2:
            continue
        if any(None in row for row in rows):
            if strict:
                raise ValueError("This table has merged or missing cells.")
            continue
        xs = [cell[0] for cell in rows[0]] + [rows[0][-1][2]]
        ys = [row[0][1] for row in rows] + [rows[-1][0][3]]
        box = pdf.Rect(xs[0], ys[0], xs[-1], ys[-1])
        if not page.rect.contains(box) or any(box.intersects(b) for b in boxes):
            if strict:
                raise ValueError("This table overlaps another table or extends off the page.")
            return ()
        # The finder can infer an outer edge. Require every actual border.
        if not _ruled(horizontal, xs, ys) or not _ruled(vertical, ys, xs):
            if strict:
                raise ValueError("Cannot verify the complete borders of this table.")
            continue
        if any(len(row) != len(xs) - 1 for row in rows) or not all(
            tuple(cell) == (xs[j], ys[i], xs[j + 1], ys[i + 1])
            for i, row in enumerate(rows)
            for j, cell in enumerate(row)
        ):
            if strict:
                raise ValueError("Cannot verify this table's row and column boundaries.")
            continue
        boxes.append(box)
        tables.append(tuple(tuple(pdf.Rect(c) for c in row) for row in rows))
    return tuple(tables)


def _ruled(lines, span, edges):
    if any(b - a < 6 for a, b in zip(span, span[1:], strict=False)):
        return False
    for edge in edges:
        pieces = sorted(
            (a, b)
            for axis, a, b in lines
            if abs(axis - edge) <= 0.5 and a <= span[-1] + 0.5 and b >= span[0] - 0.5
        )
        if not pieces or abs(pieces[0][0] - span[0]) > 0.5:
            return False
        end = span[0]
        for a, b in pieces:
            if a > end + 0.5:
                return False
            end = max(end, b)
        if abs(end - span[-1]) > 0.5:
            return False
    return True
