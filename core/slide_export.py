"""Editable PPTX and ODP export. Use the visible page image for complex compositions."""

import io
from math import isfinite, sqrt
from unicodedata import category
from zipfile import ZipFile

import pymupdf as pdf
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Pt

from .engine import guard
from .page_objects import view_rotation

MAX_SLIDES = 250
MAX_SIZE = 96 * 1024 * 1024


class _Picture(Exception):
    """The page has effects which individual slide objects cannot reproduce."""


def _rgb(color):
    if not color or len(color) not in (1, 3):
        raise _Picture
    if len(color) == 1:
        color = tuple(color) * 3
    return RGBColor(*(min(255, max(0, round(255 * v))) for v in color))


def _family(name):
    lower = name.casefold()
    for prefix, face in (
        ("helvetica", "Arial"),
        ("arial", "Arial"),
        ("times", "Times New Roman"),
        ("courier", "Courier New"),
        ("calibri", "Calibri"),
        ("cambria", "Cambria"),
    ):
        if lower.startswith(prefix):
            return face
    return name.split("-")[0][:60]


def _objects(page, cancel):
    if page.first_annot or page.first_widget:
        raise _Picture
    log = page.get_bboxlog()
    if len(log) > 3000 or any(
        kind not in {"fill-path", "stroke-path", "fill-text", "fill-image"} for kind, _ in log
    ):
        raise _Picture
    commands = []
    covered = set()
    rotation = view_rotation(page)
    area = page.rect + (-0.1, -0.1, 0.1, 0.1)
    for seq, (kind, bounds) in enumerate(log):
        guard(cancel)
        if kind != "fill-image":
            continue
        # Render only the visible region. Never embed an original image stream,
        # which may contain cropped content and unrelated camera metadata.
        rect = pdf.Rect(bounds)
        if any(rect.intersects(other) for j, (_, other) in enumerate(log) if j != seq):
            raise _Picture
        rect = (rect * rotation) & page.rect
        if len(log) == 1 or rect.is_empty or min(rect.width, rect.height) < 1:
            raise _Picture
        covered.add(seq)
        commands.append((seq, "image", rect))
    for path in page.get_drawings(extended=True):
        guard(cancel)
        if (
            path["type"] == "clip"
            and len(path["items"]) == 1
            and path["items"][0][0] == "re"
            and path["items"][0][1] * rotation == page.rect
        ):
            # The page crop adds no extra clipping to fully contained objects.
            continue
        if path["type"] not in ("s", "f", "fs") or len(path["items"]) != 1 or path.get("layer"):
            raise _Picture
        if any(
            path.get(k) not in (None, 1) for k in ("fill_opacity", "stroke_opacity")
        ) or path.get("dashes") not in (None, "[] 0"):
            raise _Picture
        item = path["items"][0]
        seq = path["seqno"]
        if item[0] == "re":
            rect = item[1] * rotation
            if rect.is_empty or not area.contains(rect):
                raise _Picture
            points = rect.tl, rect.br
            kind = "rectangle"
        elif item[0] == "l" and path["type"] == "s":
            points = item[1] * rotation, item[2] * rotation
            if any(p not in area for p in points):
                raise _Picture
            kind = "line"
        else:
            raise _Picture
        pen = _rgb(path["color"]) if path.get("color") is not None else None
        fill = _rgb(path["fill"]) if path.get("fill") is not None else None
        commands.append((seq, kind, (points, pen, fill, path["width"] or 0.25)))
        covered.add(seq)
        if path["type"] == "fs":
            covered.add(seq + 1)
    for span in page.get_texttrace():
        guard(cancel)
        if (
            span["type"] != 0
            or span["opacity"] != 1
            or span["dir"] != (1.0, 0.0)
            or span["wmode"]
            or span.get("layer")
        ):
            raise _Picture
        chars = span["chars"]
        if not chars:
            continue
        if any(
            glyph <= 0 or category(chr(code)).startswith("C") or code == 0xFFFD
            for code, glyph, *_ in chars
        ):
            raise _Picture
        if any(abs(ch[2][1] - chars[0][2][1]) > 0.2 for ch in chars):
            raise _Picture
        rect = pdf.Rect(span["bbox"]) * rotation
        if rect.is_empty or not area.contains(rect):
            raise _Picture
        text = "".join(chr(ch[0]) for ch in chars)
        if any(
            kind == "fill-path" and pdf.Rect(span["bbox"]).intersects(bounds)
            for kind, bounds in log[span["seqno"] + 1 :]
        ):
            raise _Picture
        if text.strip():
            commands.append((span["seqno"], "text", (rect, text, span, _rgb(span["color"]))))
        covered.add(span["seqno"])
    if covered != set(range(len(log))) or len(commands) > 1500:
        raise _Picture
    return sorted(commands, key=lambda command: command[0])


def _picture(slide, page, rect, scale, x, y, total):
    width, height = rect.width, rect.height
    zoom = min(3 * scale, sqrt(8000000 / (width * height)), 6000 / max(width, height))
    data = page.get_pixmap(matrix=pdf.Matrix(zoom, zoom), clip=rect, alpha=False).tobytes("png")
    total += len(data)
    if total > MAX_SIZE:
        raise ValueError("Too much image data for one presentation. Choose fewer slides.")
    slide.shapes.add_picture(io.BytesIO(data), x, y, Pt(width * scale), Pt(height * scale))
    return total


