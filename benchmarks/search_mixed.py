"""Compare Session.find with direct native search over a synthetic project dossier."""

import argparse
import hashlib
import json
import os
import sys
from contextlib import closing
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter_ns

import psutil
import pymupdf as pdf

from benchmarks.placements import report
from benchmarks.plans import fixture
from benchmarks.typeproof import proof

ROOT = Path(__file__).resolve().parents[1]


def generate(folder, sections=12):
    """Construct eight sheets per work package, plus a plan and a closing receipt."""
    path = folder / "dossier.pdf"
    plan = fixture(folder / "site.pdf", pages=1)
    with (
        pdf.open(stream=proof(), filetype="pdf") as brief,
        pdf.open(stream=report(), filetype="pdf") as thermal,
        pdf.open(plan) as drawing,
        pdf.open() as doc,
    ):
        scan = brief[0].get_pixmap(dpi=90, colorspace=pdf.csGRAY)
        image = 0
        for n in range(sections):
            angle = 90 * (n % 4)
            doc.insert_pdf(brief, links=False)
            doc.insert_pdf(thermal, links=False)
            page = doc.new_page(width=612, height=792)
            page.insert_text((31, 43), f"Maintenance invoice  /  batch {n:04d}")
            rows = [
                f"Item {k:02d}   Cartridge  [{n:03d}-{k:02d}]    QTY {k + 1:02d}    "
                f"USD {k * 123.40:,.2f}     dispatch  03/06/2026"
                for k in range(54)
            ]
            page.insert_text((31, 76), "\n".join(rows), fontname="cour", fontsize=10)
            page.set_cropbox((16, 20, 600, 770))
            page.set_rotation(angle)
            page = doc.new_page(width=612, height=792)
            image = page.insert_image(page.rect, xref=image, pixmap=None if image else scan)
            page.set_rotation(angle)
            page = doc.new_page(width=324, height=218)
            page.insert_text((24, 46), f"Vérification du café  /  revisión {n:02d}")
            page.insert_text((24, 92), "公園 設備 工程", fontname="china-s")
            page.set_rotation(angle)
            page = doc.new_page(width=440, height=260)
            page.insert_text((24, 54), f"Service records #{n:04d}  R&D  C++  [PUMP/03]")
            page.insert_text((24, 96), "Confirm the trans-\nformer rating.", lineheight=1.1)
            page.set_rotation(angle)
        doc.insert_pdf(drawing, links=False)
        page = doc.new_page(width=380, height=220)
        page.insert_text((26, 45), "Archive  /  signed delivery   HX-2026/731")
        page.insert_text((26, 82), "東京   倉庫", fontname="china-s")
        page.set_rotation(270)
        doc.save(path, garbage=4, deflate=True, no_new_id=True)
    return path


@dataclass(frozen=True)
class Probe:
    name: str
    query: str
    target: int | None
    rectangles: int = 1
    start: int = 0
    direction: int = 1


def probes(count):
    return [
        Probe("first", "hx-2026/731", count - 1),
        Probe("repeat", "hx-2026/731", count - 1),
        Probe("different", "cj-01-g10", count - 2),
        Probe("miss", "archive-404/missing", None, 0),
        Probe("punctuation", "CJ01G10", None, 0),
        Probe("many", "BLOCK", count - 2, 70),
        Probe("unicode", "東京", count - 1),
        Probe("reverse", "Invoice / batch 0000", 4, start=count - 1, direction=-1),
    ]


@dataclass(frozen=True)
class PageSet:
    name: str
    query: str
    pages: list[int]


def page_sets(count):
    def sheets(*positions):
        return [base + n for base in range(0, count - 2, 8) for n in positions]

    return [
        PageSet("first", "October", sheets(0, 1)),
        PageSet("repeat", "October", sheets(0, 1)),
        PageSet("many", "Cartridge", sheets(4)),
        PageSet("unicode", "設備", sheets(6)),
        PageSet("miss", "CJ01G10", []),
        PageSet("punctuation", "++", sheets(7)),
        PageSet("line_break", "trans- former", sheets(7)),
        PageSet("temperature", "35.2 °C", sheets(2, 3)),
        PageSet("end", "HX-2026/731", [count - 1]),
    ]


