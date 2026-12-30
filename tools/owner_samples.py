"""Build and independently check the synthetic Windows owner test kit."""

import argparse
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pypdfium2 as pdfium
from PIL import Image

from benchmarks import compact, equipment, ledger, reflow, service_review, tilted
from benchmarks.large import make_pdf
from benchmarks.ocr_range import generate
from benchmarks.photos import generate as photos
from benchmarks.placements import generate as inspection
from benchmarks.plans import fixture
from benchmarks.review_samples import generate as bridge_samples
from benchmarks.tiff_scans import generate as scan_pair
from benchmarks.typeproof import generate as riverwalk
from tools.examples import build
from tools.owner_guide import guide


def create(path):
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError("Choose an unused test kit filename.")
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
        folder = Path(scratch) / "Samples"
        report = build(folder)
        scan_pair(report)
        bridge, revised, tiles = bridge_samples(folder)
        with Image.open(tiles) as image:
            if image.n_frames != 2 or image.format != "TIFF":
                raise ValueError("Expected two bridge scan frames.")
            for index in range(2):
                image.seek(index)
                if image.size != (1224, 1584) or image.tag_v2.get(322) != 256:
                    raise ValueError("Unexpected bridge scan size or tile layout.")
                image.load()
        plan = fixture(folder / "Cedar Junction.pdf", links=True)
        scans = folder / "Mixed maintenance scans.pdf"
        generate(scans)
        skew = folder / "Tilted field report.pdf"
        tilted.fixture(skew)
        pier_log = compact.generate(folder)
        thermal, replacement = inspection(folder)
        brief = riverwalk(folder)
        portraits = photos(folder)
        webp = folder / "03 Ember Peak.webp"
        with Image.open(folder / "02 Ember Peak.png") as card:
            upright = card.convert("RGBA")
            upright.info.clear()
            upright.save(webp, "WEBP", lossless=True, exact=True)
            with Image.open(webp) as saved:
                if saved.convert("RGBA").tobytes() != upright.tobytes():
                    raise ValueError("Changed postcard colour or transparency.")
            upright.close()
        original = folder / "Service review.pdf"
        goal = folder / "Service review - expected.pdf"
        chart = folder / "New service scan.png"
        original.write_bytes(service_review.reference())
        goal.write_bytes(service_review.reference(edited=True, replaced=True))
        chart.write_bytes(service_review.replacement())
        dispatch = folder / "Harbour ledger.pdf"
        dispatch.write_bytes(ledger.sheet())
        form = folder / "Equipment loan.pdf"
        form.write_bytes(equipment.sheet())
        boxes = folder / "Return checklist.pdf"
        boxes.write_bytes(equipment.sheet(flat=True))
        pier = folder / "Pier inspection.pdf"
        pier.write_bytes(reflow.sheet())
        changed = folder / "Pier inspection - expected.pdf"
        changed.write_bytes(reflow.sheet(revised=True))
        many = folder / "100000 pages.pdf"
        make_pdf(many, 100000)
        for pdf, count in [
            (report, 3),
            (bridge, 3),
            (revised, 4),
            (original, 2),
            (goal, 2),
            (plan, 3),
            (scans, 9),
            (skew, 2),
            (pier_log, 4),
            (thermal, 2),
            (brief, 2),
            (dispatch, 1),
            (form, 2),
            (boxes, 2),
            (pier, 1),
            (changed, 1),
            (many, 100000),
        ]:
            with pdfium.PdfDocument(pdf) as check:
                if len(check) != count:
                    raise ValueError(pdf.name)
                for i in {0, count // 2, count - 1}:
                    page = check[i]
                    bitmap = page.render(scale=0.25)
                    if bitmap.width < 1 or bitmap.height < 1:
                        raise ValueError(pdf.name)
                    bitmap.close()
                    page.close()
        for png in [chart, replacement, folder / "Replacement.png", *portraits]:
            with Image.open(png) as img:
                img.verify()
        temp = Path(scratch) / "test-kit.zip"
        with ZipFile(temp, "x", ZIP_DEFLATED) as out:
            for file in sorted(folder.iterdir()):
                out.write(file, "Samples/" + file.name)
            out.writestr("START-HERE.md", guide(samples=folder))
        with ZipFile(temp) as check:
            if len(check.namelist()) != 26 or check.testzip() is not None:
                raise ValueError("Incomplete test kit.")
        temp.rename(path)
        print(
            "Verified 17 PDFs, three replacements, three postcards, two TIFFs and the guide.",
            path,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    create(parser.parse_args().path)
