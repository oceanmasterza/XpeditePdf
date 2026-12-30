"""Shared OpenDocument XML names and literal whitespace encoding."""

import re
import xml.etree.ElementTree as ET

OFF = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
TAB = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
TXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
STYLE = "{urn:oasis:names:tc:opendocument:xmlns:style:1.0}"
FO = "{urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0}"
MAN = "{urn:oasis:names:tc:opendocument:xmlns:manifest:1.0}"


def xml(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def parse_xml(raw):
    text = raw.decode("utf-8-sig")
    if "<!" in text or "\x00" in text:
        raise ValueError("Unsupported OpenDocument XML.")
    if text.count("<") > 500000:
        raise ValueError("Too many OpenDocument elements.")
    return ET.fromstring(text)


def literal(para, line):
    node = None
    for part in re.findall(r" +|\t|\n|[^ \t\n]+", line):
        if part[0] == " ":
            node = ET.SubElement(para, TXT + "s", {TXT + "c": str(len(part))})
        elif part == "\t":
            node = ET.SubElement(para, TXT + "tab")
        elif part == "\n":
            node = ET.SubElement(para, TXT + "line-break")
        elif node is None:
            para.text = part
        else:
            node.tail = part
