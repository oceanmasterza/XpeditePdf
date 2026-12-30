"""EPUB 3 structure, reflow, package order and independent PDFium checks."""

import posixpath
from contextlib import closing
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest

from core import creation, export
from core.engine import Session
from tests.test_odt import sample
from tests.test_word_grid import _sheet

MIME = b"application/epub+zip"
OCF = "{urn:oasis:names:tc:opendocument:xmlns:container}"
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
HTML = "{http://www.w3.org/1999/xhtml}"
EPUB = "{http://www.idpf.org/2007/ops}"


def send(path, target, first=0, last=2, cancel=None, progress=lambda *_: None):
    with closing(Session(path)) as session:
        return export.execute(
            "export",
            session,
            cancel or Event(),
            progress,
            fmt="epub",
            path=str(target),
            first=first,
            last=last,
        )


def receive(path, target, cancel=None, progress=lambda *_: None):
    return creation.create(target, cancel or Event(), progress, epub=str(path))


def resolve(source, href):
    return posixpath.normpath(posixpath.join(posixpath.dirname(source), href.split("#")[0]))


def inspect_book(z):
    assert z.namelist()[0] == "mimetype" and z.read("mimetype") == MIME
    assert z.getinfo("mimetype").compress_type == ZIP_STORED
    container = ET.fromstring(z.read("META-INF/container.xml"))
    root = container.find(".//" + OCF + "rootfile")
    assert root.get("media-type") == "application/oebps-package+xml"
    package = root.attrib["full-path"]
    opf = ET.fromstring(z.read(package))
    assert opf.tag == OPF + "package" and opf.get("version") == "3.0"
    metadata = opf.find(OPF + "metadata")
    assert metadata.find(DC + "identifier").get("id") == opf.attrib["unique-identifier"]
    assert metadata.findtext(DC + "title") and metadata.findtext(DC + "language")
    assert metadata.find(OPF + "meta[@property='dcterms:modified']").text.endswith("Z")
    items = opf.find(OPF + "manifest").findall(OPF + "item")
    paths = {item.attrib["id"]: resolve(package, item.attrib["href"]) for item in items}
    assert len(paths) == len(items) and set(paths.values()) <= set(z.namelist())
    order = [paths[ref.attrib["idref"]] for ref in opf.find(OPF + "spine").findall(OPF + "itemref")]
    (nav,) = [
        paths[item.attrib["id"]] for item in items if "nav" in item.get("properties", "").split()
    ]
    navigation = ET.fromstring(z.read(nav))
    toc = navigation.find(f".//{HTML}nav[@{EPUB}type='toc']")
    links = toc.findall(".//" + HTML + "a")
    assert [resolve(nav, link.attrib["href"]) for link in links] == order
    assert all("".join(link.itertext()).strip() for link in links)
    return order


def test_export_and_roundtrip(tmp_path):
    original = tmp_path / "field.pdf"
    sample(original)
    before = original.read_bytes()
    book = tmp_path / "field.epub"
    assert send(original, book) == dict(pages=2)
    assert original.read_bytes() == before
    with ZipFile(book) as z:
        first, second = inspect_book(z)
        chapter = ET.fromstring(z.read(first))
        assert "".join(chapter.find(".//" + HTML + "h1").itertext()) == "Field Notes"
        assert "".join(chapter.find(".//" + HTML + "em").itertext()) == "North & South"
        picture = chapter.find(".//" + HTML + "img")
        assert "alt" in picture.attrib
        assert z.read(resolve(first, picture.attrib["src"])).startswith(b"\x89PNG")
        assert ET.fromstring(z.read(second)).find(".//" + HTML + "img") is None
    before = book.read_bytes()
    output = tmp_path / "roundtrip.pdf"
    assert receive(book, output)["count"] == 2
    assert book.read_bytes() == before
    with pdf.open(output) as doc:
        assert [entry[2] for entry in doc.get_toc()] == [1, 2]
        assert any(span["flags"] & 2 for span in doc[0].get_texttrace() if span["chars"])
    with closing(pdfium.PdfDocument(output)) as doc:
        assert len(doc) == 2
        for i, label in enumerate(("Field Notes North & South Ledger", "Second page")):
            with (
                closing(doc[i]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render()) as image,
            ):
                assert text.get_text_range().split() == label.split()
                colors = image.to_pil().convert("RGB").get_flattened_data()
                assert ((55, 155, 25) in colors) == (i == 0)


