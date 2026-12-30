"""Read static PPTX and ODP slides as positioned vector pages without launching Office."""

import base64
import io
import re
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import pymupdf as pdf
from pptx import Presentation
from pptx.enum.dml import MSO_COLOR_TYPE, MSO_FILL_TYPE
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn

from . import snapshot, stage, svg
from .engine import guard
from .slide_export import MAX_SIZE, MAX_SLIDES
from .storage import publish_export
from .workspace_store import read_local

_BAD = "Choose a self-contained PowerPoint (.pptx) presentation without macros or linked files."
_COMPLEX = "This slide uses unsupported graphics. Use static text, tables, rectangles, ellipses, straight lines and PNG or JPEG pictures."


def _validate(raw, cancel):
    if len(raw) > MAX_SIZE:
        raise ValueError("Choose a presentation up to 96 MiB.")
    with ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) > 5000 or sum(part.file_size for part in entries) > 192 * 1024 * 1024:
            raise ValueError("Presentation contains too many or oversized parts.")
        names = set()
        for entry in entries:
            guard(cancel)
            name = entry.filename.casefold()
            if (
                name in names
                or name.startswith("/")
                or "\\" in name
                or ".." in name.split("/")
                or entry.flag_bits & 1
                or entry.file_size > 32 * 1024 * 1024
            ):
                raise ValueError(_BAD)
            names.add(name)
            if name.startswith(("ppt/embeddings/", "ppt/activex/")) or "vbaproject" in name:
                raise ValueError(_BAD)
            if name.endswith((".xml", ".rels")):
                text = archive.read(entry).decode("utf-8-sig")
                if "<!" in text or "\x00" in text or "macroenabled" in text.lower():
                    raise ValueError(_BAD)
                if name.endswith(".rels"):
                    for rel in ET.fromstring(text):
                        if rel.get("TargetMode", "Internal") != "Internal":
                            raise ValueError(_BAD)
        if "ppt/presentation.xml" not in names:
            raise ValueError(_BAD)


def _color(fill, default):
    if fill.type is None:
        return default
    if fill.type == MSO_FILL_TYPE.BACKGROUND:
        return "none"
    if fill.type != MSO_FILL_TYPE.SOLID:
        raise ValueError(_COMPLEX)
    color = fill.fore_color
    if color.type == MSO_COLOR_TYPE.RGB:
        return "#" + str(color.rgb)
    if color.type == MSO_COLOR_TYPE.SCHEME:
        return default
    raise ValueError(_COMPLEX)


def _text(group, shape, w, h, *, table_cell=False):
    frame = shape.text_frame
    if not frame.text.strip():
        return
    title = (
        not table_cell
        and shape.is_placeholder
        and shape.placeholder_format.type
        in (
            PP_PLACEHOLDER.TITLE,
            PP_PLACEHOLDER.CENTER_TITLE,
        )
    )
    rows = []
    for para in frame.paragraphs:
        if para._p.find(qn("a:br")) is not None or para._p.find(qn("a:fld")) is not None:
            raise ValueError(
                "Explicit line breaks and automatic fields cannot be positioned reliably."
            )
        runs = [
            (run, run.font.size.pt if run.font.size else (36 if title else 18)) for run in para.runs
        ]
        size = max((s for _, s in runs), default=18)
        rows.append((para, runs, size))
    layout = shape if table_cell else frame
    left, right = layout.margin_left.pt, w - layout.margin_right.pt
    top, bottom = layout.margin_top.pt, h - layout.margin_bottom.pt
    height = sum(row[2] * 1.2 for row in rows)
    if layout.vertical_anchor == MSO_ANCHOR.MIDDLE:
        y = (top + bottom - height) / 2
    elif layout.vertical_anchor == MSO_ANCHOR.BOTTOM:
        y = bottom - height
    else:
        y = top
    for para, runs, size in rows:
        x = left
        anchor = "start"
        if para.alignment == PP_ALIGN.CENTER or (para.alignment is None and title):
            x, anchor = (left + right) / 2, "middle"
        elif para.alignment == PP_ALIGN.RIGHT:
            x, anchor = right, "end"
        baseline = size if layout.vertical_anchor == MSO_ANCHOR.MIDDLE else 0.9 * size
        tag = ET.SubElement(
            group, "text", x=str(x), y=str(y + baseline), attrib={"text-anchor": anchor}
        )
        for run, pt in runs:
            font = run.font
            attrib = {
                "font-size": str(pt),
                "font-family": font.name or "Arial",
                "fill": _color(font.fill, "#000000"),
            }
            if font.bold:
                attrib["font-weight"] = "bold"
            if font.italic:
                attrib["font-style"] = "italic"
            ET.SubElement(tag, "tspan", attrib).text = run.text
        y += 1.2 * size


