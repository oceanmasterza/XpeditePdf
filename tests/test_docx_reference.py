"""C01 synthetic DOCX check. Only the call to execute uses the product writer."""

import posixpath
import re
from contextlib import closing
from io import BytesIO
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session
from core.export import execute

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
HEADINGS = ("Harbour inspection", "Morning checks", "Depth readings", "Next inspection")
LEAD = (
    "A new tide gauge stands beside the slipway. The crew checked the first reading against",
    "the painted scale before opening the public landing.",
)
MIXED = ("Return ", "Pier seven", " to ", "regular service", " under ", "H-27.")
BULLETS = ("Inspect the west mooring.", "Log the sample at 14:35.")
DETAIL = "Café Piñón recorded 18.6 °C. The spare sensor costs €42."
ROWS = (("Station", "Depth", "Status"), ("Jetty", "1.82 m", "Watch"), ("Lock", "2.04 m", "Stable"))
NOTE = "Compare both stations at dusk & confirm that the difference stays < 0.30 m."
PRIVATE, HIDDEN = "PRIVATE-C01-35136", "HIDDEN-C01-4731"


def photo():
    im = Image.new("RGB", (256, 96), (12, 76, 121))
    im.paste((129, 214, 196), (0, 48, 256, 96))
    im.paste((231, 90, 32), (45, 20, 109, 79))
    return im


def source(path, *, hidden=False):
    """Base 14 faces only. No installed fonts, external data or system preferences."""
    c = Canvas(str(path), pagesize=(612, 792), invariant=True)
    c.setAuthor(PRIVATE)
    c.setTitle(PRIVATE)

    def line(text, y, font="Times-Roman", size=12, x=66):
        c.setFont(font, size)
        c.drawString(x, y, text)

    line(HEADINGS[0], 716, "Times-Bold", 28)
    body = c.beginText(66, 666)
    body.setFont("Times-Roman", 12, leading=15)
    for value in LEAD:
        body.textLine(value)
    c.drawText(body)
    body = c.beginText(66, 617)
    fonts = (
        "Times-Roman",
        "Helvetica-Bold",
        "Times-Roman",
        "Times-Italic",
        "Times-Roman",
        "Courier",
    )
    for value, font in zip(MIXED, fonts, strict=True):
        body.setFont(font, 12)
        teal = 0.375 if font == "Helvetica-Bold" else 0
        body.setFillColorRGB(0, teal, teal)
        body.textOut(value)
    c.drawText(body)
    line(HEADINGS[1], 560, "Helvetica-Bold", 17)
    c.setFont("Helvetica", 11)
    for y, item in zip((519, 495), BULLETS, strict=True):
        # WinAnsi 0x95 is consistently read as a bullet by MuPDF, PDFium and pypdf.
        raw = ("• " + item).encode("cp1252").hex()
        c.addLiteral(f"BT 1 0 0 1 76 {y} Tm <{raw}> Tj ET")
    line(DETAIL, 455, "Helvetica", 11)
    with photo() as image:
        c.drawImage(ImageReader(image), 66, 301, 256, 96)
    if hidden:
        item = c.beginText(66, 190)
        item.setTextRenderMode(3)
        item.textOut(HIDDEN)
        c.drawText(item)
    c.showPage()
    line(HEADINGS[2], 716, "Times-Bold", 28)
    c.grid([66, 226, 386, 546], [648, 616, 584, 552])
    for row, cells in enumerate(ROWS):
        for col, cell in enumerate(cells):
            line(cell, 627 - row * 32, "Times-Roman" if row else "Helvetica-Bold", x=78 + 160 * col)
    line(HEADINGS[3], 486, "Helvetica-Bold", 17)
    line(NOTE, 447)
    c.showPage()
    c.save()