def native(doc, probe):
    if isinstance(probe, PageSet):
        pages = [i for i, page in enumerate(doc) if page.search_for(probe.query)]
        return dict(pages=pages, total=len(doc))
    for step in range(len(doc)):
        i = (probe.start + step * probe.direction) % len(doc)
        page = doc[i]
        boxes = page.search_for(probe.query)
        if boxes:
            rotation = page.rotation_matrix
            return dict(index=i, hits=[list(rect * rotation) for rect in boxes])
    return dict(hits=[])


def check(probe, actual, expected=None):
    if isinstance(probe, PageSet):
        assert actual["pages"] == probe.pages, (probe, actual)
    else:
        observed = actual.get("index"), len(actual["hits"])
        assert observed == (probe.target, probe.rectangles), (probe, observed)
    if expected is not None:
        assert actual == expected, f"Different native results for {probe.name}"


def timing(session, cases, indexed):
    cancel = Event()
    results = []
    elapsed = {}
    for case in cases:
        start = perf_counter_ns()
        if not indexed:
            hit = native(session.doc, case)
        elif isinstance(case, PageSet):
            hit = session.find(0, case.query, 1, cancel, lambda *_: None, all_pages=True)
        else:
            hit = session.find(case.start, case.query, case.direction, cancel, lambda *_: None)
        elapsed[case.name] = round((perf_counter_ns() - start) * 1e-6, 4)
        check(case, hit)
        results.append(hit)
    return elapsed, results


def stats(rows):
    def pair(key):
        values = sorted(row[key] for row in rows)
        return [round(median(values), 4), values[ceil(len(values) * 0.95) - 1]]

    return {key: pair(key) for key in rows[0]}


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def run(engine, path, samples, all_pages=False):
    before = digest(path)
    process = psutil.Process()
    rows = {"native": [], "session": []}
    reference = None
    index_bytes = []
    for trial in range(samples):
        for name in tuple(rows) if trial % 2 == 0 else reversed(rows):
            with closing(engine.Session(path)) as session:
                session.render(0, 4 / 3)
                count = len(session.doc)
                cases = page_sets(count) if all_pages else probes(count)
                elapsed, results = timing(session, cases, name == "session")
                if reference is None:
                    reference = results
                for case, hit, expected in zip(cases, results, reference, strict=True):
                    check(case, hit, expected)
                rows[name].append(elapsed)
                if name == "session":
                    index = session._index
                    used = sum(
                        sys.getsizeof(getattr(index, attr))
                        for attr in ("data", "spans", "blocks", "membership", "last_query")
                        if hasattr(index, attr)
                    )
                    assert used <= 16 * 1024**2
                    index_bytes.append(used)
    assert digest(path) == before
    return dict(
        file_sha256=before,
        bytes=path.stat().st_size,
        pages=count,
        all_pages=all_pages,
        samples_ms=rows,
        median_p95_ms={name: stats(data) for name, data in rows.items()},
        result_sha256=hashlib.sha256(json.dumps(reference).encode()).hexdigest(),
        index_bytes=max(index_bytes),
        peak_process_mib=round(process.memory_info().peak_wset / 2**20, 2),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=ROOT)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--all-pages", action="store_true", help="Use the page-list API")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("Provide a positive sample count")
    root = args.source_root.resolve(strict=True)
    sys.path.insert(0, str(root))
    from core import engine, search

    result = {}
    for module in (engine, search):
        source = Path(module.__file__).resolve()
        assert source.parent == root / "core"
        result[source.name] = digest(source)
    base = ROOT / "build" / "fixtures"
    base.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="search-mixed-", dir=base) as folder:
        os.environ["LOCALAPPDATA"] = folder
        result.update(run(engine, generate(Path(folder)), args.samples, args.all_pages))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
