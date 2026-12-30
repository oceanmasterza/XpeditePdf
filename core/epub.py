"""Reflowable EPUB 3 export. Only selected, reconstructed page content is included."""

from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from . import chapter_export
from .engine import guard
from .word_export import _preview

MIME = b"application/epub+zip"
XHTML = "http://www.w3.org/1999/xhtml"
EPUB = "http://www.idpf.org/2007/ops"
OPF = "http://www.idpf.org/2007/opf"
DC = "http://purl.org/dc/elements/1.1/"
CONTAINER = "urn:oasis:names:tc:opendocument:xmlns:container"
LIMIT = 64 * 1024**2


def _xml(node):
    return ET.tostring(node, encoding="utf-8", xml_declaration=True)


def _html(title):
    root = ET.Element("html", xmlns=XHTML)
    head = ET.SubElement(root, "head")
    ET.SubElement(head, "title").text = title
    return root, ET.SubElement(root, "body")


class _Book:
    def __init__(self, archive, cancel):
        self.archive = archive
        self.cancel = cancel
        self.digests = {}
        self.size = self.markup = self.images = 0
        self.package = ET.Element(
            "package", {"xmlns": OPF, "version": "3.0", "unique-identifier": "book-id"}
        )
        meta = ET.SubElement(self.package, "metadata", {"xmlns:dc": DC})
        ET.SubElement(meta, "dc:identifier", id="book-id").text = uuid4().urn
        self.title = ET.SubElement(meta, "dc:title")
        ET.SubElement(meta, "dc:language").text = "und"
        ET.SubElement(meta, "meta", property="dcterms:modified").text = datetime.now(UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        self.manifest = ET.SubElement(self.package, "manifest")
        self.spine = ET.SubElement(self.package, "spine")
        self.nav, body = _html("Contents")
        self.nav.set("xmlns:epub", EPUB)
        nav = ET.SubElement(body, "nav", {"epub:type": "toc"})
        ET.SubElement(nav, "h1").text = "Contents"
        self.links = ET.SubElement(nav, "ol")
        container = ET.Element("container", xmlns=CONTAINER, version="1.0")
        roots = ET.SubElement(container, "rootfiles")
        ET.SubElement(
            roots,
            "rootfile",
            {"full-path": "EPUB/book.opf", "media-type": "application/oebps-package+xml"},
        )
        self.part("mimetype", MIME)
        self.part("META-INF/container.xml", _xml(container))

    def part(self, path, data):
        guard(self.cancel)
        self.size += len(data)
        if path.endswith(".xhtml"):
            self.markup += len(data)
        if self.size > LIMIT or self.markup > 16 * 1024**2 or len(self.digests) >= 2048:
            raise ValueError("Choose a shorter range for EPUB.")
        if path.endswith((".xml", ".opf", ".xhtml")):
            ET.fromstring(data)
        self.digests[path] = sha256(data).digest()
        method = ZIP_STORED if path == "mimetype" else ZIP_DEFLATED
        self.archive.writestr(ZipInfo(path), data, compress_type=method)

    def resource(self, key, path, kind, data, **extra):
        ET.SubElement(self.manifest, "item", {"id": key, "href": path, "media-type": kind, **extra})
        self.part("EPUB/" + path, data)

    def chapter(self, doc, items, number):
        label = chapter_export.title(items, number)
        if not self.title.text:
            self.title.text = label
        key = f"chapter{len(self.spine) + 1}"
        path = key + ".xhtml"
        root, body = _html(label)

        def picture(item):
            self.images += 1
            name = f"pictures/{self.images}.png"
            self.resource(f"image{self.images}", name, "image/png", _preview(doc, item))
            return name

        chapter_export.populate(body, items, number, picture, self.cancel)
        self.resource(key, path, "application/xhtml+xml", _xml(root))
        ET.SubElement(self.spine, "itemref", idref=key)
        ET.SubElement(ET.SubElement(self.links, "li"), "a", href=path).text = label

    def finish(self):
        self.resource("nav", "nav.xhtml", "application/xhtml+xml", _xml(self.nav), properties="nav")
        self.part("EPUB/book.opf", _xml(self.package))


def write(doc, stream, first, last, cancel, progress):
    count = last - first
    with ZipFile(stream, "w") as archive:
        book = _Book(archive, cancel)
        for number, items in chapter_export.pages(doc, first, last, cancel):
            book.chapter(doc, items, number)
            progress(number - first, count + 1)
        book.finish()
    guard(cancel)
    if stream.tell() > LIMIT:
        raise ValueError("EPUB exceeds 64 MiB. Choose fewer pages.")
    stream.seek(0)
    with ZipFile(stream) as saved:
        if saved.namelist() != list(book.digests):
            raise ValueError("The EPUB package is incomplete.")
        for name, digest in book.digests.items():
            guard(cancel)
            if sha256(saved.read(name)).digest() != digest:
                raise ValueError("Could not verify the saved EPUB.")
    progress(count + 1, count + 1)
    guard(cancel)
