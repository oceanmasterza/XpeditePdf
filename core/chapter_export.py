"""Shared semantic content for standalone HTML and EPUB chapter exports."""

from xml.etree import ElementTree as ET

import pymupdf as pdf

from .engine import guard
from .word_layout import Paragraph, Picture, Table, layout

PRINT_STYLE = """body{max-width:46em;margin:2em auto;padding:0 1em;color:#192d38;
background:white;font:1.125rem/1.55 system-ui,sans-serif;overflow-wrap:anywhere}
section+section{margin-top:2em;padding-top:1em;border-top:1px solid #b0c4ca}
h1,h2,h3{line-height:1.2}figure{margin:1em 0}img{max-width:100%;height:auto}
table{width:100%;border-collapse:collapse}td{border:1px solid #708997;padding:.35em}
td p{margin:0}tr,figure{break-inside:avoid}
@media print{@page{size:A4;margin:16mm}body{font-size:11pt;margin:0;padding:0}
section+section{break-before:page;margin:0;padding:0;border:0}
img{max-height:240mm;object-fit:contain}}"""


def pages(doc, first, last, cancel):
    if last - first > 1000:
        raise ValueError("Choose up to 1,000 pages.")
    any_text = False
    for i in range(first, last):
        guard(cancel)
        items, has_text = layout(doc[i], cancel)
        if not items:
            raise ValueError(f"Page {i + 1} has no reflowable content. Choose another range.")
        any_text |= has_text
        yield i + 1, items
    if not any_text:
        raise ValueError("Choose pages with editable text.")


def _paragraph(parent, item):
    if item.bullet:
        parent = ET.SubElement(ET.SubElement(parent, "ul"), "li")
    tag = f"h{min(6, item.heading)}" if item.heading else "p"
    para = ET.SubElement(parent, tag)
    for span in item.spans:
        node = ET.SubElement(para, "span")
        if span["flags"] & pdf.TEXT_FONT_BOLD:
            node = ET.SubElement(node, "strong")
        if span["flags"] & pdf.TEXT_FONT_ITALIC:
            node = ET.SubElement(node, "em")
        if span["flags"] & pdf.TEXT_FONT_MONOSPACED:
            node = ET.SubElement(node, "code")
        node.text = span["text"]


def title(items, number):
    for item in items:
        if isinstance(item, Paragraph) and item.heading:
            text = "".join(span["text"] for span in item.spans)
            title = " ".join(text.split())
            if title:
                return title[:120]
    return f"Page {number}"


def populate(body, items, number, picture, cancel):
    for item in items:
        guard(cancel)
        if isinstance(item, Picture):
            name = picture(item)
            ET.SubElement(
                ET.SubElement(body, "figure"), "img", src=name, alt=f"Image from page {number}"
            )
        elif isinstance(item, Table):
            table = ET.SubElement(body, "table")
            for row in item.rows:
                guard(cancel)
                tr = ET.SubElement(table, "tr")
                for cell in row:
                    td = ET.SubElement(tr, "td")
                    for paragraph in cell:
                        _paragraph(td, paragraph)
        else:
            _paragraph(body, item)
