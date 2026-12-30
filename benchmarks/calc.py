"""Check a reviewed PDF table in Calc, including its PDF print and saved ODS."""

import argparse
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pypdfium2 as pdfium

from benchmarks.impress import convert
from core import creation, ods, table_export
from core.engine import Session
from tests.test_ods import ROWS, make_merged, write


def check(program, root):
    source = root / "orders.ods"
    target = root / "table.pdf"
    dest = root / "reviewed.ods"
    write(source)
    cancel = Event()

    def progress(*_):
        pass

    start = perf_counter()
    creation.create(target, cancel, progress, ods=source)
    middle = perf_counter()
    with closing(Session(target)) as session:
        request = dict(index=0, revision=0, fmt="ods")
        meta, _ = table_export.inspect(session, cancel, progress, **request)
        (item,) = meta["tables"]
        assert item["rows"] == ROWS
        table_export.save(session, cancel, progress, token=item["token"], path=dest, **request)
    print("create and review/export seconds", middle - start, perf_counter() - middle)
    resaved = convert(program, root, dest, "ods:calc8")
    with ZipFile(resaved) as z:
        data = ET.fromstring(z.read("content.xml"))
        cells = data.findall(".//{*}table-cell")
        assert len(cells) == 9
        assert all(
            c.get(ods.OFF + "value-type") == "string" and ods.TAB + "formula" not in c.attrib
            for c in cells
        )
        assert [ods._value(c) for c in cells] == [v for row in ROWS for v in row]
    imported = root / "reimport.pdf"
    creation.create(imported, cancel, progress, ods=resaved)
    merged = root / "merged.ods"
    make_merged(merged)
    peer = convert(program, root, merged, "ods:calc8")
    merged_pdf = root / "merged-check.pdf"
    creation.create(merged_pdf, cancel, progress, ods=peer)
    with (
        closing(pdfium.PdfDocument(merged_pdf)) as doc,
        closing(doc[0]) as page,
        closing(page.get_textpage()) as text,
        closing(page.render(scale=2)) as bmp,
    ):
        assert text.get_text_range().split() == [
            "Report",
            "Notes",
            "East",
            "May",
            "10",
            "June",
            "15",
        ]
        rgb = bmp.to_pil().convert("RGB")
        assert rgb.getpixel((240, 168)) == (255, 255, 255)
        assert rgb.getpixel((600, 168))[0] < 220
        print("Calc merged spreadsheet imported with intact labels and vertical span")
    rendered = convert(program, root, dest, "pdf:calc_pdf_Export")
    for sample in [target, rendered, imported]:
        with closing(pdfium.PdfDocument(sample)) as doc:
            assert len(doc) == 1
            with closing(doc[0]) as page, closing(page.get_textpage()) as text:
                actual = text.get_text_range()
                print(sample.name, page.get_size(), repr(actual))
                for row in ROWS:
                    for value in row:
                        for line in value.splitlines():
                            assert line in actual, line


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("program", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(dir="build") as temp:
        check(args.program.resolve(strict=True), Path(temp).resolve())
