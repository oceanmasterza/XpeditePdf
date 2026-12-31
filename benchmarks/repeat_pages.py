"""Measure exact repeated Find pages on the verified 100,000-page sample."""

import argparse
import hashlib
import json
import sys
from contextlib import closing
from math import ceil
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--samples", type=int, default=11)
    args = parser.parse_args()
    root = args.source_root.resolve(strict=True)
    if args.samples < 1:
        parser.error("Choose at least one sample")
    sys.path.insert(0, str(root))
    from core import engine

    if not Path(engine.__file__).resolve().is_relative_to(root):
        raise RuntimeError("Unexpected engine")
    path = args.file.resolve(strict=True)

    def verify():
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != (
                "4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7"
            ):
                raise ValueError("Use the generated 100,000 page sample")

    def measure(session, query, expected):
        cancel = Event()
        start = perf_counter()
        pages = []
        offset = 0
        while True:
            result = session.find(
                0, query, 1, cancel, lambda *_: None, offset=offset, all_pages=True, slice_ms=20
            )
            if result["total"] != 100000 or len(result["pages"]) > 2048:
                raise ValueError("Incorrect page count or unbounded result")
            pages.extend(result["pages"])
            if "resume" not in result:
                break
            if not offset < result["resume"] < 100000:
                raise ValueError("Non-advancing search")
            offset = result["resume"]
        elapsed = 1000 * (perf_counter() - start)
        if pages != expected:
            raise ValueError(f"Unexpected results for {query}: {len(pages)} pages")
        return elapsed

    verify()
    with closing(engine.Session(path)) as session:
        session.render(0, 4 / 3)
        for query, expected in (("report", list(range(100000))), ("ID100000", [99999])):
            first = measure(session, query, expected)
            times = [measure(session, query, expected) for _ in range(args.samples)]
            print(
                json.dumps(
                    dict(
                        query=query,
                        first_ms=first,
                        samples_ms=times,
                        median_ms=median(times),
                        p95_ms=sorted(times)[ceil(0.95 * len(times)) - 1],
                    )
                ),
                flush=True,
            )
    verify()


if __name__ == "__main__":
    main()
