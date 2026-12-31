"""Independent HTML parsing and PDFium checks for offline HTML exchange."""

import base64
import io
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from lxml import html
from PIL import Image

from core import creation, export
from core.chapter_export import PRINT_STYLE
from core.engine import Session
from tests.test_odt import sample
from tests.test_word_grid import _sheet


def send(path, target, first=0, last=2, cancel=None, progress=lambda *_: None):
    with closing(Session(path)) as session:
        return export.execute(
            "export",
            session,
            cancel or Event(),
            progress,
            fmt="html",
            path=str(target),
            first=first,
            last=last,
        )


def receive(path, target, cancel=None, progress=lambda *_: None):
    return creation.create(target, cancel or Event(), progress, html=str(path))


def parse(path):
    raw = path.read_bytes()
    raw.decode("utf-8")
    root = html.document_fromstring(raw, parser=html.HTMLParser(no_network=True))
    assert root.xpath("//meta/@charset")[0].lower() == "utf-8"
    assert not root.xpath("//script|//iframe|//object|//embed|//link|//body//style|//*[@style]")
    (sheet,) = root.xpath("//head/style/text()")
    assert sheet == PRINT_STYLE
    assert "url(" not in sheet and "@import" not in sheet
    assert "@media print" in sheet and "size:A4" in sheet and "break-before:page" in sheet
    assert all(not key.lower().startswith("on") for node in root.iter() for key in node.keys())
    return root


def test_html_roundtrip(tmp_path):
    path = tmp_path / "field.pdf"
    sample(path)
    before = path.read_bytes()
    site = tmp_path / "field.html"
    assert send(path, site) == dict(pages=2)
    assert path.read_bytes() == before
    first, second = parse(site).xpath("//section")
    assert [section.get("id") for section in (first, second)] == ["page-1", "page-2"]
    assert first.get("aria-label") == "Field Notes"
    assert first.xpath("string(.//h1)") == "Field Notes"
    assert first.xpath("string(.//em)") == "North & South"
    assert second.text_content().strip() == "Second page"
    assert not second.xpath(".//img")
    (figure,) = first.xpath(".//img")
    prefix, payload = figure.attrib["src"].split(",", 1)
    assert prefix == "data:image/png;base64" and "alt" in figure.attrib
    with Image.open(io.BytesIO(base64.b64decode(payload, validate=True))) as photo:
        assert photo.format == "PNG"
        assert photo.convert("RGB").getpixel((photo.width // 2, photo.height // 2)) == (55, 155, 25)
    before = site.read_bytes()
    out = tmp_path / "saved.pdf"
    assert receive(site, out)["count"] == 2
    assert site.read_bytes() == before
    with pdf.open(out) as doc:
        assert [row[2] for row in doc.get_toc()] == [1, 2]
        assert doc.get_toc()[0][1] == "Field Notes"
        assert any(s["flags"] & 2 for s in doc[0].get_texttrace() if s["chars"])
    with closing(pdfium.PdfDocument(out)) as doc:
        assert len(doc) == 2
        for i, expected in enumerate(["Field Notes North & South Ledger", "Second page"]):
            with (
                closing(doc[i]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render()) as bitmap,
            ):
                assert page.get_size() == pytest.approx((595, 842))
                assert text.get_text_range().split() == expected.split()
                pixels = bitmap.to_pil().convert("RGB").get_flattened_data()
                assert ((55, 155, 25) in pixels) == (i == 0)


def test_selected_range(tmp_path):
    path = tmp_path / "original.pdf"
    sample(path)
    site = tmp_path / "selection.HTML"
    assert send(path, site, first=1) == dict(pages=1)
    (section,) = parse(site).xpath("//section")
    assert section.text_content().strip() == "Second page"
    assert "North" not in site.read_text("utf-8") and not section.xpath(".//img")
    out = tmp_path / "one.pdf"
    assert receive(site, out)["count"] == 1
    with pdf.open(out) as doc:
        assert doc[0].get_text().strip() == "Second page"


def test_table(tmp_path):
    path = tmp_path / "table.pdf"
    path.write_bytes(_sheet())
    site = tmp_path / "table.html"
    send(path, site, last=1)
    rows = parse(site).xpath("//table//tr")
    expected = [[f"R{r}C{c}" for c in range(3)] for r in range(3)]
    assert [[cell.text_content().strip() for cell in row] for row in rows] == expected
    out = tmp_path / "table-copy.pdf"
    receive(site, out)
    with closing(pdfium.PdfDocument(out)) as doc, closing(doc[0]) as page:
        with closing(page.get_textpage()) as text:
            assert text.get_text_range().split() == [
                "Outside",
                *(v for row in expected for v in row),
            ]


def test_literal_markup_and_unicode(tmp_path):
    path = tmp_path / "notes.pdf"
    label = "Résumé & <script>literal</script> 2 > 1"
    with pdf.open() as doc:
        doc.new_page().insert_text((42, 72), label)
        doc.save(path)
    site = tmp_path / "notes.html"
    send(path, site, last=1)
    assert parse(site).xpath("//section")[0].text_content().strip() == label
    target = tmp_path / "copy.pdf"
    receive(site, target)
    with pdf.open(target) as doc:
        assert doc[0].get_text().strip() == label


def test_heading_is_literal_in_page_label(tmp_path):
    path = tmp_path / "heading.pdf"
    title = 'Field < Notes & "Results"'
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 45), title, fontname="hebo", fontsize=24)
        page.insert_text((30, 120), "Observations")
        doc.save(path)
    site = tmp_path / "heading.html"
    send(path, site, last=1)
    root = parse(site)
    assert root.xpath("string(//title)") == root.xpath("string(//section/@aria-label)") == title
    out = tmp_path / "saved.pdf"
    receive(site, out)
    with pdf.open(out) as doc:
        assert doc.get_toc() == [[1, title, 1]]
        assert doc[0].get_text().splitlines() == [title, "Observations"]