def _table(group, table, w, h, cancel):
    from itertools import accumulate

    if not 1 <= len(table.rows) * len(table.columns) <= 2000:
        raise ValueError("Choose a slide table with up to 2,000 cells.")
    xs = list(accumulate((col.width.pt for col in table.columns), initial=0))
    ys = list(accumulate((row.height.pt for row in table.rows), initial=0))
    if min(xs[-1], ys[-1], w, h) <= 0:
        raise ValueError(_COMPLEX)
    group = ET.SubElement(group, "g", transform=f"scale({w / xs[-1]} {h / ys[-1]})")
    occupied = set()
    for i, row in enumerate(table.rows):
        guard(cancel)
        if len(row.cells) != len(table.columns):
            raise ValueError(_COMPLEX)
        for j, cell in enumerate(row.cells):
            if cell.is_spanned:
                if (i, j) not in occupied or cell.text.strip():
                    raise ValueError("Inconsistent merged table cell.")
                continue
            end_i = i + cell.span_height
            end_j = j + cell.span_width
            if not (i < end_i < len(ys) and j < end_j < len(xs)):
                raise ValueError(_COMPLEX)
            for r in range(i, end_i):
                for c in range(j, end_j):
                    if (r, c) in occupied:
                        raise ValueError("Overlapping table cells.")
                    occupied.add((r, c))
            width, height = xs[end_j] - xs[j], ys[end_i] - ys[i]
            node = ET.SubElement(group, "g", transform=f"translate({xs[j]} {ys[i]})")
            ET.SubElement(
                node,
                "rect",
                width=str(width),
                height=str(height),
                fill=_color(cell.fill, "white"),
                stroke="#777777",
                attrib={"stroke-width": "0.75"},
            )
            _text(node, cell, width, height, table_cell=True)


def _shape(root, shape, remaining, cancel):
    if any(x is None for x in (shape.left, shape.top, shape.width, shape.height)):
        raise ValueError(_COMPLEX)
    x, y, w, h = (v.pt for v in (shape.left, shape.top, shape.width, shape.height))
    g = ET.SubElement(
        root, "g", transform=f"translate({x} {y}) rotate({shape.rotation} {w / 2} {h / 2})"
    )
    kind = shape.shape_type
    if shape.has_table:
        _table(g, shape.table, w, h, cancel)
        return
    if kind == MSO_SHAPE_TYPE.PICTURE:
        if any((shape.crop_left, shape.crop_top, shape.crop_right, shape.crop_bottom)):
            raise ValueError("Cropped slide pictures are unsupported.")
        image = shape.image
        if image.content_type not in ("image/png", "image/jpeg"):
            raise ValueError(_COMPLEX)
        if len(image.blob) > remaining:
            raise ValueError("Too much picture data on one slide.")
        encoded = base64.b64encode(image.blob).decode("ascii")
        ET.SubElement(
            g,
            "image",
            width=str(w),
            height=str(h),
            preserveAspectRatio="none",
            href=f"data:{image.content_type};base64,{encoded}",
        )
        return len(image.blob)
    if kind == MSO_SHAPE_TYPE.LINE:
        geom = shape._element.spPr.find(qn("a:prstGeom"))
        if geom is None or geom.get("prst") not in ("line", "straightConnector1"):
            raise ValueError(_COMPLEX)
        node = ET.SubElement(
            g,
            "line",
            x1=str(shape.begin_x.pt - x),
            x2=str(shape.end_x.pt - x),
            y1=str(shape.begin_y.pt - y),
            y2=str(shape.end_y.pt - y),
        )
    elif kind in (MSO_SHAPE_TYPE.TEXT_BOX, MSO_SHAPE_TYPE.AUTO_SHAPE, MSO_SHAPE_TYPE.PLACEHOLDER):
        if kind == MSO_SHAPE_TYPE.AUTO_SHAPE and shape.auto_shape_type == MSO_SHAPE.OVAL:
            node = ET.SubElement(
                g, "ellipse", cx=str(w / 2), cy=str(h / 2), rx=str(w / 2), ry=str(h / 2)
            )
        elif kind != MSO_SHAPE_TYPE.AUTO_SHAPE or shape.auto_shape_type == MSO_SHAPE.RECTANGLE:
            node = ET.SubElement(g, "rect", width=str(w), height=str(h))
        else:
            raise ValueError(_COMPLEX)
        node.set(
            "fill", _color(shape.fill, "#4472C4" if kind == MSO_SHAPE_TYPE.AUTO_SHAPE else "none")
        )
        _text(g, shape, w, h)
    else:
        raise ValueError(_COMPLEX)
    node.set(
        "stroke", _color(shape.line.fill, "#000000" if kind == MSO_SHAPE_TYPE.LINE else "none")
    )
    node.set("stroke-width", str(shape.line.width.pt or 1))