def check_parts(path):
    with ZipFile(path) as z:
        assert len(z.namelist()) == len(set(z.namelist()))
        parts = {name: z.read(name) for name in z.namelist()}
    assert "[Content_Types].xml" in parts
    for name, raw in parts.items():
        assert PRIVATE.encode() not in raw and HIDDEN.encode() not in raw
        if not name.endswith((".xml", ".rels")):
            continue
        root = ET.fromstring(raw)
        content = "".join("".join(root.itertext()).split())
        assert PRIVATE not in content and HIDDEN not in content
        assert not any(enabled(el) for el in root.iter(W + "vanish"))
        if name.endswith(".rels"):
            assert len({link.attrib["Id"] for link in root}) == len(root)
            for link in root:
                dest = link.attrib["Target"]
                assert link.get("TargetMode", "Internal") == "Internal"
                assert ":" not in dest and "\\" not in dest and not dest.startswith("//")
                base = posixpath.dirname(posixpath.dirname(name))
                assert posixpath.normpath(posixpath.join(base, dest)).lstrip("/") in parts
    doc = ET.fromstring(parts["word/document.xml"])
    links = ET.fromstring(parts["_rels/.rels"])
    (root_link,) = [link for link in links if link.attrib["Type"].endswith("/officeDocument")]
    assert root_link.attrib["Target"].lstrip("/") == "word/document.xml"
    assert not list(doc.iter(W + "altChunk")) and not list(doc.iter(W + "instrText"))
    return parts, doc.find(W + "body")


def text(element):
    raw = []
    for node in element.iter():
        if node.tag == W + "t":
            raw.append(node.text or "")
        elif node.tag in (W + "tab", W + "br"):
            raw.append(" ")
    return " ".join("".join(raw).split())


def check_photo(parts, body):
    (drawing,) = body.iter(W + "drawing")
    (blip,) = drawing.iter(A + "blip")
    rid = blip.attrib[R + "embed"]
    links = ET.fromstring(parts["word/_rels/document.xml.rels"])
    (link,) = [r for r in links if r.get("Id") == rid and r.get("Type", "").endswith("/image")]
    name = posixpath.normpath(posixpath.join("word", link.attrib["Target"])).lstrip("/")
    with Image.open(BytesIO(parts[name])) as actual, photo() as original:
        assert actual.format == "PNG" and actual.size == original.size
        assert actual.convert("RGBA").tobytes() == original.convert("RGBA").tobytes()
    (extent,) = drawing.iter(WP + "extent")
    width, height = int(extent.attrib["cx"]), int(extent.attrib["cy"])
    assert width > 0 and height > 0 and width * 96 == height * 256


def check_table(body):
    (table,) = body.iter(W + "tbl")
    cells = tuple(
        tuple(text(cell) for cell in row.findall(W + "tc")) for row in table.findall(W + "tr")
    )
    assert cells == ROWS
    order = [text(p) if p.tag == W + "p" else "TABLE" for p in body if p is table or text(p)]
    assert order[-4:] == [HEADINGS[2], "TABLE", HEADINGS[3], NOTE]


def enabled(node):
    return node is not None and node.get(W + "val", "1").lower() not in {"0", "false", "off"}