def test_reflow_at_two_sizes(tmp_path):
    original = tmp_path / "sample.pdf"
    sample(original)
    book = tmp_path / "sample.epub"
    send(original, book)
    sizes = []
    for size in (11, 21):
        with pdf.open(book, width=440, height=620, fontsize=size) as doc:
            assert doc.is_reflowable and doc.chapter_count == 2
            assert [entry[2] for entry in doc.get_toc()] == [1, 1 + doc.chapter_page_count(0)]
            assert " ".join(p.get_text() for p in doc).split() == (
                "Field Notes North & South Ledger Second page".split()
            )
            words = [rect for p in doc for rect in p.search_for("Ledger")]
            assert len(words) == 1
            sizes.append(words[0].height)
            # Reflow must keep the linked figure visible in its original chapter.
            colors = [p.get_pixmap().samples.count(bytes((55, 155, 25))) for p in doc]
            boundary = doc.chapter_page_count(0)
            assert sum(colors[:boundary]) > 100 and sum(colors[boundary:]) == 0
    assert sizes[1] > sizes[0] * 1.5


def test_selected_chapter(tmp_path):
    path = tmp_path / "sample.pdf"
    sample(path)
    book = tmp_path / "last.EPUB"
    assert send(path, book, first=1) == dict(pages=1)
    with ZipFile(book) as z:
        (chapter,) = inspect_book(z)
        assert b"Second" in z.read(chapter)
        assert not any(n.lower().endswith((".png", ".jpg", ".jpeg")) for n in z.namelist())
    out = tmp_path / "selected.pdf"
    receive(book, out)
    with pdf.open(out) as doc:
        assert len(doc) == 1 and doc[0].get_text().strip() == "Second page"


@pytest.mark.parametrize("first,last", [(-1, 1), (1, 1), (0, 3)])
def test_invalid_range(tmp_path, first, last):
    path = tmp_path / "input.pdf"
    sample(path)
    book = tmp_path / "range.epub"
    with pytest.raises(ValueError, match="range"):
        send(path, book, first=first, last=last)
    assert not book.exists()


def test_refuse_covered_text(tmp_path):
    path = tmp_path / "covered.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 48), "Covered")
        page.draw_rect((20, 10, 200, 70), fill=(1, 1, 1))
        doc.save(path)
    book = tmp_path / "covered.epub"
    with pytest.raises(ValueError):
        send(path, book, last=1)
    assert not book.exists() and not list(tmp_path.glob(".pdf-work-*"))


def test_table_reading_order(tmp_path):
    path = tmp_path / "table.pdf"
    path.write_bytes(_sheet())
    book = tmp_path / "table.epub"
    send(path, book, last=1)
    cells = [f"R{row}C{col}" for row in range(3) for col in range(3)]
    with ZipFile(book) as z:
        (chapter,) = inspect_book(z)
        table = ET.fromstring(z.read(chapter)).find(".//" + HTML + "table")
        rows = table.findall(".//" + HTML + "tr")
        assert len(rows) == 3
        assert ["".join(c.itertext()).strip() for row in rows for c in row] == cells
    out = tmp_path / "table-copy.pdf"
    receive(book, out)
    with pdf.open(out) as doc:
        assert doc[0].get_text().split() == ["Outside", *cells]


