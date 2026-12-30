"""Compare candidate search filters. This experiment does not change the apps."""

import argparse
import hashlib
import json
from contextlib import closing
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter

import pymupdf as pdf

from core.engine import Session
from core.search import FLAGS, PageIndex, token

m = pdf.mupdf


def annotation_probe():
    """An apparently fast extraction path can skip both kinds of text."""
    with pdf.open() as doc:
        for rotation in (0, 90, 180, 270):
            page = doc.new_page()
            page.insert_text((30, 60), "Page")
            note = page.add_freetext_annot(pdf.Rect(10, 130, 190, 180), "ReviewHere")
            note.update()
            field = pdf.Widget()
            field.field_type = pdf.PDF_WIDGET_TYPE_TEXT
            field.field_name = "Widget"
            field.field_value = "FieldHere"
            field.rect = pdf.Rect(60, 230, 150, 250)
            page.add_widget(field)
            page.set_rotation(rotation)
        data = doc.tobytes()
    hits = {"reference": 0, "page_number": 0, "page_device": 0}
    options = m.FzStextOptions(FLAGS)
    matrix = pdf.Matrix(1, 1)
    with pdf.open(stream=data, filetype="pdf") as doc:
        for i, page in enumerate(doc):
            by_number = m.fz_buffer_extract(doc.this.fz_new_buffer_from_page_number(i, options))
            by_device = device_text(doc, i, matrix)
            for term in ("Page", "ReviewHere", "FieldHere"):
                assert page.search_for(term)
                hits["reference"] += 1
                hits["page_number"] += term.encode() in by_number
                hits["page_device"] += term.encode() in by_device
    return hits


def device_text(doc, i, matrix):
    page = doc.this.fz_load_page(i)
    text = m.FzStextPage(pdf.extra.page_get_textpage(page, None, FLAGS, matrix))
    buf = m.fz_new_buffer(256)
    pdf.JM_print_stext_page_as_text(buf, text)
    return m.fz_buffer_extract(buf)


def first_hit(session, query, cancel):
    """Probe on the fixed ASCII fixture only, without populating a repeat index."""
    matrix = pdf.Matrix(1, 1)
    key = token(query)
    for i in range(len(session.doc)):
        if cancel.is_set():
            raise InterruptedError
        raw = device_text(session.doc, i, matrix)
        if (
            raw.isascii()
            and b"\\" not in raw
            and b"\0" not in raw
            and key not in token(raw.decode("ascii"))
        ):
            continue
        page = session.doc[i]
        rects = page.search_for(query)
        if rects:
            return dict(index=i, hits=[list(r * page.rotation_matrix) for r in rects])
    return dict(hits=[])


class TrialIndex(PageIndex):
    """Benchmark the same memory cap and repeated queries with the page device."""

    def __init__(self, doc):
        super().__init__(len(doc))
        self.doc = doc
        self.matrix = pdf.Matrix(1, 1)

    def excludes(self, index, key):
        if not key or not 0 <= index < self.pages:
            return False
        end = index * 2 + 1
        if not self.spans[end] and len(self.data) < self.limit:
            raw = device_text(self.doc, index, self.matrix)
            self.spans[end] = 1
            if raw.isascii() and b"\\" not in raw and b"\0" not in raw:
                compact = token(raw.decode("ascii"))
                if len(self.data) + len(compact) <= self.limit:
                    self.spans[end - 1] = len(self.data)
                    self.data.extend(compact)
                    self.spans[end] = len(self.data)
        return super().excludes(index, key)


def run(path, samples, indexed=False):
    expected = "4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7"

    def verify():
        with path.open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == expected

    verify()
    cancel = Event()
    rows = {"current": [], "page_device": []}
    queries = [("ID100000", 99999)]
    if indexed:
        queries.extend([("id098765", 98764), ("Missing_2026_Invoice", None)])
    result = None
    for n in range(samples):
        for name in tuple(rows) if n % 2 == 0 else reversed(rows):
            with closing(Session(path)) as session:
                session.render(0, 4 / 3)
                actual = []
                times = []
                for query, target in queries:
                    start = perf_counter()
                    if name == "current" or indexed:
                        if name != "current" and session._index is None:
                            session._index = TrialIndex(session.doc)
                        hit = session.find(0, query, 1, cancel, lambda *_: None)
                    else:
                        hit = first_hit(session, query, cancel)
                    times.append(round(1000 * (perf_counter() - start), 3))
                    assert hit.get("index") == target and len(hit["hits"]) == int(
                        target is not None
                    )
                    actual.append(hit)
                rows[name].append(times)
                if result is None:
                    result = actual
                assert result == actual
    verify()
    return dict(
        indexed=indexed,
        samples_ms=rows,
        median_ms={k: [median(column) for column in zip(*v, strict=True)] for k, v in rows.items()},
        result=result,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--indexed", action="store_true")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("Use a positive sample count")
    print(
        json.dumps(
            dict(annotation_hits=annotation_probe(), **run(args.file, args.samples, args.indexed)),
            indent=2,
        )
    )
