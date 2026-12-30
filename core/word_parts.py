"""Transitional WordprocessingML for the narrow, editable PDF export profile.

All dynamic text goes through ElementTree. Only generated identifiers, integer
dimensions and constant vocabulary enter the drawing and package templates.
"""

from unicodedata import bidirectional
from xml.etree import ElementTree as xml

import pymupdf as pdf

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
PREFIX = f'<w:document xmlns:w="{W}" xmlns:r="{R}" xmlns:wp="{WP}" xmlns:a="{A}" xmlns:pic="{PIC}"><w:body>'
SUFFIX = """<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>
<w:pgMar w:top="1200" w:right="1200" w:bottom="1200" w:left="1200"
 w:header="480" w:footer="480" w:gutter="0"/></w:sectPr></w:body></w:document>"""
WIDTH = 9840  # Available line width in twentieths of a point.


def link(key, kind, target):
    return f'<Relationship Id="{key}" Type="{R}/{kind}" Target="{target}"/>'


def parts():
    """Generate a new package with no source metadata or external relationships."""
    types = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    yield (
        "[Content_Types].xml",
        f"""<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="png" ContentType="image/png"/>
<Override PartName="/word/document.xml" ContentType="{types}.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="{types}.styles+xml"/>
<Override PartName="/word/numbering.xml" ContentType="{types}.numbering+xml"/>
</Types>""",
    )
    yield (
        "_rels/.rels",
        f'<Relationships xmlns="{REL}">{link("doc", "officeDocument", "word/document.xml")}</Relationships>',
    )
    yield (
        "word/styles.xml",
        f"""<w:styles xmlns:w="{W}">
<w:style w:type="paragraph" w:default="1" w:styleId="Normal">
<w:name w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:after="120"/></w:pPr>
<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/><w:sz w:val="22"/></w:rPr></w:style>
"""
        + "".join(
            f"""<w:style w:type="paragraph" w:styleId="Heading{level}">
<w:name w:val="heading {level}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>
<w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="200" w:after="120"/>
<w:outlineLvl w:val="{level - 1}"/></w:pPr></w:style>"""
            for level in (1, 2)
        )
        + "</w:styles>",
    )
    yield (
        "word/numbering.xml",
        f"""<w:numbering xmlns:w="{W}">
<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="singleLevel"/>
<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/>
<w:lvlText w:val="•"/><w:lvlJc w:val="left"/>
<w:pPr><w:tabs><w:tab w:val="num" w:pos="400"/></w:tabs>
<w:ind w:left="400" w:hanging="300"/></w:pPr>
<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/></w:rPr>
</w:lvl></w:abstractNum>
<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>""",
    )


def _add(parent, name, **attrs):
    return xml.SubElement(parent, "w:" + name, {"w:" + k: str(v) for k, v in attrs.items()})


def _rtl(text):
    for c in text:
        kind = bidirectional(c)
        if kind in ("R", "AL", "L"):
            return kind != "L"
    return False


def _run(p, span):
    run = _add(p, "r")
    props = _add(run, "rPr")
    flags = span["flags"]
    font = (
        "Courier New"
        if flags & pdf.TEXT_FONT_MONOSPACED
        else "Times New Roman"
        if flags & pdf.TEXT_FONT_SERIFED
        else "Arial"
    )
    _add(props, "rFonts", ascii=font, hAnsi=font)
    if flags & pdf.TEXT_FONT_BOLD:
        _add(props, "b")
        _add(props, "bCs")
    if flags & pdf.TEXT_FONT_ITALIC:
        _add(props, "i")
        _add(props, "iCs")
    color = span["color"]
    _add(props, "color", val=f"{color:06X}")
    size = max(2, round(2 * span["size"]))
    _add(props, "sz", val=size)
    _add(props, "szCs", val=size)
    if span.get("marked"):
        _add(props, "highlight", val="yellow")
    if flags & pdf.TEXT_FONT_SUPERSCRIPT:
        _add(props, "vertAlign", val="superscript")
    if _rtl(span["text"]):
        _add(props, "rtl")
    for i, line in enumerate(span["text"].splitlines() or [""]):
        if i:
            _add(run, "br")
        for j, piece in enumerate(line.split("\t")):
            if j:
                _add(run, "tab")
            text = _add(run, "t")
            text.set("xml:space", "preserve")
            text.text = piece


def paragraph(item=None, start=False):
    p = xml.Element("w:p")
    props = _add(p, "pPr")
    if item and item.heading:
        _add(props, "pStyle", val=f"Heading{item.heading}")
    if start:
        _add(props, "pageBreakBefore")
    if item:
        if item.bullet:
            numbering = _add(props, "numPr")
            _add(numbering, "ilvl", val=0)
            _add(numbering, "numId", val=1)
        if _rtl("".join(s["text"] for s in item.spans)):
            _add(props, "bidi")
        for span in item.spans:
            _run(p, span)
    return p


def table(item):
    node = xml.Element("w:tbl")
    props = _add(node, "tblPr")
    _add(props, "tblW", w=WIDTH, type="dxa")
    borders = _add(props, "tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        _add(borders, side, val="single", sz=4, color="748895")
    grid = _add(node, "tblGrid")
    width = WIDTH // len(item.rows[0])
    for _ in item.rows[0]:
        _add(grid, "gridCol", w=width)
    for row in item.rows:
        tr = _add(node, "tr")
        for cell in row:
            tc = _add(tr, "tc")
            _add(_add(tc, "tcPr"), "tcW", w=width, type="dxa")
            for para in cell or [None]:
                tc.append(paragraph(para))
    return node


def inline(item, number, start):
    """Place a PNG within the text area. DrawingML uses 12,700 EMU per point."""
    rect = item.box
    scale = min(1, (WIDTH / 20) / rect.width, 620 / rect.height) * 12700
    size = f'cx="{max(1, round(rect.width * scale))}" cy="{max(1, round(rect.height * scale))}"'
    page = "<w:pPr><w:pageBreakBefore/></w:pPr>" if start else ""
    return f"""<w:p>{page}<w:r><w:drawing>
<wp:inline><wp:extent {size}/><wp:docPr id="{number}" name="Picture {number}"/>
<a:graphic><a:graphicData uri="{PIC}"><pic:pic>
<pic:nvPicPr><pic:cNvPr id="{number}" name="Picture {number}"/><pic:cNvPicPr/></pic:nvPicPr>
<pic:blipFill><a:blip r:embed="pic{number}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext {size}/></a:xfrm>
<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>
</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>""".encode()