def independent(path, fault="", extra=""):
    # Deliberately use different orders for the spine, ZIP directory and manifest.
    container = """<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
      <rootfiles><rootfile full-path="OPS/book.opf" media-type="application/oebps-package+xml"/>
      </rootfiles></container>"""
    package = """<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
      <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
        <dc:identifier id="uid">urn:uuid:49238d42-5198-4eb2-8e86-159269f16095</dc:identifier>
        <dc:title>Sample</dc:title><dc:language>en</dc:language>
        <meta property="dcterms:modified">2026-12-30T10:00:00Z</meta>
      </metadata><manifest>
        <item id="a" href="text/a.xhtml" media-type="application/xhtml+xml"/>
        <item id="b" href="text/b.xhtml" media-type="application/xhtml+xml"/>
        <item id="nav" href="index.xhtml" media-type="application/xhtml+xml" properties="nav"/>
      </manifest><spine><itemref idref="b"/><itemref idref="a"/></spine></package>"""
    html = """<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml"
        xmlns:epub="http://www.idpf.org/2007/ops">
        <head><title>Chapter</title></head><body>{}</body></html>"""
    nav = """<nav epub:type="toc"><ol>
      <li><a href="text/b.xhtml">First</a></li>
      <li><a href="text/a.xhtml">Last</a></li></ol></nav>"""
    text = {
        "script": "<script>void 0</script>",
        "external": '<img src="https://example.invalid/photo.png" alt="remote"/>',
        "css": "<style>p{display:none}</style>",
        "hidden": '<p hidden="hidden">Private</p>',
        "columns": "<table><tr>" + "<td>one</td>" * 13 + "</tr></table>",
    }.get(fault, extra)
    if fault == "missing":
        package = package.replace('idref="b"', 'idref="unknown"')
    if fault == "fixed":
        package = package.replace(
            "</metadata>", '<meta property="rendition:layout">pre-paginated</meta></metadata>'
        )
    if fault == "nav":
        nav = nav.replace("text/b.xhtml", "text/lost.xhtml")
    if fault == "traversal":
        package = package.replace("text/b.xhtml", "../../outside.xhtml")
    if fault == "doctype":
        html = html.replace("<!DOCTYPE html>", '<!DOCTYPE html [<!ENTITY test "note">]>')
    with ZipFile(path, "w") as z:
        z.writestr("mimetype", MIME if fault != "mime" else b"application/zip")
        z.writestr("META-INF/container.xml", container)
        z.writestr("OPS/book.opf", package)
        z.writestr("OPS/text/a.xhtml", html.format("<p>End</p>"))
        z.writestr("OPS/text/b.xhtml", html.format("<p>A &amp; <strong>B</strong></p>" + text))
        z.writestr("OPS/index.xhtml", html.format(nav))
        if fault == "encrypted":
            z.writestr("META-INF/encryption.xml", "<encryption/>")
    if fault == "truncated":
        path.write_bytes(path.read_bytes()[:-32])


def test_spine_order(tmp_path):
    book = tmp_path / "sample.epub"
    independent(book)
    out = tmp_path / "copy.pdf"
    assert receive(book, out)["count"] == 2
    with pdf.open(out) as doc:
        assert doc.get_toc() == [[1, "First", 1], [1, "Last", 2]]
        assert [p.get_text().strip() for p in doc] == ["A & B", "End"]


def test_bookmark_after_paginated_table(tmp_path):
    book = tmp_path / "table.epub"
    rows = [[f"{r:02d}-{c:02d}" for c in range(12)] for r in range(35)]
    markup = "".join(
        "<tr>" + "".join(f"<td>{value}</td>" for value in row) + "</tr>" for row in rows
    )
    independent(book, extra=f"<table><tbody>{markup}</tbody></table>")
    out = tmp_path / "table.pdf"
    assert receive(book, out)["count"] == 3
    with pdf.open(out) as doc:
        assert doc.get_toc() == [[1, "First", 1], [1, "Last", 3]]
        assert doc[2].get_text().strip() == "End"
        words = (doc[0].get_text() + doc[1].get_text()).split()
        assert words == ["A", "&", "B", *(cell for row in rows for cell in row)]


@pytest.mark.parametrize(
    "fault",
    [
        "mime",
        "nav",
        "truncated",
        "missing",
        "encrypted",
        "script",
        "hidden",
        "fixed",
        "doctype",
        "external",
        "css",
        "columns",
        "traversal",
    ],
)
def test_import_refusal(tmp_path, fault):
    book = tmp_path / "input.epub"
    independent(book, fault)
    before = book.read_bytes()
    out = tmp_path / "new.pdf"
    with pytest.raises(ValueError):
        receive(book, out)
    assert book.read_bytes() == before
    assert not out.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("direction", ["import", "export"])
@pytest.mark.parametrize("mode", ["existing", "pre_cancel", "cancel"])
def test_preserve(tmp_path, direction, mode):
    path = tmp_path / "input.pdf"
    out = tmp_path / "output.epub"
    if direction == "import":
        path, out = out, path
        independent(path)
    else:
        sample(path)
    before = path.read_bytes()
    if mode == "existing":
        out.write_bytes(b"keep")
    cancel = Event()
    if mode == "pre_cancel":
        cancel.set()

    def stop(n, total):
        if n == total and mode == "cancel":
            cancel.set()

    with pytest.raises(FileExistsError if mode == "existing" else InterruptedError):
        (send if direction == "export" else receive)(path, out, cancel=cancel, progress=stop)
    assert path.read_bytes() == before
    if mode == "existing":
        assert out.read_bytes() == b"keep"
    else:
        assert not out.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))