@pytest.mark.parametrize("suffix", [".html", ".HTM"])
def test_relative_link_as_plain_label(tmp_path, suffix):
    site = tmp_path / ("café" + suffix)
    site.write_text(
        """<!doctype html><html><head><meta charset="UTF-8"><title>Guide</title></head>
        <body><h1>Café</h1><p>See <a href="docs/guide.html">section &#49;</a> &amp; résumé.</p>
        </body></html>""",
        encoding="utf-8-sig",
    )
    target = tmp_path / "output.pdf"
    before = site.read_bytes()
    assert receive(site, target)["count"] == 1
    assert site.read_bytes() == before
    with pdf.open(target) as doc:
        assert doc.get_toc() == [[1, "Café", 1]]
        assert not doc[0].get_links()
        assert doc[0].get_text().splitlines() == ["Café", "See section 1 & résumé."]


def test_fragment_pagination(tmp_path):
    words = [f"Paragraph {i}" for i in range(100)]
    source = tmp_path / "fragment.html"
    source.write_text("".join(f"<p>{label}</p>" for label in words), encoding="utf-8")
    out = tmp_path / "fragment.pdf"
    result = receive(source, out)
    with pdf.open(out) as doc:
        assert len(doc) == result["count"] > 1
        assert [line for page in doc for line in page.get_text().splitlines()] == words
        for page in doc:
            assert page.rect == pdf.Rect(0, 0, 595, 842)
            for block in page.get_text("blocks"):
                assert page.rect.contains(pdf.Rect(block[:4]))


def test_covered_text(tmp_path):
    path = tmp_path / "covered.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 48), "Covered")
        page.draw_rect((20, 10, 200, 70), fill=(1, 1, 1))
        doc.save(path)
    site = tmp_path / "covered.html"
    with pytest.raises(ValueError):
        send(path, site, last=1)
    assert not site.exists() and not list(tmp_path.glob(".pdf-work-*"))


