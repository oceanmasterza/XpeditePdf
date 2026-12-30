"""Import a static EPUB 3 spine without giving an HTML engine access to the package."""

import io
import re
import xml.etree.ElementTree as ET
import zlib
from collections import Counter
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from PIL import Image

from .chapter_import import blocks, create_pdf
from .creation import MAX_BYTES, MAX_PAGES, replacement_data
from .engine import guard

_CONTAINER = "{urn:oasis:names:tc:opendocument:xmlns:container}"
_OPF = "{http://www.idpf.org/2007/opf}"
_EPUB = "{http://www.idpf.org/2007/ops}"
_HTML = "{http://www.w3.org/1999/xhtml}"
_XML = "{http://www.w3.org/XML/1998/namespace}"
_XHTML = "application/xhtml+xml"
_PACKAGE = "application/oebps-package+xml"
_IMAGES = {"image/png": "PNG", "image/jpeg": "JPEG"}
_BAD = "Choose a self-contained reflowable EPUB 3 book with one navigation entry per chapter."
_STATIC = "Use simple XHTML without scripts, stylesheets, hidden content or external resources."


def _path(base, ref):
    """Resolve only package-local names, never OS paths or URLs."""
    if not ref or len(ref) > 1024 or not ref.isprintable() or re.search(r"[\\:%?#]", ref):
        raise ValueError(_BAD)
    parts = base.split("/")[:-1]
    for part in ref.split("/"):
        if part == ".." and parts:
            parts.pop()
        elif part == ".":
            continue
        elif part in ("", ".."):
            raise ValueError(_BAD)
        else:
            parts.append(part)
    return "/".join(parts)


def _xml(z, name, html=False):
    text = z.read(name).decode("utf-8-sig")
    text = re.sub(r"^\s*<\?xml\s[^?]*\?>", "", text, count=1)
    if html:
        text = re.sub(r"^\s*<!DOCTYPE\s+html\s*>", "", text, count=1, flags=re.I)
    if "<!" in text or "<?" in text or "\0" in text or text.count("<") > 100000:
        raise ValueError(_BAD)
    return ET.fromstring(text)


def _catalog(z, cancel):
    parts = z.infolist()
    if (
        not parts
        or len(parts) > 2048
        or sum(p.file_size for p in parts) > 2 * MAX_BYTES
        or parts[0].filename != "mimetype"
        or parts[0].compress_type != ZIP_STORED
    ):
        raise ValueError(_BAD)
    names = set()
    files = set()
    for part in parts:
        guard(cancel)
        name = part.filename
        key = name.casefold()
        bare = name.removesuffix("/")
        if (
            key in names
            or _path("", bare) != bare
            or part.orig_filename != name
            or part.flag_bits & 1
            or part.file_size > 32 * 1024**2
            or part.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
        ):
            raise ValueError(_BAD)
        names.add(key)
        if not part.is_dir():
            files.add(name)
    if z.read("mimetype") != b"application/epub+zip":
        raise ValueError(_BAD)
    root = _xml(z, "META-INF/container.xml")
    if root.tag != _CONTAINER + "container":
        raise ValueError(_BAD)
    entries = root.findall(_CONTAINER + "rootfiles/" + _CONTAINER + "rootfile")
    if len(entries) != 1 or entries[0].get("media-type") != _PACKAGE:
        raise ValueError(_BAD)
    package = _path("", entries[0].attrib["full-path"])
    book = _xml(z, package)
    if (
        book.tag != _OPF + "package"
        or not re.fullmatch(r"3\.\d+", book.get("version", ""))
        or len(book.findall(_OPF + "manifest")) != 1
        or len(book.findall(_OPF + "spine")) != 1
        or any(
            node.tag not in (_OPF + "metadata", _OPF + "manifest", _OPF + "spine") for node in book
        )
        or any(_XML + "base" in node.attrib or node.tag == _OPF + "link" for node in book.iter())
    ):
        raise ValueError(_BAD)
    for meta in book.iter(_OPF + "meta"):
        if meta.get("property") == "rendition:layout" and (meta.text or "").strip() != "reflowable":
            raise ValueError("Fixed-layout books are unsupported.")
    items = {}
    kinds = {}
    nav = None
    for item in book.find(_OPF + "manifest"):
        name = _path(package, item.attrib["href"])
        ident = item.attrib["id"]
        kind = item.attrib["media-type"]
        props = item.get("properties", "").split()
        if (
            item.tag != _OPF + "item"
            or not ident
            or ident in items
            or name in kinds
            or kind not in (_XHTML, *_IMAGES)
            or "fallback" in item.attrib
            or "media-overlay" in item.attrib
        ):
            raise ValueError(_BAD)
        if props:
            if props == ["nav"] and kind == _XHTML and nav is None:
                nav = name
            elif props != ["cover-image"] or kind not in _IMAGES:
                raise ValueError(_STATIC)
        items[ident] = name
        kinds[name] = kind
    if nav is None or files - {"mimetype", "META-INF/container.xml", package} != kinds.keys():
        raise ValueError(_BAD)
    spine = book.find(_OPF + "spine")
    if not 1 <= len(spine) <= MAX_PAGES or spine.get("page-progression-direction") == "rtl":
        raise ValueError(_BAD)
    chapters = []
    for item in spine:
        name = items[item.attrib["idref"]]
        if (
            item.tag != _OPF + "itemref"
            or item.get("linear", "yes") != "yes"
            or item.get("properties")
            or name == nav
            or name in chapters
            or kinds[name] != _XHTML
        ):
            raise ValueError(_BAD)
        chapters.append(name)
    documents = {name for name, kind in kinds.items() if kind == _XHTML}
    if (
        documents != {nav, *chapters}
        or sum(z.getinfo(name).file_size for name in documents) > 16 * 1024**2
    ):
        raise ValueError(_BAD)
    return kinds, nav, chapters


