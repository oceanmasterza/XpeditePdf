"""Diagnostic only. Compare page lookup on synthetic, locally generated PDFs.

The application retains the normal MuPDF page map in all modes.
"""

import hashlib
import json
import random
import tempfile
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter

import psutil
import pymupdf as pdf

from benchmarks.large import make_pdf
from core.engine import Session


def cache(doc, enabled):
    m = pdf.mupdf
    m.pdf_set_page_tree_cache(m.pdf_document_from_fz_document(doc.this), int(enabled))


def timed(function, *args, **kwargs):
    start = perf_counter()
    value = function(*args, **kwargs)
    return round((perf_counter() - start) * 1000, 3), value


def checksum(source):
    with source.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sample(path, count, mode):
    def render(index):
        data, pixels = session.render(index, 4 / 3, native=True)
        assert data["words"][-1][4] == f"ID{index + 1:06d}"
        assert pixels.width == data["width"]

    result = {}
    result["open_ms"], session = timed(Session, path)
    try:
        if mode != "default":
            cache(session.doc, False)
        result["first_ms"], _ = timed(render, 0)
        if mode == "first":
            cache(session.doc, True)
        result["last_ms"], _ = timed(render, count - 1)
        rng = random.Random(42)
        jumps = [timed(render, rng.randrange(count))[0] for _ in range(20)]
        result["random_median_p95_ms"] = [round(median(jumps), 3), sorted(jumps)[18]]
        if mode == "browse":
            cache(session.doc, True)
        result["find_ms"], match = timed(
            session.find, 0, f"ID{count:06d}", 1, Event(), lambda *_: None
        )
        assert match["index"] == count - 1 and match["hits"]
        return result
    finally:
        session.close()


def inconsistent_branch(path):
    """Show how trusting a child /Count can change the meaning of page 100."""
    make_pdf(path, 10_000)
    before = path.read_bytes()
    after = before.replace(b"/Count 100 /Kids", b"/Count 099 /Kids", 1)
    assert before != after and len(before) == len(after)
    path.write_bytes(after)
    with pdf.open(path) as doc:
        assert not doc.is_repaired
        cache(doc, False)
        preview = doc.page_xref(99)
        cache(doc, True)
        full = doc.page_xref(99)
        return {"uncached": preview, "cached": full}


def main():
    base = Path("build/fixtures")
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="tree-"))
    print(folder, flush=True)
    data = {"mupdf": pdf.mupdf_version, "cpu": psutil.cpu_count()}
    data["page_100_xrefs"] = inconsistent_branch(folder / "inconsistent.pdf")
    print(data, flush=True)
    for count in (100, 10_000, 100_000):
        path = folder / f"pages-{count}.pdf"
        make_pdf(path, count)
        rows = {"sha256": checksum(path)}
        for mode in ("default", "first", "browse"):
            rows[mode] = sample(path, count, mode)
            assert checksum(path) == rows["sha256"]
            print(count, mode, rows[mode], flush=True)
        data[str(count)] = rows
        (folder / "report.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
