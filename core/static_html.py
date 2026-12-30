"""Parse a narrow explicit-tag HTML subset with no browser or resource loader."""

import base64
import io
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from PIL import Image

from .chapter_import import blocks, children
from .creation import MAX_BYTES, MAX_PAGES, replacement_data
from .engine import guard

_BAD = "Use static UTF-8 HTML with explicit closing tags and no scripts, forms or custom styles."
_IMAGE = "Embed each picture as a PNG or JPEG data URL."
_VOID = {"br", "img", "meta"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_INLINE = {"b", "strong", "em", "i", "span", "code", "br", "a"}
_FLOW = {"section", "div", "article", "main", "blockquote", "figure"}
_TAGS = (
    _VOID
    | _HEADINGS
    | _INLINE
    | _FLOW
    | {
        "html",
        "head",
        "title",
        "style",
        "body",
        "p",
        "figcaption",
        "ol",
        "ul",
        "li",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
    }
)


def _attributes(tag, pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError(_BAD)
    if tag == "meta" and values == {
        "name": "viewport",
        "content": "width=device-width, initial-scale=1",
    }:
        return values
    for key, value in pairs:
        if value is None or "\ufffd" in value:
            raise ValueError(_BAD)
        if tag == "img" and key == "src":
            continue
        if len(value) > 2048:
            raise ValueError(_BAD)
        if key in ("id", "title", "lang", "class", "aria-label"):
            continue
        if tag == "img" and (
            key == "alt" or key in ("width", "height") and re.fullmatch("[1-9][0-9]{0,5}", value)
        ):
            continue
        if tag == "meta" and key == "charset" and value.lower() == "utf-8":
            continue
        if tag == "a" and key == "href":
            # Keep only the visible label. Never resolve a link against the source path.
            if (
                not value.isprintable()
                or value != value.strip()
                or value.startswith("/")
                or re.search(r"[:\\%]", value)
            ):
                raise ValueError("Only fragment and relative link labels can be imported.")
            continue
        raise ValueError(_BAD)
    if (tag == "meta" and "charset" not in values) or (tag == "style" and values):
        raise ValueError(_BAD)
    return values


class _Parser(HTMLParser):
    def __init__(self, cancel):
        super().__init__(convert_charrefs=True)
        self.cancel = cancel
        self.tree = ET.TreeBuilder()
        self.tree.start("root", {})
        self.stack = []
        self.starts = 0
        self.tags = 0
        self.remaining = 2_000_000

    def handle_decl(self, decl):
        if self.tags or not re.fullmatch(r"doctype\s+html\s*", decl, re.I):
            raise ValueError(_BAD)
        self.tags += 1

    def handle_comment(self, data):
        raise ValueError(_BAD)

    handle_pi = unknown_decl = handle_comment

    def handle_data(self, data):
        guard(self.cancel)
        self.remaining -= len(data)
        if self.remaining < 0 or "\ufffd" in data:
            raise ValueError("Choose HTML containing up to two million valid text characters.")
        self.tree.data(data)

    def handle_starttag(self, tag, attrs):
        guard(self.cancel)
        self.starts += 1
        self.tags += 1
        if self.starts > 200000 or len(self.stack) >= 32 or tag not in _TAGS:
            raise ValueError(_BAD)
        if tag == "a" and "a" in self.stack:
            raise ValueError(_BAD)
        self.tree.start(tag, _attributes(tag, attrs))
        if tag in _VOID:
            self.tree.end(tag)
        else:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if tag not in _VOID:
            raise ValueError(_BAD)
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            raise ValueError(_BAD)
        self.tags += 1
        self.tree.end(tag)

    def document(self, text):
        self.feed(text)
        self.close()
        # The HTML tokenizer can discard an incomplete tag at EOF. Account for
        # each opener and require literal less-than signs to be escaped.
        if self.stack or self.tags != text.count("<"):
            raise ValueError(_BAD)
        self.tree.end("root")
        return self.tree.close()


def _document(root):
    title = ""
    if len(root) == 1 and root[0].tag == "html":
        html = children(root)[0]
        if [child.tag for child in children(html)] not in (["body"], ["head", "body"]):
            raise ValueError(_BAD)
        if len(html) == 2:
            seen = set()
            for node in children(html[0]):
                kind = "viewport" if node.tag == "meta" and "name" in node.attrib else node.tag
                if kind in seen or node.tag not in ("title", "meta", "style") or len(node):
                    raise ValueError(_BAD)
                seen.add(kind)
                if node.tag == "title":
                    title = node.text or ""
                if node.tag == "style":
                    from .chapter_export import PRINT_STYLE

                    if node.text != PRINT_STYLE:
                        raise ValueError(_BAD)
        body = html[-1]
    else:
        body = root
    for node in body.iter():
        if node is not body and node.tag in ("html", "head", "body", "meta", "title", "style"):
            raise ValueError(_BAD)
        if node.tag == "a":
            node.tag = "span"
    return body, title


def _paragraphs(parent):
    # Wrap inline text between sibling blocks. Never move text across a figure.
    if parent.tag in _FLOW or parent.tag in ("root", "body"):
        nodes = list(parent)
        parent[:] = []
        pending = None
        if (parent.text or "").strip():
            pending = ET.SubElement(parent, "p")
            pending.text = parent.text
        parent.text = None
        for child in nodes:
            if child.tag in _INLINE:
                if pending is None:
                    pending = ET.SubElement(parent, "p")
                pending.append(child)
            else:
                parent.append(child)
                pending = None
                if (child.tail or "").strip():
                    pending = ET.SubElement(parent, "p")
                    pending.text = child.tail
                child.tail = None
        for node in parent:
            _paragraphs(node)


def _images(body, cancel):
    images = {}
    pixels = 80_000_000
    remaining = 2 * MAX_BYTES
    for node in body.iter("img"):
        guard(cancel)
        header, _, payload = node.attrib.pop("src", "").partition(",")
        fmt = {"data:image/png;base64": "PNG", "data:image/jpeg;base64": "JPEG"}.get(header.lower())
        if not fmt or not payload or len(images) >= 2000:
            raise ValueError(_IMAGE)
        try:
            raw = base64.b64decode(payload, validate=True)
            with Image.open(io.BytesIO(raw), formats=[fmt]) as probe:
                area = probe.width * probe.height
                pixels -= area
                if pixels < 0 or area > 16_000_000:
                    raise ValueError("Choose fewer or smaller HTML pictures.")
            data = replacement_data(raw)
            remaining -= len(data)
            if remaining < 0:
                raise ValueError("Too much picture data.")
            with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as picture:
                name = f"picture{len(images)}"
                node.set("src", name)
                images[name] = (picture.size, data)
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError(_IMAGE) from exc
    return images


def parse(raw, cancel):
    """Return chapter blocks and verified image bytes for the shared reflow renderer."""
    guard(cancel)
    if not 0 < len(raw) <= MAX_BYTES or b"\0" in raw:
        raise ValueError(_BAD)
    try:
        root = _Parser(cancel).document(raw.decode("utf-8-sig"))
    except (UnicodeError, AssertionError) as exc:
        raise ValueError(_BAD) from exc
    body, title = _document(root)
    _paragraphs(body)
    images = _images(body, cancel)
    pages = all(
        n.tag == "section"
        and re.fullmatch("page-[1-9][0-9]*", n.get("id", ""))
        and n.get("aria-label")
        for n in body
    )
    if not 1 <= len(body) or pages and len(body) > MAX_PAGES:
        raise ValueError(_BAD)
    sections = []
    for node in body if pages else [body]:
        guard(cancel)
        if pages:
            label = node.get("aria-label")
        else:
            label = next(("".join(n.itertext()) for n in body.iter() if n.tag in _HEADINGS), title)
        label = " ".join(label.split()) or "Document"
        if not label.isprintable() or len(label) > 512:
            raise ValueError("Choose a shorter, printable HTML heading.")
        content = list(blocks(node, cancel, str))
        if not content:
            raise ValueError("Choose HTML with visible content on every page.")
        sections.append((label, content))
    return sections, images
