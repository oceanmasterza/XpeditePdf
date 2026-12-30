"""Bind a reviewed digital table to one verified spreadsheet or CSV export."""

import json
import re
from hashlib import sha256
from math import isfinite, sqrt
from pathlib import Path

import pymupdf as pdf

from . import table_cells, xlsx
from .engine import guard, open_pdf, restrictions
from .page_objects import check_rotation, view_rotation
from .storage import publish_export

_STALE = "The table or current page changed. Review the table again before exporting."
_SOURCE = "Open an unedited, unrestricted PDF to review a table."


def _current(session, index, revision, cancel):
    guard(cancel)
    session.unchanged()
    if (
        type(index) is not int
        or not 0 <= index < len(session.doc)
        or type(revision) is not int
        or revision != session.revision
    ):
        raise ValueError(_STALE)
    if (
        session.reason
        or session.past
        or session.state()["dirty"]
        or not session.doc.permissions & pdf.PDF_PERM_COPY
    ):
        raise ValueError(_SOURCE)


def _selection_key(session, index, order, box, rows, fmt):
    # Re-run the detector on save. Never accept title or cell text from the UI.
    identity = [session.stamp, index, session.revision, order, box, rows, fmt]
    return sha256(
        json.dumps(identity, ensure_ascii=False, allow_nan=False).encode("utf8")
    ).hexdigest()


def _read(session, index, revision, cancel, progress, *, preview, fmt):
    if fmt not in ("xlsx", "csv", "ods"):
        raise ValueError("Choose XLSX, ODS or CSV.")
    _current(session, index, revision, cancel)
    with open_pdf(session.path) as source:
        if (
            len(source) != len(session.doc)
            or restrictions(source)
            or not source.permissions & pdf.PDF_PERM_COPY
            or source.xref_get_key(source.pdf_catalog(), "OCProperties")[0] != "null"
        ):
            raise ValueError(_SOURCE)
        page = source[index]
        check_rotation(page)
        if source.xref_get_key(page.xref, "Annots") not in (("null", "null"), ("array", "[]")):
            raise ValueError("Choose a page without annotations or links for table export.")
        area = page.rect
        w, h = area.width, area.height
        if (
            area.is_empty
            or area.is_infinite
            or not all(map(isfinite, area))
            or min(w, h) < 24
            or max(w, h) > 8192
            or w * h > 4_000_000
        ):
            raise ValueError("This page size is unsupported for table review.")
        rotation = view_rotation(page)
        guard(cancel)
        raster = None
        if preview:
            # Capture the source appearance before any extraction work. No
            # image encoders or untrusted compressed data cross into Qt.
            scale = min(3, 3200 / max(w, h), sqrt(4_000_000 / (w * h)))
            raster = page.get_pixmap(
                matrix=pdf.Matrix(scale, scale), colorspace=pdf.csRGB, alpha=False, annots=False
            )
        progress(1, 2 if preview else 4)
        guard(cancel)
        from .text_layers import check_numbers

        check_numbers(page, cancel)
        found = table_cells.extract(page, cancel)
        guard(cancel)
        if not found:
            raise ValueError(
                "No complete ruled table was found on this page. Choose a page with visible text and cell borders."
            )
        if len(found) > 32:
            raise ValueError("This page contains too many tables to review together.")
        tables = []
        remaining = 512 * 1024
        for position, item in enumerate(found):
            guard(cancel)
            rows = item["rows"]
            try:
                xlsx.validate(rows)
            except ValueError as exc:
                raise ValueError(f"Table {position + 1} on page {index + 1}. {exc}") from exc
            remaining -= sum(len(cell.encode("utf8")) for row in rows for cell in row)
            if remaining < 0:
                raise ValueError("This page has too much table text to review together.")
            rect = pdf.Rect(item["box"]) * rotation
            if rect.is_empty or not all(map(isfinite, rect)) or rect not in area:
                raise ValueError("Some table boundaries fall outside the visible page.")
            box = list(rect)
            token = _selection_key(session, index, position, box, rows, fmt)
            table = dict(box=box, rows=rows, token=token)
            if preview and fmt == "csv":
                from .table_csv import issue

                table["csv_issue"] = issue(rows)
            elif preview and (cells := xlsx.layout(rows).clip_cells):
                table["clip_cells"] = cells
            tables.append(table)
        if source.is_repaired:
            raise ValueError(_SOURCE)
    _current(session, index, revision, cancel)
    progress(2, 2 if preview else 4)
    guard(cancel)
    return tables, [w, h], raster


def inspect(session, cancel, progress, *, index, revision, fmt="xlsx"):
    tables, size, image = _read(session, index, revision, cancel, progress, preview=True, fmt=fmt)
    return dict(
        index=index,
        revision=revision,
        size=size,
        tables=tables,
        width=image.width,
        height=image.height,
    ), image


def save(session, cancel, progress, *, index, revision, token, path, fmt="xlsx"):
    """Only publish a verified matching table at a fresh destination."""
    if fmt == "csv":
        from . import table_csv as writer
    elif fmt == "ods":
        from . import ods as writer
    elif fmt == "xlsx":
        writer = xlsx
    else:
        raise ValueError("Choose XLSX, ODS or CSV.")
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{64}", token):
        raise ValueError(_STALE)
    if not isinstance(path, (str, Path)) or Path(path).suffix.lower() != "." + fmt:
        raise ValueError(f"Choose a new .{fmt} filename.")
    tables, _, _ = _read(session, index, revision, cancel, progress, preview=False, fmt=fmt)
    rows = next((t["rows"] for t in tables if t["token"] == token), None)
    if rows is None:
        raise ValueError(_STALE)

    def verify_source():
        _current(session, index, revision, cancel)

    with publish_export(path, verify_source) as stream:
        writer.write(stream, rows, cancel)
        progress(3, 4)
        guard(cancel)
        stream.flush()
        stream.seek(0)
        # Read back through the held staging handle, never by a second path.
        data = stream.read((2 << 20) + 1)
        writer.verify(data, rows, cancel)
        progress(4, 4)
        guard(cancel)
    return dict(rows=len(rows), columns=len(rows[0]))