def test_altered_print_stylesheet(tmp_path):
    original = tmp_path / "original.pdf"
    sample(original)
    site = tmp_path / "print.html"
    send(original, site)
    raw = site.read_bytes()
    modified = raw.replace(b"</style>", b"p{display:none}</style>")
    assert modified != raw
    site.write_bytes(modified)
    out = tmp_path / "saved.pdf"
    with pytest.raises(ValueError):
        receive(site, out)
    assert not out.exists()


@pytest.mark.parametrize(
    "markup",
    [
        b"<script>void 0</script>",
        b'<p onclick="void 0">Click</p>',
        b'<iframe src="https://example.invalid"></iframe>',
        b'<p><a href="https://example.invalid/">Link</a></p>',
        b'<img src="https://example.invalid/photo.png" alt="remote">',
        b'<img src="photo.png" alt="local">',
        b'<img src="data:image/png;base64,invalid" alt="corrupt">',
        b'<img src="data:image/svg+xml;base64,PHN2Zy8+" alt="svg">',
        b"<style>p{display:none}</style>",
        b'<p style="visibility:hidden">Hidden</p>',
        b"<p hidden>Hidden</p>",
        b"<p><b>Unbalanced</p></b>",
        b"<p>invalid UTF-8 \xff</p>",
        b"<table><tr>" + b"<td>Cell</td>" * 13 + b"</tr></table>",
    ],
    ids=[
        "script",
        "event",
        "frame",
        "absolute-link",
        "remote",
        "local",
        "bad-data",
        "svg",
        "style",
        "inline",
        "hidden",
        "unbalanced",
        "encoding",
        "wide-table",
    ],
)
def test_refusal(tmp_path, markup):
    site = tmp_path / "input.html"
    site.write_bytes(b"<html><body><p>Normal</p>" + markup + b"</body></html>")
    before = site.read_bytes()
    target = tmp_path / "output.pdf"
    with pytest.raises(ValueError):
        receive(site, target)
    assert site.read_bytes() == before
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("direction", ["export", "import"])
@pytest.mark.parametrize("mode", ["existing", "cancel", "pre_cancel"])
def test_preserve(tmp_path, direction, mode):
    path = tmp_path / "original.pdf"
    out = tmp_path / "new.html"
    if direction == "import":
        path, out = out, path
        path.write_text("<p>Sample</p>", encoding="utf-8")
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


@pytest.mark.parametrize("blocked", [False, True])
def test_directory_retry_before_html_conversion(tmp_path, monkeypatch, blocked):
    import ctypes

    from core import workspace_store as store

    original, site, target = (tmp_path / name for name in ("note.pdf", "note.html", "copy.pdf"))
    with pdf.open() as doc:
        doc.new_page().insert_text((42, 72), "Harbour log")
        doc.save(original)
    send(original, site, last=1)
    before = site.read_bytes()
    pin = store._pin
    attempts = []

    def contend(stack, system, component, *, directory):
        if component == tmp_path and directory:
            attempts.append(component)
            if len(attempts) == 1:
                raise ctypes.WinError(32)
            if blocked:
                # A newly unavailable parent on the retry must end the import.
                monkeypatch.setattr(system, "GetFileAttributesW", lambda _: 0x1000)
        return pin(stack, system, component, directory=directory)

    monkeypatch.setattr(store, "_pin", contend)
    if blocked:
        with pytest.raises(OSError):
            receive(site, target)
        assert not target.exists()
    else:
        assert receive(site, target)["count"] == 1
        with closing(pdfium.PdfDocument(target)) as doc, closing(doc[0]) as page:
            with closing(page.get_textpage()) as text:
                assert text.get_text_range() == "Harbour log"
    assert attempts == [tmp_path, tmp_path]
    assert site.read_bytes() == before
