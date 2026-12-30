"""Measure a real PDF at both document mark limits and check every exported row."""

import argparse
import json
import tempfile
from contextlib import closing
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter

import pymupdf as pdf

from core.comment_export import fingerprint, save
from core.engine import Session
from core.mark_review import document_marks
from core.worker import MAX_MARK_CHARS, MAX_MARK_ROWS
from tools.checkpoint import digest


def note(n, authors=False):
    return f"Check {n:05} / Joint {n % 50:02}".ljust(30 if authors else 40, ".")


def generate(path, authors=False):
    with pdf.open() as doc:
        for sheet in range(1000):
            page = doc.new_page()
            refs = []
            for pos in range(50):
                index = sheet * 50 + pos
                x, y = 40 + 100 * (pos % 5), 40 + 75 * (pos // 5)
                ref = doc.get_new_xref()
                name = f"Team {pos:05}" if authors else "Private Author"
                doc.update_object(
                    ref,
                    f"<</Type/Annot/Subtype/Text/Rect[{x} {y} {x + 18} {y + 18}]"
                    f"/Contents({note(index, authors)})/T({name})>>",
                )
                refs.append(f"{ref} 0 R")
            doc.xref_set_key(page.xref, "Annots", "[" + " ".join(refs) + "]")
        doc.save(path)


def run(folder, authors=False):
    source = folder / "Joints.pdf"
    generate(source, authors)
    before = digest(source)
    with closing(Session(source)) as session:
        cancel = Event()
        initial = session.state()
        start = perf_counter()
        report = document_marks(session, cancel, None, include_authors=authors)
        rows = report["rows"]
        names = report.get("authors")
        listing = perf_counter() - start
        assert len(rows) == MAX_MARK_ROWS
        assert sum(len(row[2]) for row in rows) + sum(map(len, names or [])) == MAX_MARK_CHARS
        indices = list(range(len(rows)))
        if authors:
            indices = [i for i, name in enumerate(names) if name == "Team 00017"]
            assert indices == list(range(17, MAX_MARK_ROWS, 50))
        checks = []
        for _ in range(11):
            start = perf_counter()
            expected = fingerprint(rows, indices, authors=names)
            checks.append(1000 * (perf_counter() - start))
        times = []
        for n in range(5):
            target = folder / f"export-{n}.json"
            start = perf_counter()
            result = save(
                session,
                cancel,
                None,
                revision=0,
                target=target,
                indices=indices,
                expected=expected,
                include_authors=authors,
            )
            times.append(1000 * (perf_counter() - start))
            assert result == {"rows": len(indices)}
            data = json.loads(target.read_bytes())
            assert set(data) == {"marks"}
            for i, mark in zip(indices, data["marks"], strict=True):
                assert mark == {"page": i // 50 + 1, "type": "Text", "comment": note(i, authors)}
        assert initial == session.state() and digest(source) == before
        assert not list(folder.glob(".pdf-work-*"))
        print(
            json.dumps(
                dict(
                    exported=len(indices),
                    pdf_bytes=source.stat().st_size,
                    json_bytes=target.stat().st_size,
                    list_ms=1000 * listing,
                    fingerprint_median_ms=median(checks),
                    fingerprint_p95_ms=max(checks),
                    export_median_ms=median(times),
                    export_p95_ms=max(times),
                    export_ms=times,
                ),
                indent=2,
            )
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for the export benchmark.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authors", action="store_true")
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp), parser.parse_args().authors)