def _editable(slide, commands, page, scale, dx, dy, total, cancel):
    angle = page.rotation

    def xy(point):
        return Pt(dx + point.x * scale), Pt(dy + point.y * scale)

    for _, kind, data in commands:
        guard(cancel)
        if kind == "image":
            total = _picture(slide, page, data, scale, *xy(data.tl), total)
        elif kind == "text":
            rect, text, span, color = data
            w, h = rect.width * scale, rect.height * scale
            if angle % 180:
                w, h = h, w
            size = span["size"] * scale
            if not 1 <= size <= 400:
                raise ValueError("Text size is outside PowerPoint limits.")
            # Anchor the baseline, not the font's varying ascender box.
            # Middle-aligned Office text sits about 0.4 em below its centre.
            box = pdf.Rect(span["bbox"])
            baseline = span["chars"][0][2][1]
            delta = baseline - (box.y0 + box.y1) / 2 - span["size"] * 0.4
            direction = {0: (0, 1), 90: (-1, 0), 180: (0, -1), 270: (1, 0)}[angle]
            x, y = xy((rect.tl + rect.br) * 0.5 + pdf.Point(*direction) * delta)
            shape = slide.shapes.add_textbox(
                round(x - Pt(w) / 2), round(y - Pt(h) / 2), Pt(w), Pt(h)
            )
            shape.rotation = angle
            frame = shape.text_frame
            frame.auto_size = MSO_AUTO_SIZE.NONE
            frame.word_wrap = False
            frame.vertical_anchor = MSO_ANCHOR.MIDDLE
            frame.margin_left = frame.margin_top = frame.margin_right = frame.margin_bottom = 0
            para = frame.paragraphs[0]
            para.alignment = PP_ALIGN.LEFT
            para.space_before = para.space_after = Pt(0)
            run = para.add_run()
            run.text = text
            run.font.name = _family(span["font"])
            run.font.size = Pt(size)
            run.font.bold = bool(span["flags"] & 16)
            run.font.italic = bool(span["flags"] & 2)
            run.font.color.rgb = color
        else:
            points, pen, fill, width = data
            x, y = xy(points[0])
            u, v = xy(points[1])
            if kind == "line":
                shape = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, x, y, u, v)
            else:
                shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, u - x, v - y)
                if fill is None:
                    shape.fill.background()
                else:
                    shape.fill.solid()
                    shape.fill.fore_color.rgb = fill
            for style in shape._element.findall(qn("p:style")):
                shape._element.remove(style)
            if pen is None:
                shape.line.fill.background()
            else:
                shape.line.color.rgb = pen
                shape.line.width = Pt(max(0.1, width * scale))

    return total


def _signature(slide):
    return [
        (
            int(s.shape_type),
            s.left,
            s.top,
            s.width,
            s.height,
            s.rotation,
            s.text if s.has_text_frame else "",
        )
        for s in slide.shapes
    ]


def _new():
    deck = Presentation()
    # Remove template printer preferences, placeholder thumbnail and sample properties.
    for rel in list(deck.part.rels.values()):
        if rel.reltype.endswith("/printerSettings"):
            deck.part.drop_rel(rel.rId)
    rels = deck.part.package._rels
    for rel in list(rels.values()):
        if rel.reltype.endswith(("/thumbnail", "/extended-properties", "/core-properties")):
            rels.pop(rel.rId)
    return deck


def write(doc, out, first, last, cancel, progress, *, odp=False):
    if last - first > MAX_SLIDES:
        raise ValueError(f"Choose up to {MAX_SLIDES} slides at a time.")
    sizes = []
    for i in range(first, last):
        guard(cancel)
        rect = doc[i].rect
        if rect.is_empty or rect.is_infinite or not all(isfinite(n) for n in rect):
            raise ValueError("Invalid slide dimensions.")
        sizes.append((rect.width, rect.height))
    w, h = map(max, zip(*sizes, strict=True))
    factor = min(1, 4032 / max(w, h))
    w, h = max(72, w * factor), max(72, h * factor)
    deck = _new()
    deck.slide_width = Pt(w)
    deck.slide_height = Pt(h)
    fallback = []
    expected = []
    total = objects = 0
    for i in range(first, last):
        guard(cancel)
        page = doc[i]
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.turbo_add_enabled = True
        width, height = sizes[i - first]
        scale = min(w / width, h / height)
        dx, dy = (w - width * scale) / 2, (h - height * scale) / 2
        try:
            commands = _objects(page, cancel)
            if any(
                kind == "text" and not 1 <= data[2]["size"] * scale <= 400
                for _, kind, data in commands
            ):
                raise _Picture
        except _Picture:
            total = _picture(slide, page, page.rect, scale, Pt(dx), Pt(dy), total)
            fallback.append(i + 1)
        else:
            objects += len(commands)
            if objects > 20000:
                raise ValueError(
                    "Choose fewer slides to keep the editable object count below 20,000."
                )
            total = _editable(slide, commands, page, scale, dx, dy, total, cancel)
        if not odp:
            expected.append(_signature(slide))
        progress(i - first + 1, last - first + 1)
    guard(cancel)
    if odp:
        from .odp import save

        save(deck, out, cancel)
    else:
        _save_pptx(deck, out, expected)
    guard(cancel)
    progress(last - first + 1, last - first + 1)
    return dict(pages=last - first, pictures=fallback)


def _save_pptx(deck, out, expected):
    deck.save(out)
    if out.tell() > MAX_SIZE:
        raise ValueError("Presentation exceeds 96 MiB. Choose fewer pages.")
    out.seek(0)
    with ZipFile(out) as archive:
        if archive.testzip():
            raise ValueError("The presentation archive is incomplete.")
    out.seek(0)
    saved = Presentation(out)
    if (saved.slide_width, saved.slide_height) != (deck.slide_width, deck.slide_height) or [
        _signature(s) for s in saved.slides
    ] != expected:
        raise ValueError("The saved slide objects could not be verified.")