def _slide(slide, w, h, cancel, font_database):
    if len(slide.shapes) > 2000:
        raise ValueError("Too many objects on this slide.")
    # Keep a common text direction horizontal in PDF content streams so
    # search and copy work even in readers that ignore rotated glyph runs.
    angles = {s.rotation for s in slide.shapes if s.has_text_frame and s.text.strip()}
    angle = angles.pop() if len(angles) == 1 else 0
    if angle not in (90, 180, 270):
        angle = 0
    width, height = (h, w) if angle in (90, 270) else (w, h)
    root = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        width=f"{width}pt",
        height=f"{height}pt",
        viewBox=f"0 0 {width} {height}",
    )
    group = root
    if angle:
        matrix = {90: f"0 -1 1 0 0 {w}", 180: f"-1 0 0 -1 {w} {h}", 270: f"0 1 -1 0 {h} 0"}[angle]
        group = ET.SubElement(root, "g", transform=f"matrix({matrix})")
    if not slide.follow_master_background:
        color = _color(slide.background.fill, "white")
        ET.SubElement(group, "rect", width=str(w), height=str(h), fill=color)
    remaining = svg._LIMIT * 3 // 4
    for shape in slide.shapes:
        guard(cancel)
        remaining -= _shape(group, shape, remaining, cancel) or 0
    data = ET.tostring(root, encoding="utf8", xml_declaration=False)
    parsed, fonts = svg._parse(data, cancel)
    expected = svg._characters("".join(t for node in parsed.iter("text") for t in node.itertext()))
    db = font_database() if fonts else None
    return svg._convert(parsed, fonts, cancel, db=db), expected, int(angle)


# svg2pdf 1.1 writes each glyph as a separate text object. PDFium reverses
# those objects on upside-down pages and editing loses word boundaries.
# Only combine the converter's exact
# Identity-H pattern and preserve kerning with PDF text-space adjustments.
_BYTE = rb"(\\[0-7]{3}|\\[nrtbf()\\]|[^\\()])"
_ESCAPES = dict(zip(b"nrtbf()\\", b"\n\r\t\b\f()\\", strict=True))


def _byte(token):
    if len(token) == 1:
        return token[0]
    if len(token) == 2:
        return _ESCAPES[token[1]]
    return int(token[1:], 8)


_GLYPH = re.compile(
    rb"q\nBT\n1 0 0 -1 ([-.0-9]+) ([-.0-9]+) Tm\n/(fo\d+) ([.0-9]+) Tf\n"
    rb"\(" + _BYTE + _BYTE + rb"\) Tj\nET\nQ\n"
)


