"""Verify ODT package structure, static import, editing and PDFium output."""

import io
from contextlib import closing
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image

from core import creation, export, odt
from core.engine import Session


def sample(path):
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((32, 48), "Field Notes", fontsize=24, fontname="hebo")
        page.insert_text((32, 120), "North & South", fontsize=12, fontname="heit")
        page.insert_text((32, 155), "Ledger", fontsize=11)
        img = io.BytesIO()
        Image.new("RGB", (40, 30), (55, 155, 25)).save(img, "PNG")
        page.insert_image((32, 220, 112, 280), stream=img.getvalue())
        page = doc.new_page()
        page.insert_text((32, 70), "Second page")
        doc.save(path)


def send(source, target, first=0, cancel=None, progress=lambda *_: None):
    with closing(Session(source)) as session:
        return export.execute(
            "export",
            session,
            cancel or Event(),
            progress,
            fmt="odt",
            first=first,
            last=2,
            path=str(target),
        )


def receive(source, target, cancel=None, progress=lambda *_: None):
    return creation.create(target, cancel or Event(), progress, odt=source)


def check(target, heading="Field Notes"):
    with pdf.open(target) as doc:
        assert doc.get_toc() == [[1, heading, 1]]
        assert [len(p.get_image_info()) for p in doc] == [1, 0]
        assert any(span["flags"] & 2 for span in doc[0].get_texttrace() if span["chars"])
    with closing(pdfium.PdfDocument(target)) as doc:
        assert len(doc) == 2
        for i, words in enumerate(([heading, "North & South", "Ledger"], ["Second page"])):
            with (
                closing(doc[i]) as page,
                closing(page.get_textpage()) as text,
                closing(page.render()) as bmp,
            ):
                assert text.get_text_range().splitlines() == words
                if not i:
                    assert any(
                        pixel == (55, 155, 25)
                        for pixel in bmp.to_pil().convert("RGB").get_flattened_data()
                    )


def change(source, fn):
    with ZipFile(source) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    root = ET.fromstring(parts["content.xml"])
    fn(root)
    parts["content.xml"] = ET.tostring(root, encoding="utf-8")
    with ZipFile(source, "w") as z:
        for name, raw in parts.items():
            z.writestr(name, raw)


def test_revised(tmp_path):
    initial = tmp_path / "field.pdf"
    sample(initial)
    source = initial.with_suffix(".odt")
    send(initial, source)
    with ZipFile(source) as z:
        assert z.namelist()[0] == "mimetype" and z.read("mimetype") == odt.MIME
        assert len(z.namelist()) == 4
        assert z.getinfo("mimetype").compress_type == 0
        assert b"North" in z.read("content.xml")

    def edit(root):
        node = root.find(".//{*}h/{*}span")
        node.clear()
        node.text = "Revised"

    change(source, edit)
    out = tmp_path / "result.pdf"
    assert receive(source, out)["count"] == 2
    check(out, "Revised")


def test_range(tmp_path):
    initial = tmp_path / "sample.pdf"
    sample(initial)
    target = initial.with_suffix(".odt")
    assert send(initial, target, first=1) == dict(pages=1)
    with ZipFile(target) as z:
        assert not any(n.startswith("Pictures") for n in z.namelist())
    output = tmp_path / "range.pdf"
    receive(target, output)
    with pdf.open(output) as doc:
        assert len(doc) == 1 and doc[0].get_text().strip() == "Second page"


@pytest.mark.parametrize(
    "fault", ["external", "field", "oversize", "script", "truncated", "invalid"]
)
def test_refusal(tmp_path, fault):
    initial = tmp_path / "sample.pdf"
    sample(initial)
    target = initial.with_suffix(".odt")
    send(initial, target)

    def mutate(root):
        if fault == "external":
            root.find(".//{*}image").set(odt.LINK + "href", "https://example.invalid/image.png")
        if fault == "field":
            ET.SubElement(root.find(".//{*}p"), odt.TXT + "page-number")
        if fault == "oversize":
            root.find(".//{*}s").set(odt.TXT + "c", "1000000000")
        if fault == "script":
            ET.SubElement(ET.SubElement(root, odt.OFF + "scripts"), odt.OFF + "script")
        if fault == "invalid":
            root.tag = "other"

    change(target, mutate)
    if fault == "truncated":
        target.write_bytes(target.read_bytes()[:-32])
    out = tmp_path / "output.pdf"
    with pytest.raises(ValueError):
        receive(target, out)
    assert not out.exists()


@pytest.mark.parametrize("direction", ["import", "export"])
@pytest.mark.parametrize("fault", ["cancel", "existing", "pre_cancel"])
def test_preserve(tmp_path, direction, fault):
    source = tmp_path / "input.pdf"
    sample(source)
    target = source.with_suffix(".odt")
    if direction == "import":
        send(source, target)
        source, target = target, tmp_path / "new.pdf"
    before = source.read_bytes()
    if fault == "existing":
        target.write_bytes(b"preserve")
    cancel = Event()
    if fault == "pre_cancel":
        cancel.set()

    def update(n, total):
        if n == total and fault == "cancel":
            cancel.set()

    with pytest.raises(FileExistsError if fault == "existing" else InterruptedError):
        (send if direction == "export" else receive)(source, target, cancel=cancel, progress=update)
    assert source.read_bytes() == before
    if fault == "existing":
        assert target.read_bytes() == b"preserve"
    else:
        assert not target.exists()


def test_table(tmp_path):
    from tests.test_word_grid import _sheet

    source = tmp_path / "grid.pdf"
    source.write_bytes(_sheet())
    target = source.with_suffix(".odt")
    with closing(Session(source)) as session:
        export.execute(
            "export",
            session,
            Event(),
            lambda *_: None,
            fmt="odt",
            path=str(target),
            first=0,
            last=1,
        )
    with ZipFile(target) as z:
        root = ET.fromstring(z.read("content.xml"))
        assert len(root.findall(".//{*}table-cell")) == 9
    output = tmp_path / "grid-copy.pdf"
    receive(target, output)
    with pdf.open(output) as doc:
        assert doc[0].get_text().split() == ["Outside"] + [
            f"R{r}C{c}" for r in range(3) for c in range(3)
        ]


def test_list_and_literal_entity(tmp_path):
    initial = tmp_path / "notes.pdf"
    sample(initial)
    target = initial.with_suffix(".odt")
    send(initial, target, first=1)

    def add(root):
        body = root.find(".//{*}text")
        listing = ET.SubElement(body, odt.TXT + "list", {odt.TXT + "style-name": "Bullets"})
        for value in ["First", "&amp;"]:
            item = ET.SubElement(listing, odt.TXT + "list-item")
            ET.SubElement(item, odt.TXT + "p").text = value

    change(target, add)
    output = tmp_path / "list.pdf"
    receive(target, output)
    with pdf.open(output) as doc:
        assert doc[0].get_text().split() == ["Second", "page", "\u2022", "First", "\u2022", "&amp;"]
