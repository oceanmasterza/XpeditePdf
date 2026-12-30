"""Compare repeated full-document native search and bounded filtering."""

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

import psutil


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--samples", type=int, default=3)
    args = parser.parse_args()
    path = args.file.resolve(strict=True)
    if args.samples < 1:
        parser.error("Provide at least one sample")

    def verify():
        with path.open("rb") as stream:
            assert (
                hashlib.file_digest(stream, "sha256").hexdigest()
                == "4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7"
            )

    verify()
    source = args.source_root.resolve(strict=True)
    sys.path.insert(0, str(source))
    import core.engine as engine

    assert Path(engine.__file__).resolve().is_relative_to(source)
    process = psutil.Process()
    cancel = Event()
    rows = []
    rectangles = []
    for sample in range(args.samples):
        with closing(engine.Session(path)) as session:
            # Load the page tree before timing, as if page 1 were already visible.
            session.render(0, 4 / 3)
            record = {"initial_mib": process.memory_info().rss / 2**20}
            hits = []
            for label, query, target in [
                ("first_ms", "ID100000", 99999),
                ("second_ms", "id098765", 98764),
                ("absent_ms", "Missing_2026_Invoice", None),
            ]:
                start = perf_counter()
                result = session.find(0, query, 1, cancel, lambda *_: None)
                record[label] = (perf_counter() - start) * 1000
                assert result.get("index") == target and bool(result["hits"]) == (
                    target is not None
                )
                hits.append(result)
            rectangles.append(hits)
            record["settled_mib"] = process.memory_info().rss / 2**20
            index = getattr(session, "_index", None)
            if index:
                record["index_mib"] = (
                    sum(
                        sys.getsizeof(getattr(index, name))
                        for name in ("data", "spans", "blocks")
                        if hasattr(index, name)
                    )
                    / 2**20
                )
            rows.append({key: round(val, 3) for key, val in record.items()})
            print(f"Trial {sample + 1}", rows[-1], file=sys.stderr, flush=True)
    verify()
    assert all(r == rectangles[0] for r in rectangles)

    def stats(key):
        data = sorted(r[key] for r in rows)
        return median(data), data[ceil(0.95 * len(data)) - 1]

    print(
        json.dumps(
            dict(
                source=str(source),
                observations=rows,
                hits=rectangles[0],
                median_p95={key: stats(key) for key in rows[0]},
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