def _combine(doc, cancel):
    widths = {}
    for ref, _, typ, _, name, encoding in doc[0].get_fonts():
        if typ != "Type0" or encoding != "Identity-H":
            continue
        child = doc.xref_get_key(ref, "DescendantFonts")[1]
        if not re.fullmatch(r"\[\d+ 0 R\]", child):
            continue
        spec = doc.xref_get_key(int(child[1:].split()[0]), "W")[1]
        if not re.fullmatch(r"\[(?:\d+ \d+ [\d.]+ ?)+\]", spec):
            continue
        widths[name.encode()] = {
            cid: float(c)
            for a, b, c in re.findall(r"(\d+) (\d+) ([\d.]+)", spec)
            for cid in range(int(a), int(b) + 1)
        }
    for ref, *_ in doc[0].get_xobjects():
        raw = doc.xref_stream(ref)
        chunks = []
        start = 0
        last = advance = None
        for match in _GLYPH.finditer(raw):
            guard(cancel)
            x, y, font, size, hi, lo = match.groups()
            cid = _byte(hi) * 256 + _byte(lo)
            if font not in widths or not float(size):
                continue
            if (
                last
                and last.end() == match.start()
                and last.group(2, 3, 4) == (y, font, size)
                and advance is not None
            ):
                adjust = advance - (float(x) - float(last[1])) * 1000 / float(size)
                chunks.append(f" {adjust:.6f} ".encode())
            else:
                if last:
                    chunks.append(b"] TJ\nET\nQ\n")
                chunks.append(raw[start : match.start(5) - 1] + b"[")
            chunks.append(f"<{cid:04x}>".encode())
            advance = widths[font].get(cid)
            last = match
            start = match.end()
        if last:
            chunks.extend((b"] TJ\nET\nQ\n", raw[start:]))
            doc.update_stream(ref, b"".join(chunks))


def create(final, source, cancel, progress, *, odp=False):
    path = Path(source).absolute()
    bad = "Choose a self-contained OpenDocument presentation (.odp)." if odp else _BAD
    if path.suffix.lower() != (".odp" if odp else ".pptx"):
        raise ValueError(bad)
    with read_local(path) as stream:
        raw = stream.read(MAX_SIZE + 1)
        try:
            if odp:
                from .odp_import import read

                deck = read(raw, cancel)
            else:
                _validate(raw, cancel)
                deck = Presentation(io.BytesIO(raw))
            w, h = deck.slide_width.pt, deck.slide_height.pt
            count = len(deck.slides)
        except (BadZipFile, ET.ParseError, KeyError, AttributeError, TypeError) as exc:
            raise ValueError(bad) from exc
        if not 1 <= count <= MAX_SLIDES or not (72 <= w <= 4032 and 72 <= h <= 4032):
            raise ValueError("Choose 1 to 250 slides with sides between 1 and 56 inches.")

        @cache
        def font_database():
            import svg2pdf_py as converter

            return converter.FontDatabase.system()

        def check():
            guard(cancel)
            stream.seek(0)
            if stream.read(MAX_SIZE + 1) != raw:
                raise ValueError("The presentation changed during creation.")

        with publish_export(final, check) as out, pdf.open() as result:
            expected = []
            total = 0
            for i, slide in enumerate(deck.slides):
                guard(cancel)
                try:
                    if slide._element.get("show") in ("0", "false"):
                        raise ValueError("The presentation includes a hidden slide.")
                    data, text, angle = _slide(slide, w, h, cancel, font_database)
                    total += len(data)
                    if total > 2 * MAX_SIZE:
                        raise ValueError("Converted slides exceed 192 MiB.")
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    raise ValueError(f"Slide {i + 1}. {exc}") from exc
                with pdf.open(stream=data, filetype="pdf") as doc:
                    if text:
                        _combine(doc, cancel)
                    doc[0].set_rotation(angle)
                    result.insert_pdf(doc)
                expected.append(text)
                progress(i + 1, count * 2)
            snapshot.write(result, out, cancel)
            out.flush()
            with stage.reopen(out) as saved:
                if saved.is_repaired or len(saved) != count:
                    raise ValueError("Could not verify slide count.")
                for i, page in enumerate(saved):
                    guard(cancel)
                    if max(abs(page.rect.width - w), abs(page.rect.height - h)) > 0.02:
                        raise ValueError("Could not verify slide size.")
                    if svg._characters(page.get_text()) != expected[i]:
                        raise ValueError(
                            f"Slide {i + 1} text changed. Check fonts and slide bounds."
                        )
                    if expected[i]:
                        svg._check_text(page, expected[i], cancel)
                    svg._preview(page)
                    progress(count + i + 1, count * 2)
    return dict(count=count, path=str(final))