def _body(z, name, navigation=False):
    root = _xml(z, name, html=True)
    if root.tag != _HTML + "html" or [node.tag for node in root] != [
        _HTML + "head",
        _HTML + "body",
    ]:
        raise ValueError(_STATIC)
    for node in root[0]:
        if (
            node.tag not in (_HTML + "title", _HTML + "meta")
            or len(node)
            or "http-equiv" in node.attrib
        ):
            raise ValueError(_STATIC)
    for node in root.iter():
        if not node.tag.startswith(_HTML):
            raise ValueError(_STATIC)
        node.tag = node.tag.removeprefix(_HTML)
        for key in node.attrib:
            if key in ("id", "title", "lang", _XML + "lang", "class", _EPUB + "type", "role"):
                continue
            if node.tag == "meta" and key in ("content", "name", "charset"):
                continue
            if node.tag == "img" and key in ("src", "alt"):
                continue
            if (
                node.tag == "img"
                and key in ("width", "height")
                and re.fullmatch("[1-9][0-9]{0,5}", node.get(key))
            ):
                continue
            if navigation and node.tag == "a" and key == "href":
                continue
            raise ValueError(_STATIC)
    return root[1]


def _labels(z, nav, chapters):
    body = _body(z, nav, True)
    tocs = [n for n in body.iter("nav") if "toc" in n.get(_EPUB + "type", "").split()]
    if len(tocs) != 1 or any(
        n.tag
        not in {"body", "nav", "ol", "ul", "li", "a", "span", "strong", "em", "h1", "h2", "h3", "p"}
        for n in body.iter()
    ):
        raise ValueError(_BAD)
    labels = {}
    for link in tocs[0].iter("a"):
        name = _path(nav, link.attrib["href"])
        title = " ".join("".join(link.itertext()).split())
        if name in labels or not title or len(title) > 512 or not title.isprintable():
            raise ValueError(_BAD)
        labels[name] = title
    if labels.keys() != set(chapters) or len(list(body.iter("a"))) != len(labels):
        raise ValueError(_BAD)
    return labels


def _read(z, cancel):
    kinds, nav, chapters = _catalog(z, cancel)
    labels = _labels(z, nav, chapters)
    sections = []
    pictures = Counter()
    remaining_nodes = 200_000
    for name in chapters:
        guard(cancel)
        body = _body(z, name)
        remaining_nodes -= sum(1 for _ in body.iter())
        if remaining_nodes < 0:
            raise ValueError("Choose a simpler book with fewer XHTML elements.")
        content = list(blocks(body, cancel, lambda ref: _path(name, ref)))
        if not content:
            raise ValueError("Remove empty chapters before importing.")
        pictures.update(value for kind, value in content if kind == "image")
        sections.append((labels[name], content))
    pixels = 80_000_000
    total = 0
    images = {}
    if pictures.total() > 2_000:
        raise ValueError("Choose a book with up to 2,000 picture placements.")
    for name, uses in pictures.items():
        guard(cancel)
        if kinds.get(name) not in _IMAGES:
            raise ValueError("Choose embedded PNG or JPEG pictures.")
        raw = z.read(name)
        with Image.open(io.BytesIO(raw), formats=[_IMAGES[kinds[name]]]) as image:
            area = image.width * image.height
            pixels -= uses * area
            if pixels < 0 or area > 16_000_000:
                raise ValueError("Choose fewer or smaller book pictures.")
        data = replacement_data(raw)
        total += len(data)
        if total > 2 * MAX_BYTES:
            raise ValueError("Too much picture data.")
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
            images[name] = (image.size, data)
    return sections, images


def parse(raw, cancel):
    try:
        with ZipFile(io.BytesIO(raw)) as z:
            return _read(z, cancel)
    except InterruptedError:
        raise
    except (
        BadZipFile,
        ET.ParseError,
        KeyError,
        UnicodeError,
        OSError,
        zlib.error,
        Image.DecompressionBombError,
    ) as exc:
        raise ValueError(_BAD) from exc


def create(final, source, cancel, progress):
    return create_pdf(final, source, cancel, progress, parse, (".epub",), "EPUB")