def check_paragraphs(parts, body):
    paras = [p for p in body.findall(W + "p") if text(p)]
    labels = [re.sub(r"^[•·▪◦‣\uf0b7]\s*", "", text(p)) for p in paras]
    assert labels == [
        HEADINGS[0],
        " ".join(LEAD),
        "".join(MIXED),
        HEADINGS[1],
        *BULLETS,
        DETAIL,
        HEADINGS[2],
        HEADINGS[3],
        NOTE,
    ]
    styles = ET.fromstring(parts.get("word/styles.xml", b"<styles/>"))
    by_id = {s.get(W + "styleId"): s for s in styles.findall(W + "style")}

    def props(p):
        direct = p.find(W + "pPr")
        style = p.find(f"{W}pPr/{W}pStyle")
        if direct is not None:
            yield direct
        if style is not None and style.get(W + "val") in by_id:
            yield from by_id[style.get(W + "val")].findall(W + "pPr")

    for i, name in enumerate(HEADINGS):
        p = paras[labels.index(name)]
        sid = p.find(f"{W}pPr/{W}pStyle")
        style = sid.get(W + "val", "") if sid is not None else ""
        level = i % 2
        outline = any(
            o.get(W + "val") == str(level) for pt in props(p) for o in pt.findall(W + "outlineLvl")
        )
        assert outline or style in by_id and style.lower().replace(" ", "") == f"heading{level + 1}"

    for index, p in enumerate(paras[4:6], 4):
        ids = [n.get(W + "val") for pt in props(p) for n in pt.findall(f"{W}numPr/{W}numId")]
        literal = text(p) != labels[index] or p.find(".//" + W + "sym") is not None
        if not literal:
            numbering = ET.fromstring(parts["word/numbering.xml"])
            definitions = {
                el.get(W + "abstractNumId")
                for el in numbering.findall(W + "abstractNum")
                if any(kind.get(W + "val") == "bullet" for kind in el.iter(W + "numFmt"))
            }
            assert any(
                el.get(W + "val") in definitions
                for n in numbering.findall(W + "num")
                if n.get(W + "numId") in ids and n.get(W + "numId") != "0"
                for el in n.findall(W + "abstractNumId")
            )

    runs = list(paras[2].iter(W + "r"))
    for value, tag in ((MIXED[1], "b"), (MIXED[3], "i")):
        assert value in " ".join(text(run) for run in runs if enabled(run.find(f"{W}rPr/{W}{tag}")))
    fonts = {font.get(W + "ascii") or font.get(W + "hAnsi") for font in paras[2].iter(W + "rFonts")}
    assert len(fonts - {None}) >= 3
    assert any(c.get(W + "val", "").upper() == "006060" for c in paras[2].iter(W + "color"))

    boundaries = []
    visible = 0
    for p in body.findall(W + "p"):
        if any(enabled(pt.find(W + "pageBreakBefore")) for pt in props(p)):
            boundaries.append(visible)
        for node in p.iter():
            if node.tag == W + "t" and node.text:
                visible += len("".join(node.text.split()))
            if node.tag == W + "br" and node.get(W + "type") == "page":
                boundaries.append(visible)
        for section in p.findall(f"{W}pPr/{W}sectPr"):
            kind = section.find(W + "type")
            if kind is None or kind.get(W + "val") in ("nextPage", "oddPage", "evenPage"):
                boundaries.append(visible)
    assert boundaries == [sum(len("".join(text(p).split())) for p in paras[:7])]


@pytest.mark.parametrize("case", ["both", "second", "hidden"])
def test_docx_reference(tmp_path, monkeypatch, case):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    src, dst = tmp_path / "source.pdf", tmp_path / "editable.docx"
    source(src, hidden=case == "hidden")
    original = src.read_bytes()
    refused = False
    with closing(Session(src)) as session:
        try:
            execute(
                "export",
                session,
                Event(),
                lambda *_: None,
                path=dst,
                fmt="docx",
                first=int(case == "second"),
                last=2,
            )
        except ValueError as exc:
            if case != "hidden" or not re.search("hidden|invisible|OCR", str(exc), re.I):
                raise
            assert not dst.exists()
            refused = True
    assert src.read_bytes() == original and not list(tmp_path.glob(".pdf-work-*"))
    if refused:
        return
    parts, body = check_parts(dst)
    check_table(body)
    if case == "second":
        assert [text(p) for p in body.findall(W + "p") if text(p)] == [
            HEADINGS[2],
            HEADINGS[3],
            NOTE,
        ]
        assert not list(body.iter(W + "drawing"))
        assert not any(name.startswith("word/media/") for name in parts)
        assert not any(b"Harbour inspection" in data for data in parts.values())
    else:
        check_photo(parts, body)
        check_paragraphs(parts, body)
